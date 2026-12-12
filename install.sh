#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_NAME="cc-switch-craft"

TARGETS=(
  "$HOME/.gemini/config/skills/$SKILL_NAME"
  "$HOME/.claude/skills/$SKILL_NAME"
  "$HOME/.codex/skills/$SKILL_NAME"
)

for dest in "${TARGETS[@]}"; do
  mkdir -p "$dest/scripts"
  cp "$REPO_DIR/SKILL.md" "$dest/SKILL.md"
  cp "$REPO_DIR/scripts/ccswitch_craft.py" "$dest/scripts/ccswitch_craft.py"
  chmod +x "$dest/scripts/ccswitch_craft.py"
  echo "Installed $SKILL_NAME -> $dest"
done

echo "Done. Copy profile.example.json to a gitignored profile.json when running the CLI."
