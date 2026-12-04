# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Tests for gemini_video URL normalization, credential loading, inline MP4, and Files API."""

import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from gemini_video import (
    EXIT_NO_API_KEY,
    load_gemini_api_key,
    normalize_youtube_url,
    parse_env_file,
    watch_video_with_gemini,
)

SCRIPT = Path(__file__).with_name("gemini_video.py")


class UrlNormalization(unittest.TestCase):
    def test_normalizes_watch_short_and_share_links(self):
        expected = "https://www.youtube.com/watch?v=aN-65z6bvKk"
        self.assertEqual(
            normalize_youtube_url("https://www.youtube.com/watch?v=aN-65z6bvKk&t=42s"),
            expected,
        )
        self.assertEqual(
            normalize_youtube_url("https://youtu.be/aN-65z6bvKk?si=xyz"),
            expected,
        )
        self.assertEqual(
            normalize_youtube_url("https://m.youtube.com/shorts/aN-65z6bvKk"),
            expected,
        )

    def test_rejects_playlist_or_non_youtube_urls(self):
        with self.assertRaises(ValueError):
            normalize_youtube_url("https://www.youtube.com/playlist?list=PL12345")
        with self.assertRaises(ValueError):
            normalize_youtube_url("https://www.instagram.com/reel/Chunk8-jurw/")


class KeyResolution(unittest.TestCase):
    def test_parses_single_quoted_wizard_env_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / "gemini.env"
            env_path.write_text("GEMINI_API_KEY='AIza-test-'\\''quoted'\\'''\n", encoding="utf-8")
            parsed = parse_env_file(env_path)
            self.assertEqual(parsed["GEMINI_API_KEY"], "AIza-test-'quoted'")

    def test_precedence_prefers_env_then_file_then_openbao(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / "gemini.env"
            env_path.write_text("GEMINI_API_KEY='from-file'\n", encoding="utf-8")

            self.assertEqual(
                load_gemini_api_key(
                    env={"GEMINI_API_KEY": "from-env"},
                    env_file=env_path,
                    openbao_reader=lambda: "from-bao",
                ),
                "from-env",
            )
            self.assertEqual(
                load_gemini_api_key(
                    env={},
                    env_file=env_path,
                    openbao_reader=lambda: "from-bao",
                ),
                "from-file",
            )
            self.assertEqual(
                load_gemini_api_key(
                    env={},
                    env_file=Path(tmp) / "missing.env",
                    openbao_reader=lambda: "from-bao\n",
                ),
                "from-bao",
            )
            self.assertIsNone(
                load_gemini_api_key(
                    env={},
                    env_file=Path(tmp) / "missing.env",
                    openbao_reader=lambda: None,
                )
            )


class GeminiHttpAdapter(unittest.TestCase):
    def start_server(self):
        events = {"requests": [], "deleted": []}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                api_key = self.headers.get("x-goog-api-key")
                events["requests"].append({"method": "POST", "path": self.path, "api_key": api_key})

                if api_key != "secret-test-key":
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error": {"message": "invalid api key"}}')
                    return

                if self.path == "/upload/v1beta/files":
                    upload_url = f"http://127.0.0.1:{server.server_address[1]}/upload/session/123"
                    self.send_response(200)
                    self.send_header("X-Goog-Upload-URL", upload_url)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b"{}")
                    return

                if self.path == "/upload/session/123":
                    events["uploaded_bytes"] = raw
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    body = {
                        "file": {
                            "name": "files/reel123",
                            "uri": "https://generativelanguage.googleapis.com/v1beta/files/reel123",
                            "state": "ACTIVE",
                        }
                    }
                    self.wfile.write(json.dumps(body).encode("utf-8"))
                    return

                events["last_body"] = json.loads(raw.decode("utf-8"))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                resp = {
                    "candidates": [
                        {
                            "content": {
                                "parts": [{"text": "## Chronological Beat Timeline\n- `[0:05]` Run `uv init`"}]
                            }
                        }
                    ]
                }
                self.wfile.write(json.dumps(resp).encode("utf-8"))

            def do_DELETE(self):
                events["deleted"].append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, f"http://127.0.0.1:{server.server_address[1]}", events

    def test_youtube_url_uses_file_uri_and_header_key(self):
        server, root, events = self.start_server()
        try:
            source, out = watch_video_with_gemini(
                "https://youtu.be/aN-65z6bvKk",
                "secret-test-key",
                api_root=root,
            )
            self.assertEqual(source, "https://www.youtube.com/watch?v=aN-65z6bvKk")
            self.assertIn("uv init", out)
            parts = events["last_body"]["contents"][0]["parts"]
            self.assertEqual(parts[0]["file_data"]["file_uri"], source)
            self.assertNotIn("secret-test-key", events["requests"][0]["path"])

            with self.assertRaises(RuntimeError) as ctx:
                watch_video_with_gemini("https://youtu.be/aN-65z6bvKk", "wrong-key", api_root=root)
            self.assertIn("HTTP 403", str(ctx.exception))
            self.assertNotIn("wrong-key", str(ctx.exception))
        finally:
            server.shutdown()
            server.server_close()

    def test_small_local_mp4_uses_inline_data(self):
        server, root, events = self.start_server()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                mp4 = Path(tmp) / "reel.mp4"
                mp4.write_bytes(b"fake-mp4-bytes")
                source, out = watch_video_with_gemini(
                    str(mp4),
                    "secret-test-key",
                    api_root=root,
                    inline_max_bytes=1024,
                )
                self.assertEqual(source, str(mp4.resolve()))
                self.assertIn("uv init", out)
                media_part = events["last_body"]["contents"][0]["parts"][0]
                self.assertEqual(media_part["inline_data"]["mime_type"], "video/mp4")
                self.assertEqual(
                    base64.b64decode(media_part["inline_data"]["data"]),
                    b"fake-mp4-bytes",
                )
        finally:
            server.shutdown()
            server.server_close()

    def test_large_local_mp4_uploads_via_files_api_and_cleans_up(self):
        server, root, events = self.start_server()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                mp4 = Path(tmp) / "long.mp4"
                mp4.write_bytes(b"x" * 2048)
                _, out = watch_video_with_gemini(
                    str(mp4),
                    "secret-test-key",
                    api_root=root,
                    inline_max_bytes=100,
                )
                self.assertIn("uv init", out)
                self.assertEqual(events["uploaded_bytes"], b"x" * 2048)
                media_part = events["last_body"]["contents"][0]["parts"][0]
                self.assertEqual(
                    media_part["file_data"]["file_uri"],
                    "https://generativelanguage.googleapis.com/v1beta/files/reel123",
                )
                self.assertEqual(events["deleted"], ["/v1beta/files/reel123"])
        finally:
            server.shutdown()
            server.server_close()

    def test_cli_exits_with_code_2_when_no_key_is_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            clean_env = {
                k: v
                for k, v in dict(os.environ).items()
                if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY")
            }
            clean_env["PATH"] = str(Path(sys.executable).parent)
            mp4 = Path(tmp) / "reel.mp4"
            mp4.write_bytes(b"0000")
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--env-file",
                    str(Path(tmp) / "nonexistent.env"),
                    str(mp4),
                ],
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, EXIT_NO_API_KEY)
            self.assertEqual(result.stdout, "")
            self.assertIn("GEMINI_API_KEY not configured", result.stderr)


if __name__ == "__main__":
    unittest.main()
