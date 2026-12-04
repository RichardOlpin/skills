# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Tests for gemini_youtube URL normalization, credential loading, and HTTP adapter."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from gemini_youtube import (
    EXIT_NO_API_KEY,
    load_gemini_api_key,
    normalize_youtube_url,
    parse_env_file,
    watch_youtube_with_gemini,
)

SCRIPT = Path(__file__).with_name("gemini_youtube.py")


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
            normalize_youtube_url("https://example.com/watch?v=aN-65z6bvKk")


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
    def test_sends_file_uri_and_header_key_without_putting_secret_in_url(self):
        received = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                received["path"] = self.path
                received["api_key"] = self.headers.get("x-goog-api-key")
                received["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                if received["api_key"] != "secret-test-key":
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error": {"message": "invalid api key"}}')
                    return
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

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}/v1beta"
            out = watch_youtube_with_gemini(
                "https://www.youtube.com/watch?v=aN-65z6bvKk",
                "secret-test-key",
                model="gemini-2.5-flash",
                endpoint_base=base,
            )
            self.assertIn("uv init", out)
            self.assertEqual(received["path"], "/v1beta/models/gemini-2.5-flash:generateContent")
            self.assertNotIn("secret-test-key", received["path"])
            parts = received["body"]["contents"][0]["parts"]
            self.assertEqual(
                parts[0]["file_data"]["file_uri"],
                "https://www.youtube.com/watch?v=aN-65z6bvKk",
            )

            with self.assertRaises(RuntimeError) as ctx:
                watch_youtube_with_gemini(
                    "https://www.youtube.com/watch?v=aN-65z6bvKk",
                    "wrong-key",
                    endpoint_base=base,
                )
            self.assertIn("HTTP 403", str(ctx.exception))
            self.assertNotIn("wrong-key", str(ctx.exception))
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
            # Point PATH to python's dir only so `docker` is not invoked during the unit test.
            clean_env["PATH"] = str(Path(sys.executable).parent)
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--env-file",
                    str(Path(tmp) / "nonexistent.env"),
                    "https://youtu.be/aN-65z6bvKk",
                ],
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, EXIT_NO_API_KEY)
            self.assertEqual(result.stdout, "")
            self.assertIn("GEMINI_API_KEY not configured", result.stderr)


import os

if __name__ == "__main__":
    unittest.main()
