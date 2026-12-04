# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "av<17",
#   "faster-whisper",
#   "pillow",
#   "yt-dlp[default]",
# ]
# ///
"""Extract caption, speech transcript, and visual contact sheets from Instagram Reels."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

from video_frames import Transcriber, clock, extract_media_features, format_segments, render_contact_sheets
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

DEFAULT_BATCH_LIMIT = 10

INSTAGRAM_URL_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/"
    r"(?:share/(?:reel/|p/)?[^/?#\s\"')]+|(?:[^/?#\s]+/)?(?:reel|reels|p|tv)/[^/?#\s\"')]+)"
    r"/?(?:\?[^\s\"')#]*)?"
)
SHARE_URL_RE = re.compile(r"^https?://(?:www\.)?instagram\.com/share/")


class StderrLogger:
    """Routes extractor warnings and errors to stderr so stdout stays clean."""

    def debug(self, message):
        pass

    def warning(self, message):
        if "Falling back on generic information extractor" in message:
            return
        print(message, file=sys.stderr)

    def error(self, message):
        print(message, file=sys.stderr)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def follow_redirect(url, timeout=10):
    """Follow HTTP 30x Location headers until leaving a /share/ redirect path."""
    opener = urllib.request.build_opener(NoRedirect)
    current = url
    for _ in range(5):
        req = urllib.request.Request(
            current,
            method="HEAD",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.geturl()
        except urllib.error.HTTPError as exc:
            location = exc.headers.get("Location")
            if exc.code in (301, 302, 303, 307, 308) and location:
                current = urllib.parse.urljoin(current, location)
                if "/share/" not in current:
                    return current
                continue
            return current
        except OSError:
            return current
    return current


def resolve_share_url(url, timeout=10):
    """Resolve mobile instagram.com/share/... links to their canonical reel or post URL."""
    if not SHARE_URL_RE.match(url):
        return url
    return follow_redirect(url, timeout=timeout)


def parse_saved_export_data(data):
    """Extract saved items ({url, creator, timestamp, collection}) from Meta JSON structures."""
    items = []
    seen = set()

    def record(url, creator="", timestamp=None, collection=""):
        clean = url.strip()
        if not INSTAGRAM_URL_RE.match(clean) or clean in seen:
            return
        seen.add(clean)
        items.append(
            {
                "url": clean,
                "creator": creator or "",
                "timestamp": timestamp,
                "collection": collection or "",
            }
        )

    def extract_from_string_map(smap, creator="", collection=""):
        if not isinstance(smap, dict):
            return
        href = None
        ts = None
        author = creator
        for key, val in smap.items():
            if not isinstance(val, dict):
                continue
            candidate = val.get("href") or val.get("value") or ""
            if isinstance(candidate, str) and INSTAGRAM_URL_RE.match(candidate):
                href = candidate
            if val.get("timestamp"):
                ts = val.get("timestamp")
            if key.lower() in ("author", "username", "shared by") and val.get("value"):
                author = val.get("value")
        if href:
            record(href, creator=author, timestamp=ts, collection=collection)

    def walk(node, current_collection=""):
        if isinstance(node, dict):
            collection = current_collection
            smap = node.get("string_map_data")
            if isinstance(smap, dict):
                name_entry = smap.get("Name")
                if (
                    isinstance(name_entry, dict)
                    and name_entry.get("value")
                    and not any(
                        isinstance(v, dict)
                        and INSTAGRAM_URL_RE.match(str(v.get("href") or v.get("value") or ""))
                        for v in smap.values()
                    )
                ):
                    collection = str(name_entry["value"])
                else:
                    extract_from_string_map(
                        smap,
                        creator=str(node.get("title") or ""),
                        collection=collection,
                    )
            for key, val in node.items():
                if key == "string_map_data":
                    continue
                if key == "saved_saved_collections" and isinstance(val, list):
                    walk_collections(val)
                else:
                    walk(val, collection)
        elif isinstance(node, list):
            for entry in node:
                walk(entry, current_collection)

    def walk_collections(entries):
        current = ""
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            smap = entry.get("string_map_data")
            if entry.get("title") == "Collection" and isinstance(smap, dict):
                name_entry = smap.get("Name") or {}
                current = str(name_entry.get("value") or "")
                continue
            walk(entry, current)

    walk(data)
    return items


def load_targets_from_path(path):
    """Load targets from a local video, JSON export, Meta ZIP export, or URL text file."""
    suffix = path.suffix.lower()
    if suffix in (".mp4", ".mov", ".mkv", ".webm", ".m4v"):
        return [{"local_path": path, "url": str(path), "creator": "", "timestamp": None, "collection": ""}], False

    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return parse_saved_export_data(data), True

    if suffix == ".zip":
        merged = []
        seen = set()
        with zipfile.ZipFile(path) as zf:
            names = sorted(
                n for n in zf.namelist() if n.endswith(".json") and ("saved" in n.lower())
            )
            if not names:
                names = sorted(n for n in zf.namelist() if n.endswith(".json"))
            for name in names:
                try:
                    data = json.loads(zf.read(name).decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                for item in parse_saved_export_data(data):
                    if item["url"] not in seen:
                        seen.add(item["url"])
                        merged.append(item)
        return merged, True

    text = path.read_text(encoding="utf-8")
    urls = []
    seen = set()
    for match in INSTAGRAM_URL_RE.finditer(text):
        url = match.group(0)
        if url not in seen:
            seen.add(url)
            urls.append({"url": url, "creator": "", "timestamp": None, "collection": ""})
    return urls, True


def collect_targets(raw_inputs, collection_filter=None):
    """Expand CLI inputs (URLs, local videos, JSON/ZIP exports, text lists) into target dicts."""
    targets = []
    from_batch_file = False
    for raw in raw_inputs:
        candidate = Path(raw)
        if candidate.exists() and candidate.is_file():
            loaded, is_batch = load_targets_from_path(candidate)
            targets.extend(loaded)
            from_batch_file = from_batch_file or is_batch
        else:
            targets.append({"url": raw.strip(), "creator": "", "timestamp": None, "collection": ""})

    if collection_filter:
        needle = collection_filter.lower()
        targets = [t for t in targets if needle in (t.get("collection") or "").lower()]

    return targets, from_batch_file


def format_saved_index(targets):
    """Format a quick index of saved items without downloading media."""
    if not targets:
        return "No saved Instagram URLs found."
    collections = {}
    for item in targets:
        col = item.get("collection") or "Uncategorized"
        collections.setdefault(col, []).append(item)

    sections = [f"# Saved Instagram Items ({len(targets)} total)"]
    for col, items in collections.items():
        lines = [f"## {col} ({len(items)})", ""]
        for idx, item in enumerate(items, 1):
            parts = []
            if item.get("creator"):
                parts.append(f"@{item['creator']}")
            if item.get("timestamp"):
                dt = datetime.fromtimestamp(int(item["timestamp"]), tz=timezone.utc).strftime("%Y-%m-%d")
                parts.append(f"saved {dt}")
            meta = f" ({', '.join(parts)})" if parts else ""
            lines.append(f"{idx}. {item['url']}{meta}")
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def build_ydl_options(temp_dir, cookies=None, cookies_from_browser=None):
    options = {
        "format": "best[ext=mp4]/best",
        "outtmpl": str(Path(temp_dir) / "%(id)s.%(ext)s"),
        "quiet": True,
        "noprogress": True,
        "logger": StderrLogger(),
    }
    if cookies:
        options["cookiefile"] = str(cookies)
    if cookies_from_browser:
        options["cookiesfrombrowser"] = (cookies_from_browser,)
    return options


def format_clip_section(clip_label, media_path, info_entry, out_dir, prefix, transcriber):
    """Extract visuals and transcript for one downloaded video clip."""
    duration, has_audio, keyframes = extract_media_features(media_path)
    sheets = render_contact_sheets(keyframes, out_dir / "frames", prefix)

    audio_source = media_path
    if not has_audio and any(
        f.get("acodec") not in (None, "none") for f in (info_entry.get("formats") or [])
    ):
        audio_url = info_entry.get("webpage_url") or info_entry.get("url")
        if audio_url:
            audio_tmpl = str(Path(media_path).with_name(f"{prefix}-audio.%(ext)s"))
            with YoutubeDL(
                {
                    "format": "bestaudio/best",
                    "outtmpl": audio_tmpl,
                    "quiet": True,
                    "noprogress": True,
                    "logger": StderrLogger(),
                }
            ) as ydl:
                audio_info = ydl.extract_info(audio_url, download=True)
                downloads = audio_info.get("requested_downloads") or []
                if downloads:
                    audio_source = Path(downloads[0]["filepath"])
                    has_audio = True

    if has_audio:
        language, transcript = transcriber.transcribe(audio_source)
        transcript_heading = f"Transcript ({language}, faster-whisper)" if transcript else "Transcript"
        transcript_body = transcript or "No speech detected (music or ambient audio only)."
    else:
        transcript_heading = "Transcript"
        transcript_body = "No audio track."

    sheet_lines = [
        f"- `{path}` ({clock(start)} to {clock(end)})" for path, start, end in sheets
    ] or ["No video frames extracted."]

    parts = []
    if clip_label:
        parts.append(f"### {clip_label} ({clock(duration)})")
    parts.extend(
        [
            f"## {transcript_heading}" if not clip_label else f"**{transcript_heading}**",
            transcript_body,
            "## Visual keyframes" if not clip_label else "**Visual keyframes**",
            "\n".join(sheet_lines),
        ]
    )
    return duration, "\n\n".join(parts)


def ingest_local_video(local_path, out_dir, transcriber):
    prefix = local_path.stem
    duration, body = format_clip_section(None, local_path, {}, out_dir, prefix, transcriber)
    header = "\n".join(
        [
            f"# Local Video: {local_path.name}",
            "",
            f"- File: `{local_path.resolve()}`",
            f"- Duration: {clock(duration)}",
        ]
    )
    return f"{header}\n\n{body}"


def ingest_url(
    target,
    out_dir,
    transcriber,
    cookies=None,
    cookies_from_browser=None,
    save_video_dir=None,
):
    raw_url = target["url"]
    url = resolve_share_url(raw_url)
    with tempfile.TemporaryDirectory() as tmp:
        options = build_ydl_options(tmp, cookies=cookies, cookies_from_browser=cookies_from_browser)
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)

        entries = info.get("entries") if info.get("_type") == "playlist" else [info]
        entries = [e for e in (entries or []) if e]
        if not entries:
            raise DownloadError(f"{url} returned no media entries")

        first = entries[0]
        if not (
            info.get("channel")
            or info.get("uploader")
            or first.get("channel")
            or first.get("uploader")
        ):
            raise DownloadError(f"{url} is unavailable")

        post_id = info.get("id") or first.get("id") or "reel"
        creator = (
            info.get("channel")
            or info.get("uploader_id")
            or first.get("channel")
            or target.get("creator")
            or "unknown"
        )
        uploader_name = info.get("uploader") or first.get("uploader") or creator
        caption = info.get("description") or first.get("description") or "No caption."
        upload_date = info.get("upload_date") or first.get("upload_date") or ""
        if len(upload_date) == 8:
            upload_date = f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}"

        clip_sections = []
        saved_videos = []
        total_duration = 0.0
        multi = len(entries) > 1
        for idx, entry in enumerate(entries, 1):
            downloads = entry.get("requested_downloads") or []
            filepath = Path(downloads[0]["filepath"]) if downloads else None
            if not filepath or not filepath.exists():
                continue
            label = f"Slide {idx}" if multi else None
            prefix = f"{post_id}-{idx}" if multi else post_id
            dur, section = format_clip_section(label, filepath, entry, out_dir, prefix, transcriber)
            total_duration += dur
            clip_sections.append(section)
            if save_video_dir is not None:
                save_video_dir.mkdir(parents=True, exist_ok=True)
                dest = (save_video_dir / f"{prefix}{filepath.suffix}").resolve()
                shutil.copy2(filepath, dest)
                saved_videos.append(dest)

        if not clip_sections:
            raise DownloadError(f"{url} contained no downloadable video streams")

        meta_lines = [
            f"- Creator: {uploader_name} (@{creator})",
            f"- Uploaded: {upload_date or 'unknown'}",
            f"- Duration: {clock(info.get('duration') or total_duration)}",
        ]
        likes = info.get("like_count") if info.get("like_count") is not None else first.get("like_count")
        comments = (
            info.get("comment_count")
            if info.get("comment_count") is not None
            else first.get("comment_count")
        )
        if likes is not None:
            meta_lines.append(f"- Likes: {likes}")
        if comments is not None:
            meta_lines.append(f"- Comments: {comments}")
        if target.get("collection"):
            meta_lines.append(f"- Saved collection: {target['collection']}")
        for video_path in saved_videos:
            meta_lines.append(f"- Saved video: `{video_path}`")
        meta_lines.append(f"- URL: {info.get('webpage_url') or url}")

        title = info.get("title") or first.get("title") or f"Reel by @{creator}"
        return "\n\n".join(
            [
                f"# {title} ({post_id})",
                "\n".join(meta_lines),
                "## Caption",
                caption,
                *clip_sections,
            ]
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "inputs",
        nargs="+",
        help="Instagram Reel/post URLs, local video files, saved_posts.json, Meta export .zip, or URL list file",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(tempfile.gettempdir()) / "instagram-reels",
        help="Directory where visual contact sheets and report.md are written",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help=f"Maximum items to process (defaults to {DEFAULT_BATCH_LIMIT} when reading a batch file)",
    )
    parser.add_argument(
        "--collection",
        help="Only process saved items matching this collection name substring",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="List URLs and collections from a saved export without downloading media",
    )
    parser.add_argument(
        "--whisper-model",
        default="base",
        help="faster-whisper model size (default: base)",
    )
    parser.add_argument(
        "--cookies",
        default=os.environ.get("INSTAGRAM_COOKIES"),
        help="Netscape cookies.txt path for login-gated reels (or set INSTAGRAM_COOKIES)",
    )
    parser.add_argument(
        "--cookies-from-browser",
        help="Browser name to read Instagram cookies from (e.g. chrome, firefox, safari)",
    )
    parser.add_argument(
        "--save-video",
        type=Path,
        default=None,
        help="Optional directory to keep downloaded video files for downstream inspection",
    )
    args = parser.parse_args()

    targets, from_batch_file = collect_targets(args.inputs, collection_filter=args.collection)
    if not targets:
        sys.exit("No Instagram Reels or videos matched the given inputs.")

    if args.list_only:
        print(format_saved_index(targets))
        return

    limit = args.limit if args.limit is not None else (DEFAULT_BATCH_LIMIT if from_batch_file else None)
    total_found = len(targets)
    if limit is not None and len(targets) > limit:
        print(
            f"Processing first {limit} of {total_found} items (pass --limit to adjust).",
            file=sys.stderr,
        )
        targets = targets[:limit]

    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    transcriber = Transcriber(model_name=args.whisper_model)

    reports = []
    failures = []
    for target in targets:
        try:
            if target.get("local_path"):
                reports.append(ingest_local_video(target["local_path"], out_dir, transcriber))
            else:
                reports.append(
                    ingest_url(
                        target,
                        out_dir,
                        transcriber,
                        cookies=args.cookies,
                        cookies_from_browser=args.cookies_from_browser,
                        save_video_dir=args.save_video.resolve() if args.save_video else None,
                    )
                )
        except Exception as exc:
            label = target.get("url") or str(target.get("local_path"))
            failures.append((label, str(exc)))
            print(f"Could not fetch {label}: {exc}", file=sys.stderr)

    if not reports:
        failed_labels = ", ".join(label for label, _ in failures)
        sys.exit(f"Could not fetch {failed_labels}")

    if failures:
        failure_lines = [f"- {label}: {reason}" for label, reason in failures]
        reports.append("## Failed items\n\n" + "\n".join(failure_lines))

    report_path = out_dir / "report.md"
    report_path.write_text("\n\n---\n\n".join(reports) + "\n", encoding="utf-8")
    print(report_path)


if __name__ == "__main__":
    main()
