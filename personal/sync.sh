#!/usr/bin/env bash
set -euo pipefail

# Links shared skills and global rules for Claude Code, Antigravity, and Agent Skills harnesses.
# Re-run after `git pull` to keep all harnesses in sync on this machine.

REPO="$(cd "$(dirname "$0")/.." && pwd)"
DESTS=(
  "$HOME/.claude/skills"
  "$HOME/.agents/skills"
  "$HOME/.gemini/config/skills"
)

names=()
srcs=()
for root in "$REPO/skills" "$REPO/personal/skills"; do
  [ -d "$root" ] || continue
  while IFS= read -r -d '' skill_md; do
    src="$(dirname "$skill_md")"
    names+=("$(basename "$src")")
    srcs+=("$src")
  done < <(find "$root" -name SKILL.md -not -path '*/node_modules/*' -not -path '*/deprecated/*' -not -path '*/misc/*' -print0)
done

for DEST in "${DESTS[@]}"; do
  mkdir -p "$DEST"
  for i in "${!names[@]}"; do
    name="${names[$i]}"
    src="${srcs[$i]}"
    target="$DEST/$name"
    if [ -e "$target" ] && [ ! -L "$target" ]; then
      rm -rf "$target"
    fi
    ln -sfn "$src" "$target"
  done
  echo "synced ${#names[@]} skills -> $DEST"
done

mkdir -p "$HOME/.claude" "$HOME/.gemini/config/rules"
ln -sfn "$REPO/personal/rules.md" "$HOME/.claude/CLAUDE.md"
ln -sfn "$REPO/personal/rules.md" "$HOME/.gemini/config/rules/richard.md"
echo "linked global rules -> ~/.claude/CLAUDE.md and ~/.gemini/config/rules/richard.md"
