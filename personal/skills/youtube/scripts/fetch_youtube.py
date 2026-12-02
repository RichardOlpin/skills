# /// script
# requires-python = ">=3.10"
# dependencies = ["yt-dlp[default]"]
# ///
"""Print a YouTube video's description, transcript and top comments as Markdown."""

import argparse
import json
import sys

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

TOP_COMMENTS = 25
PARAGRAPH_SECONDS = 30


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


def clock(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes}:{seconds:02}"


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


def report(ydl, url):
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

    date = info.get("upload_date") or ""
    if date:
        date = f"{date[:4]}-{date[4:6]}-{date[6:]}"

    return "\n\n".join(
        [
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
            "## Top comments",
            format_comments(info.get("comments") or []) or "No comments available.",
        ]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="YouTube video URL")
    args = parser.parse_args()
    try:
        with YoutubeDL(OPTIONS) as ydl:
            print(report(ydl, args.url))
    except DownloadError:
        sys.exit(f"Could not fetch {args.url}")


if __name__ == "__main__":
    main()
