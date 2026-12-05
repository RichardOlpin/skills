# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Tests for save_video_note note persistence, deduplication, and INDEX.md rebuilding."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from save_video_note import parse_frontmatter, rebuild_index, save_note

SCRIPT = Path(__file__).with_name("save_video_note.py")


def save_sample(notes_dir, **overrides):
    fields = {
        "platform": "local",
        "video_id": "sample",
        "title": "Sample",
        "creator": "@someone",
        "url": "sample.mp4",
        "tags": ["skills"],
        "status": "reference",
        "summary": "Sample summary",
        "body": "Body.",
        "ingested_date": "2026-12-05",
    }
    return save_note(notes_dir, **{**fields, **overrides})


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
                tags=["skills", "product"],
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
                tags=["research"],
                status="try-later",
                summary="Embedded security walkthrough",
                body="## Notes\n- Check firmware ports.",
                ingested_date="2026-12-04",
            )
            self.assertTrue(first.exists())
            self.assertTrue(second.exists())

            meta = parse_frontmatter(first)
            self.assertEqual(meta["id"], "DfSDvq5g14k")
            self.assertEqual(meta["tags"], ["skills", "product"])
            self.assertEqual(meta["status"], "skill-idea")

            index_text = (notes_dir / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("2 saved note(s).", index_text)
            # Within a section, the newest date appears first.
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
                tags=["skills"],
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
                tags=["skills"],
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
                    "video,clipping",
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

    def test_rejects_tags_outside_the_topic_list_and_writes_nothing(self):
        for tags, expected in ((["skills", "ai"], "Unknown tag(s): ai"), ([], "at least one tag")):
            with self.subTest(tags=tags), tempfile.TemporaryDirectory() as tmp:
                notes_dir = Path(tmp) / "videos"
                with self.assertRaisesRegex(ValueError, re.escape(expected)):
                    save_sample(notes_dir, tags=tags)
                self.assertFalse(notes_dir.exists())

    def test_normalizes_tag_case_and_repeats(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = save_sample(Path(tmp), tags=[" Skills", "skills", "MCP"])
            self.assertEqual(parse_frontmatter(saved)["tags"], ["skills", "mcp"])

    def test_index_lists_experiment_queue_before_other_statuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes_dir = Path(tmp)
            for number, status in enumerate(
                ("archived", "built", "reference", "skill-idea", "try-later")
            ):
                save_sample(
                    notes_dir, video_id=f"id{number}", title=f"Note {status}", status=status
                )
            index_text = (notes_dir / "INDEX.md").read_text(encoding="utf-8")
            sections = re.split(r"^## ", index_text, flags=re.M)[1:]
            self.assertEqual(
                [s.splitlines()[0] for s in sections],
                ["Experiment queue (2)", "Reference (1)", "Built (1)", "Archived (1)"],
            )
            self.assertIn("Note try-later", sections[0])
            self.assertIn("Note skill-idea", sections[0])

    def test_index_keeps_notes_with_unrecognized_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes_dir = Path(tmp)
            saved = save_sample(notes_dir, title="Hand edited")
            saved.write_text(
                saved.read_text(encoding="utf-8").replace(
                    'status: "reference"', 'status: "someday"'
                ),
                encoding="utf-8",
            )
            index_text = rebuild_index(notes_dir).read_text(encoding="utf-8")
            self.assertIn("## Other (1)", index_text)
            self.assertIn("Hand edited", index_text)

    def test_cli_reports_unknown_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--notes-dir",
                    tmp,
                    "--platform",
                    "local",
                    "--id",
                    "x",
                    "--title",
                    "T",
                    "--creator",
                    "c",
                    "--url",
                    "u",
                    "--tags",
                    "ai",
                    "--summary",
                    "s",
                ],
                input="Body.",
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("Unknown tag(s): ai", result.stderr)
            self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
