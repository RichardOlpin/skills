# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "av<17",
#   "faster-whisper",
#   "pillow",
#   "yt-dlp[default]",
# ]
# ///
"""Tests for fetch_youtube. The end-to-end cases hit real YouTube."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from fetch_youtube import format_transcript, pick_track

SCRIPT = Path(__file__).with_name("fetch_youtube.py")


def track(name):
    return [{"ext": "vtt", "url": f"{name}.vtt"}, {"ext": "json3", "url": f"{name}.json3"}]


class PickTrack(unittest.TestCase):
    def test_prefers_creator_subtitles_in_the_spoken_language(self):
        info = {
            "language": "en",
            "subtitles": {"de": track("de"), "en-US": track("creator")},
            "automatic_captions": {"en-orig": track("auto")},
        }
        self.assertEqual(pick_track(info), ("en-US", "creator", "creator.json3"))

    def test_prefers_spoken_language_captions_over_translated_subtitles(self):
        info = {
            "language": "en",
            "subtitles": {"de": track("de")},
            "automatic_captions": {"fr": track("fr"), "en-orig": track("auto")},
        }
        self.assertEqual(pick_track(info), ("en-orig", "automatic", "auto.json3"))

    def test_finds_original_captions_when_language_is_unknown(self):
        info = {"automatic_captions": {"fr": track("fr"), "ja-orig": track("ja")}}
        self.assertEqual(pick_track(info), ("ja-orig", "automatic", "ja.json3"))

    def test_live_chat_is_not_a_transcript(self):
        info = {"subtitles": {"live_chat": [{"ext": "json", "url": "chat"}]}}
        self.assertIsNone(pick_track(info))


class FormatTranscript(unittest.TestCase):
    def test_groups_lines_into_timestamped_paragraphs(self):
        captions = {
            "events": [
                {"tStartMs": 0},
                {"tStartMs": 1000, "segs": [{"utf8": "hello"}, {"utf8": " there"}]},
                {"tStartMs": 2000, "segs": [{"utf8": "\n"}]},
                {"tStartMs": 3000, "segs": [{"utf8": "friend"}]},
                {"tStartMs": 3_700_000, "segs": [{"utf8": "much\nlater"}]},
            ]
        }
        self.assertEqual(
            format_transcript(captions),
            "[0:01] hello there friend\n\n[1:01:40] much later",
        )


class EndToEnd(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=300
        )

    def test_reports_description_transcript_and_top_comments(self):
        result = self.run_script("https://www.youtube.com/watch?v=aN-65z6bvKk")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        out = result.stdout
        self.assertIn("Letting AI Hack Their TVs", out.splitlines()[0])
        description = out.split("\n## Description\n")[1].split("\n## Transcript")[0]
        transcript = out.split("\n## Transcript")[1].split("\n## Top comments")[0]
        comments = out.split("\n## Top comments")[1]
        self.assertTrue(description.strip())
        self.assertIn("[0:00]", transcript)
        self.assertIn("\n25. ", comments)
        self.assertNotIn("\n26. ", comments)

    def test_extracts_landscape_visual_contact_sheets_when_frames_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            frames_dir = Path(tmp) / "frames"
            result = self.run_script(
                "--frames",
                str(frames_dir),
                "--max-frames",
                "8",
                "https://www.youtube.com/watch?v=jNQXAC9IVRw",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertIn("\n## Visual keyframes\n", result.stdout)
            sheet_path = frames_dir / "jNQXAC9IVRw-sheet-1.jpg"
            self.assertTrue(sheet_path.exists())
            with Image.open(sheet_path) as img:
                self.assertGreaterEqual(img.width, 720)
                self.assertGreaterEqual(img.height, 405)

    def test_fails_loudly_for_a_video_that_does_not_exist(self):
        result = self.run_script("https://www.youtube.com/watch?v=00000000000")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("00000000000", result.stderr)


if __name__ == "__main__":
    unittest.main()
