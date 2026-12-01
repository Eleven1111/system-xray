#!/usr/bin/env bash
# sync_skill.sh — 将开发仓库通过符号链接挂载为 Antigravity 现役 system-xray skill 单一真源
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET_DIR="${1:-$HOME/.gemini/config/plugins/user-skills/skills/system-xray}"
BACKUP_ROOT="$HOME/.gemini/institution/backups"

mkdir -p "$(dirname "$TARGET_DIR")"

if [ -L "$TARGET_DIR" ]; then
  CURRENT="$(readlink "$TARGET_DIR")"
  if [ "$CURRENT" = "$REPO_ROOT" ]; then
    echo "OK: Symlink already points to $REPO_ROOT"
  else
    ln -sfn "$REPO_ROOT" "$TARGET_DIR"
    echo "UPDATED: Symlink $TARGET_DIR -> $REPO_ROOT (was $CURRENT)"
  fi
elif [ -e "$TARGET_DIR" ]; then
  STAMP="$(date +%Y%m%d-%H%M%S)"
  BK="$BACKUP_ROOT/system-xray-sync-$STAMP"
  mkdir -p "$BACKUP_ROOT"
  mv "$TARGET_DIR" "$BK"
  ln -s "$REPO_ROOT" "$TARGET_DIR"
  echo "BACKED UP existing dir to $BK"
  echo "LINKED: $TARGET_DIR -> $REPO_ROOT"
else
  ln -s "$REPO_ROOT" "$TARGET_DIR"
  echo "LINKED: $TARGET_DIR -> $REPO_ROOT"
fi

# Verify link and SKILL.md readability
RESOLVED="$(readlink "$TARGET_DIR")"
test "$RESOLVED" = "$REPO_ROOT"
test -f "$TARGET_DIR/SKILL.md"
echo "VERIFIED: $(ls -ld "$TARGET_DIR")"
echo "SKILL.md lines: $(wc -l < "$TARGET_DIR/SKILL.md" | tr -d ' ')"
