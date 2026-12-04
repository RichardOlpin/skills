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
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)

import av
from faster_whisper import WhisperModel
from PIL import Image, ImageDraw, ImageFont
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

PARAGRAPH_SECONDS = 15
SAMPLE_INTERVAL_SECONDS = 0.5
MIN_CUT_SECONDS = 1.0
MAX_GAP_SECONDS = 5.0
SCENE_DIFF_THRESHOLD = 18.0
MAX_KEYFRAMES = 16
SHEET_COLUMNS = 4
SHEET_ROWS = 2
TILE_WIDTH = 360
TILE_HEIGHT = 640
DEFAULT_BATCH_LIMIT = 10

INSTAGRAM_URL_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/"
    r"(?:share/(?:reel/|p/)?[^/?#\s\"')]+|(?:[^/?#\s]+/)?(?:reel|reels|p|tv)/[^/?#\s\"')]+)"
    r"/?(?:\?[^\s\"')#]*)?"
)
SHARE_URL_RE = re.compile(r"^https?://(?:www\.)?instagram\.com/share/")


class StderrLogger:
    """Routes extractor warnings and errors to stderr so stdout stays clean Markdown."""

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


def clock(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes}:{seconds:02}"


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
                next_collection = collection
                if key == "saved_saved_collections" and isinstance(val, list):
                    walk_collections(val)
                else:
                    walk(val, next_collection)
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


def frame_signature(pil_image):
    """Downsample a frame to 64x64 grayscale bytes for fast scene-change comparison."""
    small = pil_image.convert("L").resize((64, 64), Image.Resampling.BILINEAR)
    return small.tobytes()


def signature_distance(sig_a, sig_b):
    return sum(abs(a - b) for a, b in zip(sig_a, sig_b)) / len(sig_a)


def extract_media_features(video_path):
    """Inspect duration, audio presence, and scene-aware keyframes from a video file."""
    keyframes = []
    last_sampled_t = -999.0
    last_kept_t = -999.0
    last_sig = None
    duration = 0.0
    has_audio = False

    with av.open(str(video_path)) as container:
        has_audio = bool(container.streams.audio)
        if container.duration is not None:
            duration = float(container.duration / av.time_base)
        if not container.streams.video:
            return duration, has_audio, []

        stream = container.streams.video[0]
        time_base = float(stream.time_base) if stream.time_base else (1.0 / 30.0)
        for index, frame in enumerate(container.decode(stream)):
            pts_seconds = frame.pts * time_base if frame.pts is not None else index * time_base
            duration = max(duration, pts_seconds)
            if pts_seconds - last_sampled_t < SAMPLE_INTERVAL_SECONDS and last_kept_t >= 0:
                continue
            last_sampled_t = pts_seconds

            pil = frame.to_image()
            sig = frame_signature(pil)
            if last_sig is None:
                # Skip a pure-black opening fade frame when clip continues past 0.5s.
                mean_luma = sum(sig) / len(sig)
                if pts_seconds < 0.4 and mean_luma < 8:
                    continue
                keep = True
            else:
                elapsed = pts_seconds - last_kept_t
                diff = signature_distance(sig, last_sig)
                keep = (elapsed >= MIN_CUT_SECONDS and diff >= SCENE_DIFF_THRESHOLD) or (
                    elapsed >= MAX_GAP_SECONDS
                )

            if keep:
                keyframes.append((pts_seconds, pil))
                last_kept_t = pts_seconds
                last_sig = sig

        # Fallback if a very short dark clip skipped every frame.
        if not keyframes:
            container.seek(0)
            for frame in container.decode(stream):
                t = frame.pts * time_base if frame.pts is not None else 0.0
                keyframes.append((t, frame.to_image()))
                break

    if len(keyframes) > MAX_KEYFRAMES:
        step = (len(keyframes) - 1) / (MAX_KEYFRAMES - 1)
        keyframes = [keyframes[round(i * step)] for i in range(MAX_KEYFRAMES)]

    return duration, has_audio, keyframes


def fit_tile(image, width=TILE_WIDTH, height=TILE_HEIGHT):
    """Fit a frame inside a portrait tile with dark letterbox padding."""
    canvas = Image.new("RGB", (width, height), (18, 18, 18))
    scale = min(width / image.width, height / image.height)
    resized = image.resize(
        (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
        Image.Resampling.LANCZOS,
    )
    offset = ((width - resized.width) // 2, (height - resized.height) // 2)
    canvas.paste(resized, offset)
    return canvas


def render_contact_sheets(keyframes, out_dir, prefix):
    """Render timestamped 4x2 contact sheets and return [(sheet_path, start_t, end_t)]."""
    if not keyframes:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    per_sheet = SHEET_COLUMNS * SHEET_ROWS
    gutter = 4
    font = ImageFont.load_default(size=20)
    sheets = []

    for sheet_idx in range(0, len(keyframes), per_sheet):
        batch = keyframes[sheet_idx : sheet_idx + per_sheet]
        cols = min(SHEET_COLUMNS, len(batch))
        rows = (len(batch) + cols - 1) // cols
        sheet_w = cols * TILE_WIDTH + (cols - 1) * gutter
        sheet_h = rows * TILE_HEIGHT + (rows - 1) * gutter
        sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 24, 24))

        for tile_idx, (timestamp, pil_img) in enumerate(batch):
            tile = fit_tile(pil_img)
            draw = ImageDraw.Draw(tile)
            label = f"[{clock(timestamp)}]"
            bbox = draw.textbbox((0, 0), label, font=font)
            pad_x, pad_y = 8, 5
            box = (
                10,
                10,
                10 + (bbox[2] - bbox[0]) + pad_x * 2,
                10 + (bbox[3] - bbox[1]) + pad_y * 2,
            )
            draw.rectangle(box, fill=(0, 0, 0))
            draw.text((10 + pad_x - bbox[0], 10 + pad_y - bbox[1]), label, fill=(255, 255, 255), font=font)

            col = tile_idx % cols
            row = tile_idx // cols
            x = col * (TILE_WIDTH + gutter)
            y = row * (TILE_HEIGHT + gutter)
            sheet.paste(tile, (x, y))

        number = (sheet_idx // per_sheet) + 1
        sheet_path = (out_dir / f"{prefix}-sheet-{number}.jpg").resolve()
        sheet.save(sheet_path, format="JPEG", quality=85)
        sheets.append((sheet_path, batch[0][0], batch[-1][0]))

    return sheets


def format_segments(segments, paragraph_seconds=PARAGRAPH_SECONDS):
    """Group Whisper segments into timestamped paragraphs, filtering music hallucinations."""
    paragraphs = []
    start = None
    for seg in segments:
        no_speech = getattr(seg, "no_speech_prob", 0.0) or 0.0
        text = " ".join((seg.text or "").split())
        if not text or no_speech > 0.7:
            continue
        seconds = float(seg.start or 0.0)
        if start is None or seconds - start >= paragraph_seconds:
            start = seconds
            paragraphs.append([f"[{clock(seconds)}]"])
        paragraphs[-1].append(text)
    return "\n\n".join(" ".join(words) for words in paragraphs)


class Transcriber:
    """Lazy Whisper loader shared across all reels in a run."""

    def __init__(self, model_name="base"):
        self.model_name = model_name
        self._model = None

    def transcribe(self, media_path):
        if self._model is None:
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
        segments, info = self._model.transcribe(
            str(media_path),
            vad_filter=True,
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            compression_ratio_threshold=2.4,
        )
        text = format_segments(segments)
        return info.language, text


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

    # If the chosen video container lacked audio, check whether a separate audio stream exists.
    audio_source = media_path
    if not has_audio and any(
        f.get("acodec") not in (None, "none") for f in (info_entry.get("formats") or [])
    ):
        audio_url = info_entry.get("webpage_url") or info_entry.get("url")
        if audio_url:
            audio_tmpl = str(Path(media_path).with_name(f"{prefix}-audio.%(ext)s"))
            with YoutubeDL(
                {"format": "bestaudio/best", "outtmpl": audio_tmpl, "quiet": True, "noprogress": True, "logger": StderrLogger()}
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


def ingest_url(target, out_dir, transcriber, cookies=None, cookies_from_browser=None):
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
        if not (info.get("channel") or info.get("uploader") or first.get("channel") or first.get("uploader")):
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
        help="Directory where visual contact sheets are written",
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
