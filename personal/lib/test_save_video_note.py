# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Tests for save_video_note note persistence, deduplication, and INDEX.md rebuilding."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from save_video_note import parse_frontmatter, save_note

SCRIPT = Path(__file__).with_name("save_video_note.py")


class SaveVideoNote(unittest.TestCase):
    def test_writes_note_with_frontmatter_and_rebuilds_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes_dir = Path(tmp) / "videos"
            first = save_note(
                notes_dir,
                platform="instagram",
                video_id="DfSDvq5g14k",
                title="Three layers people pay for in AI plugins",
                creator="@sophias_year_off",
                url="https://www.instagram.com/reel/DfSDvq5g14k/",
                tags=["ai", "skills", "plugins"],
                status="skill-idea",
                summary="Taste=skill, workflow=plugin, presets=picker UI",
                body="## Key takeaways\n- Use a visual preset picker.",
                ingested_date="2026-12-03",
            )
            second = save_note(
                notes_dir,
                platform="youtube",
                video_id="aN-65z6bvKk",
                title="TV Hacking Demo",
                creator="ExampleChannel",
                url="https://www.youtube.com/watch?v=aN-65z6bvKk",
                tags=["security"],
                status="reference",
                summary="Embedded security walkthrough",
                body="## Notes\n- Check firmware ports.",
                ingested_date="2026-12-04",
            )
            self.assertTrue(first.exists())
            self.assertTrue(second.exists())

            meta = parse_frontmatter(first)
            self.assertEqual(meta["id"], "DfSDvq5g14k")
            self.assertEqual(meta["tags"], ["ai", "skills", "plugins"])
            self.assertEqual(meta["status"], "skill-idea")

            index_text = (notes_dir / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("2 saved note(s).", index_text)
            # Newest date appears before older date.
            self.assertLess(index_text.index("TV Hacking Demo"), index_text.index("Three layers"))

    def test_reingesting_same_video_updates_in_place_without_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes_dir = Path(tmp) / "videos"
            original = save_note(
                notes_dir,
                platform="instagram",
                video_id="Db1USzsMNnZ",
                title="YouTube to Agent Engine",
                creator="@jens.heitmann",
                url="https://www.instagram.com/reel/Db1USzsMNnZ/",
                tags=["ai", "skills"],
                status="try-later",
                summary="Dual-reader video to skill workflow",
                body="First draft.",
                ingested_date="2026-12-03",
            )
            updated = save_note(
                notes_dir,
                platform="instagram",
                video_id="Db1USzsMNnZ",
                title="Dual-Reader Video to Skill Engine",
                creator="@jens.heitmann",
                url="https://www.instagram.com/reel/Db1USzsMNnZ/",
                tags=["ai", "skills"],
                status="built",
                summary="Implemented as video-to-skill",
                body="Final notes.",
            )
            self.assertFalse(original.exists())
            self.assertTrue(updated.exists())
            self.assertIn("2026-12-03", updated.name)
            md_files = [p.name for p in notes_dir.glob("*.md") if p.name != "INDEX.md"]
            self.assertEqual(len(md_files), 1)
            index_text = (notes_dir / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("1 saved note(s).", index_text)
            self.assertIn("`built`", index_text)

    def test_cli_accepts_body_from_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes_dir = Path(tmp) / "videos"
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--notes-dir",
                    str(notes_dir),
                    "--platform",
                    "instagram",
                    "--id",
                    "DfA6y1QBMpq",
                    "--title",
                    "AI Video Clipping Workflow",
                    "--creator",
                    "@sophias_year_off",
                    "--url",
                    "https://www.instagram.com/reel/DfA6y1QBMpq/",
                    "--tags",
                    "ai,video,try-later",
                    "--status",
                    "try-later",
                    "--summary",
                    "Mock up 4 font options on a still frame before rendering",
                ],
                input="## Takeaways\n- Still-frame mockup before full render.\n",
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            saved_path = Path(result.stdout.strip())
            self.assertTrue(saved_path.exists())
            self.assertTrue((notes_dir / "INDEX.md").exists())


if __name__ == "__main__":
    unittest.main()
