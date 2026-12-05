# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Save a distilled video note to ~/notes/videos/ and rebuild INDEX.md."""

import argparse
from datetime import date
import os
from pathlib import Path
import re
import sys

DEFAULT_NOTES_DIR = Path.home() / "notes" / "videos"
VALID_STATUSES = ("try-later", "skill-idea", "reference", "built", "archived")
EXPERIMENT_STATUSES = ("try-later", "skill-idea")
TOPIC_TAGS = (
    "animation",
    "architecture",
    "claude-code",
    "clipping",
    "marketing",
    "mcp",
    "product",
    "research",
    "side-hustle",
    "skills",
    "video",
    "youtube",
)


def slugify(text, max_len=48):
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (cleaned[:max_len].rstrip("-")) or "video"


def yaml_quote(value):
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def parse_frontmatter(path):
    """Parse simple flat YAML frontmatter from a saved video note."""
    text = Path(path).read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    parts = text.split("\n---\n", 1)
    if len(parts) < 2:
        return {}
    meta = {}
    for line in parts[0].splitlines()[1:]:
        if ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val = raw_val.strip()
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            meta[key] = [
                item.strip().strip('"').strip("'") for item in inner.split(",") if item.strip()
            ]
        elif len(val) >= 2 and val.startswith('"') and val.endswith('"'):
            meta[key] = val[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        else:
            meta[key] = val
    return meta


def topic_tags(tags):
    cleaned = list(dict.fromkeys(t.strip().lower() for t in tags if t.strip()))
    unknown = [t for t in cleaned if t not in TOPIC_TAGS]
    allowed = ", ".join(TOPIC_TAGS)
    if unknown:
        raise ValueError(f"Unknown tag(s): {', '.join(unknown)}. Choose from: {allowed}")
    if not cleaned:
        raise ValueError(f"Give at least one tag. Choose from: {allowed}")
    return cleaned


def format_note(meta, body):
    tags = meta.get("tags") or []
    tags_yaml = "[" + ", ".join(yaml_quote(t) for t in tags) + "]"
    lines = [
        "---",
        f"id: {yaml_quote(meta['id'])}",
        f"platform: {yaml_quote(meta['platform'])}",
        f"title: {yaml_quote(meta['title'])}",
        f"creator: {yaml_quote(meta['creator'])}",
        f"url: {yaml_quote(meta['url'])}",
        f"ingested: {yaml_quote(meta['ingested'])}",
        f"status: {yaml_quote(meta['status'])}",
        f"tags: {tags_yaml}",
        f"summary: {yaml_quote(meta['summary'])}",
        "---",
        "",
        f"# {meta['title']}",
        "",
        body.strip(),
        "",
    ]
    return "\n".join(lines)


def find_existing_note(notes_dir, platform, video_id):
    for path in sorted(notes_dir.glob("*.md")):
        if path.name == "INDEX.md":
            continue
        meta = parse_frontmatter(path)
        if meta.get("platform") == platform and meta.get("id") == video_id:
            return path, meta
    return None, {}


def rebuild_index(notes_dir):
    entries = []
    for path in notes_dir.glob("*.md"):
        if path.name == "INDEX.md":
            continue
        meta = parse_frontmatter(path)
        if not meta.get("title"):
            continue
        entries.append((meta.get("ingested", ""), path.name, meta))

    entries.sort(key=lambda item: (item[0], item[1]), reverse=True)

    def esc(cell):
        return str(cell or "").replace("|", "\\|").replace("\n", " ").strip()

    queue_title = "Experiment queue"
    sections = {queue_title: []}
    for status in VALID_STATUSES:
        if status not in EXPERIMENT_STATUSES:
            sections[status.capitalize()] = []
    sections["Other"] = []

    for ingested, filename, meta in entries:
        status = meta.get("status", "")
        if status in EXPERIMENT_STATUSES:
            title = queue_title
        elif status in VALID_STATUSES:
            title = status.capitalize()
        else:
            title = "Other"
        tags = ", ".join(meta.get("tags") or [])
        title_link = f"[{esc(meta.get('title'))}](./{filename})"
        sections[title].append(
            f"| {esc(ingested)} | `{esc(status)}` | {esc(tags)} "
            f"| {title_link} | {esc(meta.get('creator'))} | {esc(meta.get('summary'))} |"
        )

    lines = ["# Saved Video Notes", "", f"{len(entries)} saved note(s).", ""]
    for title, rows in sections.items():
        if not rows:
            continue
        lines += [
            f"## {title} ({len(rows)})",
            "",
            "| Date | Status | Tags | Title | Creator | Summary |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
            *rows,
            "",
        ]
    index_path = notes_dir / "INDEX.md"
    index_path.write_text("\n".join(lines), encoding="utf-8")
    return index_path


def save_note(
    notes_dir,
    *,
    platform,
    video_id,
    title,
    creator,
    url,
    tags,
    status,
    summary,
    body,
    ingested_date=None,
):
    tags = topic_tags(tags)
    notes_dir = Path(notes_dir)
    notes_dir.mkdir(parents=True, exist_ok=True)

    existing_path, existing_meta = find_existing_note(notes_dir, platform, video_id)
    ingested = ingested_date or existing_meta.get("ingested") or date.today().isoformat()
    safe_id = re.sub(r"[^A-Za-z0-9_-]+", "", video_id) or "item"
    filename = f"{ingested}-{platform}-{safe_id}-{slugify(title)}.md"
    target_path = notes_dir / filename

    meta = {
        "id": video_id,
        "platform": platform,
        "title": title,
        "creator": creator,
        "url": url,
        "ingested": ingested,
        "status": status,
        "tags": tags,
        "summary": summary,
    }
    target_path.write_text(format_note(meta, body), encoding="utf-8")
    if existing_path and existing_path.resolve() != target_path.resolve():
        existing_path.unlink()

    rebuild_index(notes_dir)
    return target_path.resolve()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", required=True, choices=("instagram", "youtube", "local"))
    parser.add_argument("--id", dest="video_id", required=True, help="Video shortcode or ID")
    parser.add_argument("--title", required=True, help="Short descriptive note title")
    parser.add_argument("--creator", required=True, help="Creator handle or channel name")
    parser.add_argument("--url", required=True, help="Canonical source URL or path")
    parser.add_argument(
        "--tags", required=True, help=f"Comma-separated topic tags from: {', '.join(TOPIC_TAGS)}"
    )
    parser.add_argument(
        "--status",
        default="reference",
        choices=VALID_STATUSES,
        help="Note status (default: reference)",
    )
    parser.add_argument("--summary", required=True, help="One-line takeaway for INDEX.md")
    parser.add_argument(
        "--body-file",
        type=Path,
        default=None,
        help="Markdown file containing the distilled note body (reads stdin when omitted)",
    )
    parser.add_argument(
        "--notes-dir",
        type=Path,
        default=Path(os.environ.get("VIDEO_NOTES_DIR") or DEFAULT_NOTES_DIR),
        help=f"Notes directory (default: {DEFAULT_NOTES_DIR})",
    )
    args = parser.parse_args(argv)

    if args.body_file is not None:
        body = args.body_file.read_text(encoding="utf-8")
    else:
        body = sys.stdin.read()

    if not body.strip():
        sys.exit("Note body is empty; pass --body-file or pipe Markdown on stdin.")

    try:
        saved_path = save_note(
            args.notes_dir,
            platform=args.platform,
            video_id=args.video_id,
            title=args.title,
            creator=args.creator,
            url=args.url,
            tags=args.tags.split(","),
            status=args.status,
            summary=args.summary,
            body=body,
        )
    except ValueError as error:
        sys.exit(str(error))
    print(saved_path)


if __name__ == "__main__":
    main()
