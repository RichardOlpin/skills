# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "av<17",
#   "faster-whisper",
#   "pillow",
#   "yt-dlp[default]",
# ]
# ///
"""Print a YouTube video's description, transcript, top comments, and optional keyframes as Markdown."""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

local_bin = os.path.expanduser("~/.local/bin")
if local_bin not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = f"{local_bin}{os.pathsep}{os.environ.get('PATH', '')}"

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

TOP_COMMENTS = 25
PARAGRAPH_SECONDS = 30
DEFAULT_MAX_FRAMES = 32
YOUTUBE_MAX_GAP_SECONDS = 20.0
VIDEO_FORMAT = (
    "bestvideo[vcodec^=avc1][height<=720][ext=mp4]/"
    "best[vcodec^=avc1][height<=720][ext=mp4]/"
    "bestvideo[height<=720][ext=mp4]/"
    "best[height<=720]/best"
)


class StderrLogger:
    """Keeps stdout for the report; warnings and errors go to stderr."""

    def debug(self, message):
        pass

    def warning(self, message):
        print(message, file=sys.stderr)

    def error(self, message):
        print(message, file=sys.stderr)


OPTIONS = {
    "skip_download": True,
    # Text only: a video with no playable format (or no ffmpeg here) is fine.
    "ignore_no_formats_error": True,
    # Naming a format avoids a warning about ffmpeg, which text never needs.
    "format": "best/bestvideo+bestaudio",
    "noplaylist": True,
    "quiet": True,
    "noprogress": True,
    "logger": StderrLogger(),
    "js_runtimes": {"deno": {}, "node": {}},
    "getcomments": True,
    "extractor_args": {
        "youtube": {
            "comment_sort": ["top"],
            # total, top-level, replies, replies per thread
            "max_comments": [str(TOP_COMMENTS), str(TOP_COMMENTS), "0", "0"],
        }
    },
}


def clock(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes}:{seconds:02}"


def pick_track(info):
    """Return (language, kind, url) for the best transcript, or None."""
    spoken = info.get("language")
    creator = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat"}
    automatic = info.get("automatic_captions") or {}

    candidates = []
    if spoken:
        candidates += [
            (k, "creator", creator)
            for k in creator
            if k == spoken or k.startswith(f"{spoken}-")
        ]
        candidates += [(k, "automatic", automatic) for k in (f"{spoken}-orig", spoken)]
    candidates += [(k, "automatic", automatic) for k in automatic if k.endswith("-orig")]
    candidates += [(k, "creator", creator) for k in creator]

    for language, kind, tracks in candidates:
        for entry in tracks.get(language, []):
            if entry["ext"] == "json3":
                return language, kind, entry["url"]
    return None


def format_transcript(captions):
    paragraphs = []
    start = None
    for event in captions.get("events", []):
        text = " ".join("".join(s.get("utf8", "") for s in event.get("segs", [])).split())
        if not text:
            continue
        seconds = event.get("tStartMs", 0) / 1000
        if start is None or seconds - start >= PARAGRAPH_SECONDS:
            start = seconds
            paragraphs.append([f"[{clock(seconds)}]"])
        paragraphs[-1].append(text)
    return "\n\n".join(" ".join(words) for words in paragraphs)


def format_comments(comments):
    top = [c for c in comments if c.get("parent") == "root"][:TOP_COMMENTS]
    lines = []
    for number, comment in enumerate(top, 1):
        tags = [f"{comment.get('like_count') or 0} likes"]
        if comment.get("is_pinned"):
            tags.append("pinned")
        if comment.get("author_is_uploader"):
            tags.append("uploader")
        text = " ".join(comment.get("text", "").split())
        lines.append(f"{number}. **{comment.get('author')}** ({', '.join(tags)}): {text}")
    return "\n".join(lines)


def extract_visual_sheets(url, video_id, frames_dir, max_frames, need_audio_transcript=False):
    """Download <=720p video stream, render contact sheets, and transcribe if captions were absent."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
    from video_frames import Transcriber, extract_media_features, render_contact_sheets

    whisper_result = None
    with tempfile.TemporaryDirectory() as tmp:
        dl_opts = {
            "format": VIDEO_FORMAT,
            "outtmpl": str(Path(tmp) / "%(id)s.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "noprogress": True,
            "logger": StderrLogger(),
            "js_runtimes": {"deno": {}, "node": {}},
        }
        with YoutubeDL(dl_opts) as dl_ydl:
            dl_info = dl_ydl.extract_info(url, download=True)
            downloads = dl_info.get("requested_downloads") or []
            if not downloads:
                raise DownloadError(f"Could not download video stream for {url}")
            video_path = Path(downloads[0]["filepath"])

        _, has_audio, keyframes = extract_media_features(
            video_path,
            max_keyframes=max_frames,
            max_gap_seconds=YOUTUBE_MAX_GAP_SECONDS,
        )
        sheets = render_contact_sheets(keyframes, Path(frames_dir).resolve(), video_id)

        if need_audio_transcript:
            audio_source = video_path if has_audio else None
            if audio_source is None:
                audio_opts = {
                    "format": "bestaudio[ext=m4a]/bestaudio/best",
                    "outtmpl": str(Path(tmp) / "%(id)s-audio.%(ext)s"),
                    "noplaylist": True,
                    "quiet": True,
                    "noprogress": True,
                    "logger": StderrLogger(),
                    "js_runtimes": {"deno": {}, "node": {}},
                }
                with YoutubeDL(audio_opts) as audio_ydl:
                    audio_info = audio_ydl.extract_info(url, download=True)
                    adownloads = audio_info.get("requested_downloads") or []
                    if adownloads:
                        audio_source = Path(adownloads[0]["filepath"])
            if audio_source is not None:
                transcriber = Transcriber(paragraph_seconds=PARAGRAPH_SECONDS)
                whisper_result = transcriber.transcribe(audio_source)

    return sheets, whisper_result


def report(ydl, url, frames_dir=None, max_frames=DEFAULT_MAX_FRAMES):
    info = ydl.extract_info(url, download=False)
    if info.get("_type") == "playlist":
        raise DownloadError(f"{url} is a playlist or channel; pass a single video URL")
    # With format errors ignored, an unavailable video comes back as an empty shell.
    if not info.get("channel"):
        raise DownloadError(f"{url} is unavailable")

    transcript = ""
    heading = "Transcript"
    track = pick_track(info)
    if track:
        language, kind, track_url = track
        heading = f"Transcript ({language}, {kind})"
        transcript = format_transcript(json.load(ydl.urlopen(track_url)))

    sheets = []
    if frames_dir is not None:
        video_id = info.get("id") or "youtube"
        sheets, whisper_result = extract_visual_sheets(
            url,
            video_id,
            frames_dir,
            max_frames=max_frames,
            need_audio_transcript=not bool(transcript),
        )
        if not transcript and whisper_result and whisper_result[1]:
            language, whisper_text = whisper_result
            heading = f"Transcript ({language}, faster-whisper)"
            transcript = whisper_text

    date = info.get("upload_date") or ""
    if date:
        date = f"{date[:4]}-{date[4:6]}-{date[6:]}"

    sections = [
        f"# {info.get('title')}",
        "\n".join(
            [
                f"- Channel: {info.get('channel')}",
                f"- Uploaded: {date}",
                f"- Duration: {clock(info.get('duration') or 0)}",
                f"- Views: {info.get('view_count')}",
                f"- URL: {info.get('webpage_url')}",
            ]
        ),
        "## Description",
        info.get("description") or "No description.",
        f"## {heading}",
        transcript or "No transcript available.",
    ]
    if frames_dir is not None:
        sheet_lines = [
            f"- `{path}` ({clock(start)} to {clock(end)})" for path, start, end in sheets
        ] or ["No video frames extracted."]
        sections.extend(["## Visual keyframes", "\n".join(sheet_lines)])
    sections.extend(
        [
            "## Top comments",
            format_comments(info.get("comments") or []) or "No comments available.",
        ]
    )
    return "\n\n".join(sections)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="YouTube video URL")
    parser.add_argument(
        "--frames",
        type=Path,
        default=None,
        help="Optional directory to extract timestamped visual contact sheets into",
    )
    parser.add_argument(
        "--max-frames",
        type=int,
        default=DEFAULT_MAX_FRAMES,
        help=f"Maximum keyframes to sample when --frames is set (default: {DEFAULT_MAX_FRAMES})",
    )
    args = parser.parse_args()
    try:
        with YoutubeDL(OPTIONS) as ydl:
            print(report(ydl, args.url, frames_dir=args.frames, max_frames=args.max_frames))
    except DownloadError:
        sys.exit(f"Could not fetch {args.url}")


if __name__ == "__main__":
    main()
