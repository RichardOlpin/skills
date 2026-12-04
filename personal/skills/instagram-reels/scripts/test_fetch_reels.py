# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "av<17",
#   "faster-whisper",
#   "pillow",
#   "yt-dlp[default]",
# ]
# ///
"""Tests for fetch_reels. End-to-end cases hit real Instagram and real PyAV/Whisper pipelines."""

from dataclasses import dataclass
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile

import av
import numpy as np
from PIL import Image

from fetch_reels import (
    collect_targets,
    extract_media_features,
    follow_redirect,
    format_saved_index,
    format_segments,
    parse_saved_export_data,
    render_contact_sheets,
    resolve_share_url,
)

SCRIPT = Path(__file__).with_name("fetch_reels.py")


@dataclass
class Segment:
    start: float
    text: str
    no_speech_prob: float = 0.0


def build_multiscene_mp4(path: Path):
    """Encode a real 4.5s H.264 + AAC MP4 with 3 distinct color scenes (red, green, blue)."""
    colors = [(220, 30, 30), (30, 200, 50), (30, 70, 220)]
    fps = 10
    with av.open(str(path), mode="w") as container:
        vstream = container.add_stream("libx264", rate=fps)
        vstream.width = 360
        vstream.height = 640
        vstream.pix_fmt = "yuv420p"

        astream = container.add_stream("aac", rate=16000)
        astream.layout = "mono"

        frame_idx = 0
        for color in colors:
            for _ in range(15):  # 1.5s per scene
                img = Image.new("RGB", (360, 640), color)
                vframe = av.VideoFrame.from_image(img)
                vframe.pts = frame_idx
                vframe.time_base = Fraction(1, fps)
                for packet in vstream.encode(vframe):
                    container.mux(packet)
                frame_idx += 1

        for packet in vstream.encode():
            container.mux(packet)

        samples = np.zeros((1, int(16000 * 4.5)), dtype=np.float32)
        aframe = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
        aframe.sample_rate = 16000
        aframe.pts = 0
        for packet in astream.encode(aframe):
            container.mux(packet)
        for packet in astream.encode():
            container.mux(packet)


class SavedExportParsing(unittest.TestCase):
    def test_parses_saved_posts_json_schema(self):
        data = {
            "saved_saved_media": [
                {
                    "title": "creator_one",
                    "string_map_data": {
                        "Saved on": {
                            "href": "https://www.instagram.com/reel/Chunk8-jurw/",
                            "timestamp": 1726000000,
                        }
                    },
                },
                {
                    "title": "creator_two",
                    "string_map_data": {
                        "Post Link": {
                            "value": "https://www.instagram.com/p/BQ0eAlwhDrw/",
                        },
                        "Saved on": {"timestamp": 1726100000},
                    },
                },
            ]
        }
        items = parse_saved_export_data(data)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["url"], "https://www.instagram.com/reel/Chunk8-jurw/")
        self.assertEqual(items[0]["creator"], "creator_one")
        self.assertEqual(items[0]["timestamp"], 1726000000)
        self.assertEqual(items[1]["url"], "https://www.instagram.com/p/BQ0eAlwhDrw/")

    def test_parses_saved_collections_and_filters_by_collection(self):
        data = {
            "saved_saved_collections": [
                {
                    "title": "Collection",
                    "string_map_data": {"Name": {"value": "Homelab"}},
                },
                {
                    "title": "linux_creator",
                    "string_map_data": {
                        "Name": {
                            "href": "https://www.instagram.com/reel/AAA111/",
                            "timestamp": 1726000000,
                        }
                    },
                },
                {
                    "title": "Collection",
                    "string_map_data": {"Name": {"value": "Cooking"}},
                },
                {
                    "title": "chef_creator",
                    "string_map_data": {
                        "Name": {
                            "href": "https://www.instagram.com/reel/BBB222/",
                            "timestamp": 1726050000,
                        }
                    },
                },
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "instagram-export.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr(
                    "your_instagram_activity/saved/saved_collections.json",
                    json.dumps(data),
                )
            all_items, is_batch = collect_targets([str(zip_path)])
            self.assertTrue(is_batch)
            self.assertEqual(len(all_items), 2)
            homelab_only, _ = collect_targets([str(zip_path)], collection_filter="homelab")
            self.assertEqual(len(homelab_only), 1)
            self.assertEqual(homelab_only[0]["url"], "https://www.instagram.com/reel/AAA111/")
            index_md = format_saved_index(all_items)
            self.assertIn("## Homelab (1)", index_md)
            self.assertIn("## Cooking (1)", index_md)


class TranscriptFormatting(unittest.TestCase):
    def test_groups_paragraphs_and_drops_high_no_speech_segments(self):
        segments = [
            Segment(start=0.5, text="First sentence.", no_speech_prob=0.1),
            Segment(start=4.0, text="Second sentence.", no_speech_prob=0.2),
            Segment(start=8.0, text="Music hallucination", no_speech_prob=0.85),
            Segment(start=18.0, text="Next paragraph.", no_speech_prob=0.05),
        ]
        self.assertEqual(
            format_segments(segments),
            "[0:00] First sentence. Second sentence.\n\n[0:18] Next paragraph.",
        )


class ShareRedirectResolution(unittest.TestCase):
    def test_follows_http_redirect_without_following_into_target_page(self):
        class RedirectHandler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(302)
                self.send_header("Location", "https://www.instagram.com/reel/Chunk8-jurw/")
                self.end_headers()

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            resolved = follow_redirect(f"http://127.0.0.1:{port}/share/reel/abc")
            self.assertEqual(resolved, "https://www.instagram.com/reel/Chunk8-jurw/")
            direct = "https://www.instagram.com/reel/Chunk8-jurw/?igsh=abc"
            self.assertEqual(resolve_share_url(direct), direct)
        finally:
            server.shutdown()
            server.server_close()


class MediaFeatureExtraction(unittest.TestCase):
    def test_detects_scene_cuts_and_renders_contact_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            video_path = tmp_path / "scenes.mp4"
            build_multiscene_mp4(video_path)

            duration, has_audio, keyframes = extract_media_features(video_path)
            self.assertTrue(has_audio)
            self.assertGreaterEqual(duration, 4.0)
            self.assertEqual(len(keyframes), 3)

            sheets = render_contact_sheets(keyframes, tmp_path / "frames", "scenes")
            self.assertEqual(len(sheets), 1)
            sheet_path, start_t, end_t = sheets[0]
            self.assertTrue(sheet_path.exists())
            with Image.open(sheet_path) as img:
                self.assertEqual(img.height, 640)
                self.assertGreater(img.width, 1000)
            self.assertLess(start_t, 0.5)
            self.assertGreaterEqual(end_t, 3.0)


class EndToEnd(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            timeout=300,
        )

    def test_fetches_real_instagram_reel_and_writes_contact_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            media_dir = Path(tmp) / "media"
            result = self.run_script(
                "--out",
                str(out_dir),
                "--save-video",
                str(media_dir),
                "https://www.instagram.com/reel/Chunk8-jurw/",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            report_path = Path(result.stdout.strip())
            self.assertEqual(report_path, (out_dir / "report.md").resolve())
            report = report_path.read_text(encoding="utf-8")
            self.assertIn("Chunk8-jurw", report.splitlines()[0])
            self.assertIn("Gingerton", report)
            self.assertIn("## Visual keyframes", report)
            self.assertIn("- Saved video:", report)
            sheet_path = out_dir / "frames" / "Chunk8-jurw-sheet-1.jpg"
            self.assertTrue(sheet_path.exists())
            saved_mp4 = media_dir / "Chunk8-jurw.mp4"
            self.assertTrue(saved_mp4.exists())
            self.assertGreater(saved_mp4.stat().st_size, 1000)

    def test_fetches_real_instagram_carousel_slides(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "carousel"
            result = self.run_script("--out", str(out_dir), "https://www.instagram.com/p/BQ0eAlwhDrw/")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            report = (out_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("### Slide 1", report)
            self.assertIn("### Slide 2", report)
            self.assertIn("### Slide 3", report)

    def test_fails_loudly_for_unavailable_reel(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "missing"
            result = self.run_script("--out", str(out_dir), "https://www.instagram.com/reel/00000000000/")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn("00000000000", result.stderr)


if __name__ == "__main__":
    unittest.main()
