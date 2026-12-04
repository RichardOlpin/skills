# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Independent second-reader pass: ask Gemini API to watch a YouTube URL or local video natively."""

import argparse
import base64
import json
import mimetypes
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

EXIT_NO_API_KEY = 2
DEFAULT_MODEL = "gemini-2.5-flash"
DEFAULT_API_ROOT = "https://generativelanguage.googleapis.com"
DEFAULT_ENV_FILE = Path.home() / ".config" / "skills" / "gemini.env"
INLINE_MAX_BYTES = 15 * 1024 * 1024

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
MIME_BY_SUFFIX = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
}

TUTORIAL_EXTRACTION_PROMPT = """Watch this video end-to-end (both continuous video and spoken audio) and produce a technical extraction in Markdown so an engineer can turn the procedure into a repeatable automation or agent skill.

Include four sections:

1. ## Prerequisites and Environment
   Every tool, runtime, package, credential, OS setting, or starting state shown on screen or stated aloud, with [M:SS] timestamps.

2. ## Chronological Beat Timeline
   Every distinct step in order. For each beat, write:
   - `[M:SS]` **Action**: what changed on screen and what was said.
   - Exact commands, flags, file paths, config snippets, URLs, prompts, or UI clicks visible on screen (transcribe code, notes, and terminal lines verbatim).

3. ## Edge Cases, Warnings, and Verification
   Caveats mentioned or visible, errors encountered during the demo and how they were fixed, and how the author verifies the setup works.

4. ## Ambiguities and Unshown Steps
   Anything blurred, cut away from, pasted without showing its full contents, or inferred rather than directly observed. Prefix each item with `[ambiguous]` or `[inferred]` and cite `[M:SS]`. Do not guess missing characters.
"""


def normalize_youtube_url(url):
    """Normalize watch, youtu.be, shorts, live, or embed URLs to canonical watch URLs."""
    parsed = urllib.parse.urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www.") or host.startswith("m."):
        host = host.split(".", 1)[1]

    video_id = None
    if host == "youtu.be":
        parts = [p for p in parsed.path.split("/") if p]
        if parts:
            video_id = parts[0]
    elif host in ("youtube.com", "youtube-nocookie.com"):
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.path == "/watch":
            qs = urllib.parse.parse_qs(parsed.query)
            video_id = (qs.get("v") or [None])[0]
        elif len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v"):
            video_id = parts[1]

    if not video_id or not VIDEO_ID_RE.match(video_id):
        raise ValueError(
            f"Expected a single YouTube video URL or a local video file path, got: {url}"
        )

    return f"https://www.youtube.com/watch?v={video_id}"


def guess_video_mime(path):
    suffix = Path(path).suffix.lower()
    if suffix in MIME_BY_SUFFIX:
        return MIME_BY_SUFFIX[suffix]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "video/mp4"


def parse_env_file(path):
    """Parse KEY=VALUE lines (single-quoted, double-quoted, or bare) from a dotenv file."""
    path = Path(path)
    if not path.is_file():
        return {}
    values = {}
    escaped_sq = "'\\''"
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val.startswith("'") and val.endswith("'"):
            val = val[1:-1].replace(escaped_sq, "'")
        elif len(val) >= 2 and val.startswith('"') and val.endswith('"'):
            val = val[1:-1]
        values[key] = val
    return values


def read_openbao_gemini_key():
    """Read erebor/gemini api_key from local OpenBao if secrets-bootstrap is running."""
    cmd = [
        "docker",
        "exec",
        "secrets-bootstrap",
        "sh",
        "-c",
        "BAO_ADDR=http://openbao:8200 BAO_TOKEN=$(cat /tmp/token) bao kv get -mount=secret -field=api_key erebor/gemini",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    value = proc.stdout.strip()
    return value or None


def load_gemini_api_key(*, env=None, env_file=DEFAULT_ENV_FILE, openbao_reader=read_openbao_gemini_key):
    """Resolve GEMINI_API_KEY from environment, ~/.config/skills/gemini.env, or OpenBao."""
    env_map = os.environ if env is None else env
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = (env_map.get(name) or "").strip()
        if val:
            return val

    if env_file is not None:
        file_vals = parse_env_file(env_file)
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            val = (file_vals.get(name) or "").strip()
            if val:
                return val

    if openbao_reader is not None:
        val = openbao_reader()
        if val:
            return val.strip()

    return None


def _http_json(url, *, api_key, method="GET", body=None, headers=None, timeout=240):
    req_headers = {"x-goog-api-key": api_key}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.headers, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            err_json = json.loads(exc.read().decode("utf-8", errors="replace"))
            detail = (err_json.get("error") or {}).get("message") or ""
        except json.JSONDecodeError:
            detail = ""
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"Gemini API HTTP {exc.code}{suffix}") from None
    except OSError as exc:
        raise RuntimeError(f"Gemini API request failed: {exc}") from None


def upload_video_file(video_path, api_key, *, api_root=DEFAULT_API_ROOT, timeout=240):
    """Upload a local video via Gemini resumable Files API and wait until ACTIVE."""
    video_path = Path(video_path)
    mime_type = guess_video_mime(video_path)
    raw_bytes = video_path.read_bytes()
    start_url = f"{api_root.rstrip('/')}/upload/v1beta/files"
    metadata = json.dumps({"file": {"display_name": video_path.name}}).encode("utf-8")

    resp_headers, _ = _http_json(
        start_url,
        api_key=api_key,
        method="POST",
        body=metadata,
        headers={
            "Content-Type": "application/json",
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(len(raw_bytes)),
            "X-Goog-Upload-Header-Content-Type": mime_type,
        },
        timeout=timeout,
    )
    upload_url = resp_headers.get("X-Goog-Upload-URL") or resp_headers.get("x-goog-upload-url")
    if not upload_url:
        raise RuntimeError("Gemini Files API did not return an upload URL")

    _, uploaded = _http_json(
        upload_url,
        api_key=api_key,
        method="POST",
        body=raw_bytes,
        headers={
            "Content-Length": str(len(raw_bytes)),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        },
        timeout=timeout,
    )
    file_info = uploaded.get("file") or uploaded
    file_name = file_info.get("name")
    file_uri = file_info.get("uri")
    if not file_name or not file_uri:
        raise RuntimeError("Gemini Files API response missing file name or uri")

    deadline = time.monotonic() + timeout
    while file_info.get("state") == "PROCESSING":
        if time.monotonic() > deadline:
            raise RuntimeError("Timed out waiting for Gemini video processing")
        time.sleep(2)
        _, polled = _http_json(
            f"{api_root.rstrip('/')}/v1beta/{file_name}",
            api_key=api_key,
            method="GET",
            timeout=30,
        )
        file_info = polled.get("file") or polled
        if file_info.get("state") == "FAILED":
            raise RuntimeError("Gemini failed to process uploaded video")

    return file_name, file_uri, mime_type


def delete_uploaded_file(file_name, api_key, *, api_root=DEFAULT_API_ROOT):
    try:
        _http_json(
            f"{api_root.rstrip('/')}/v1beta/{file_name}",
            api_key=api_key,
            method="DELETE",
            timeout=30,
        )
    except RuntimeError:
        pass


def generate_from_part(
    media_part,
    api_key,
    *,
    model=DEFAULT_MODEL,
    api_root=DEFAULT_API_ROOT,
    prompt=TUTORIAL_EXTRACTION_PROMPT,
    timeout=240,
):
    endpoint = f"{api_root.rstrip('/')}/v1beta/models/{urllib.parse.quote(model)}:generateContent"
    payload = {
        "contents": [{"parts": [media_part, {"text": prompt}]}],
        "generationConfig": {"temperature": 0.1},
    }
    _, data = _http_json(
        endpoint,
        api_key=api_key,
        method="POST",
        body=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        timeout=timeout,
    )
    candidates = data.get("candidates") or []
    if not candidates:
        feedback = data.get("promptFeedback") or {}
        raise RuntimeError(f"Gemini returned no candidates ({feedback or 'empty response'})")

    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
    if not text:
        reason = candidates[0].get("finishReason") or "unknown"
        raise RuntimeError(f"Gemini returned empty text (finishReason={reason})")
    return text


def watch_video_with_gemini(
    target,
    api_key,
    *,
    model=DEFAULT_MODEL,
    api_root=DEFAULT_API_ROOT,
    prompt=TUTORIAL_EXTRACTION_PROMPT,
    inline_max_bytes=INLINE_MAX_BYTES,
    timeout=240,
):
    """Watch either a public YouTube URL or a local video file via Gemini API."""
    local = Path(target)
    if local.exists() and local.is_file():
        size = local.stat().st_size
        mime_type = guess_video_mime(local)
        if size <= inline_max_bytes:
            encoded = base64.b64encode(local.read_bytes()).decode("ascii")
            media_part = {"inline_data": {"mime_type": mime_type, "data": encoded}}
            text = generate_from_part(
                media_part,
                api_key,
                model=model,
                api_root=api_root,
                prompt=prompt,
                timeout=timeout,
            )
            return str(local.resolve()), text

        file_name, file_uri, mime_type = upload_video_file(
            local, api_key, api_root=api_root, timeout=timeout
        )
        try:
            media_part = {"file_data": {"mime_type": mime_type, "file_uri": file_uri}}
            text = generate_from_part(
                media_part,
                api_key,
                model=model,
                api_root=api_root,
                prompt=prompt,
                timeout=timeout,
            )
            return str(local.resolve()), text
        finally:
            delete_uploaded_file(file_name, api_key, api_root=api_root)

    canonical_url = normalize_youtube_url(target)
    media_part = {"file_data": {"file_uri": canonical_url}}
    text = generate_from_part(
        media_part,
        api_key,
        model=model,
        api_root=api_root,
        prompt=prompt,
        timeout=timeout,
    )
    return canonical_url, text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "target",
        help="Public YouTube URL or local video file path (.mp4, .mov, .webm, .mkv)",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Gemini model name (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--api-root",
        default=DEFAULT_API_ROOT,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args(argv)

    local = Path(args.target)
    if not (local.exists() and local.is_file()):
        try:
            normalize_youtube_url(args.target)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1

    api_key = load_gemini_api_key(env_file=args.env_file)
    if not api_key:
        setup_script = Path(__file__).with_name("setup-gemini-key.sh")
        print(
            f"GEMINI_API_KEY not configured; skipping Gemini second-reader pass "
            f"(run {setup_script} to store a free Google AI Studio key).",
            file=sys.stderr,
        )
        return EXIT_NO_API_KEY

    try:
        source_label, analysis = watch_video_with_gemini(
            args.target,
            api_key,
            model=args.model,
            api_root=args.api_root,
        )
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        "\n\n".join(
            [
                f"# Gemini Native Video Read ({args.model})",
                f"- Source: {source_label}",
                analysis,
            ]
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
