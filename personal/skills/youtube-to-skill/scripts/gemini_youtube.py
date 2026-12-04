# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Independent second-reader pass: ask Gemini API to watch a public YouTube URL natively."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

EXIT_NO_API_KEY = 2
DEFAULT_MODEL = "gemini-2.5-flash"
DEFAULT_ENDPOINT_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_ENV_FILE = Path.home() / ".config" / "skills" / "gemini.env"

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

TUTORIAL_EXTRACTION_PROMPT = """Watch this tutorial end-to-end (both continuous video and spoken audio) and produce a technical extraction in Markdown so an engineer can turn the procedure into a repeatable automation or agent skill.

Include four sections:

1. ## Prerequisites and Environment
   Every tool, runtime, package, credential, OS setting, or starting state shown on screen or stated aloud, with [M:SS] timestamps.

2. ## Chronological Beat Timeline
   Every distinct step in order. For each beat, write:
   - `[M:SS]` **Action**: what changed on screen and what was said.
   - Exact commands, flags, file paths, config snippets, URLs, prompts, or UI clicks visible on screen (transcribe code and terminal lines verbatim).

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
        raise ValueError(f"Expected a single YouTube video URL, got: {url}")

    return f"https://www.youtube.com/watch?v={video_id}"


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


def watch_youtube_with_gemini(
    canonical_url,
    api_key,
    *,
    model=DEFAULT_MODEL,
    endpoint_base=DEFAULT_ENDPOINT_BASE,
    prompt=TUTORIAL_EXTRACTION_PROMPT,
    timeout=240,
):
    """Call Gemini generateContent with file_data.file_uri pointing at the public YouTube URL."""
    endpoint = f"{endpoint_base.rstrip('/')}/models/{urllib.parse.quote(model)}:generateContent"
    payload = {
        "contents": [
            {
                "parts": [
                    {"file_data": {"file_uri": canonical_url}},
                    {"text": prompt},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.1},
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Public YouTube video URL")
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Gemini model name (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--endpoint-base",
        default=DEFAULT_ENDPOINT_BASE,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args(argv)

    try:
        canonical_url = normalize_youtube_url(args.url)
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
        analysis = watch_youtube_with_gemini(
            canonical_url,
            api_key,
            model=args.model,
            endpoint_base=args.endpoint_base,
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        "\n\n".join(
            [
                f"# Gemini Native Video Read ({args.model})",
                f"- URL: {canonical_url}",
                analysis,
            ]
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
