#!/bin/bash
set -e

cd "$(dirname "$0")"
APP_DIR="$(pwd)"

REPO="skrohn/ableton-web-remote"
BRANCH="main"
ZIP_URL="https://github.com/${REPO}/archive/refs/heads/${BRANCH}.zip"

echo "============================================================"
echo "  Ableton Web Remote — Updater"
echo "============================================================"
echo ""
echo "Downloading latest version from GitHub (${REPO})..."

TMP_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

ZIP_FILE="$TMP_DIR/latest.zip"
if ! curl -fsSL "$ZIP_URL" -o "$ZIP_FILE"; then
  echo ""
  echo "ERROR: Could not download update from GitHub."
  echo "Check that this Mac is connected to the internet and try again."
  echo ""
  read -n 1 -s -r -p "Press any key to close..."
  echo ""
  exit 1
fi

echo "Extracting update..."
unzip -q "$ZIP_FILE" -d "$TMP_DIR"

EXTRACTED_DIR="$TMP_DIR/ableton-web-remote-${BRANCH}"
if [ ! -d "$EXTRACTED_DIR" ]; then
  echo "ERROR: Unexpected archive layout."
  read -n 1 -s -r -p "Press any key to close..."
  echo ""
  exit 1
fi

echo "Updating files in: $APP_DIR"
# Copy updated files without touching any local .git folder
cp -R "$EXTRACTED_DIR"/. "$APP_DIR"/
chmod +x "$APP_DIR"/*.command "$APP_DIR"/server.py 2>/dev/null || true

# Sync Ableton Live 12 Remote Script automatically
TARGET_BASE="$HOME/Music/Ableton/User Library/Remote Scripts"
TARGET_DIR="$TARGET_BASE/AbletonWebRemote"
SOURCE_DIR="$APP_DIR/remote_script/AbletonWebRemote"

if [ -d "$SOURCE_DIR" ]; then
  mkdir -p "$TARGET_BASE"
  rm -rf "$TARGET_DIR"
  cp -R "$SOURCE_DIR" "$TARGET_DIR"
  rm -rf "$TARGET_DIR/__pycache__"
  echo "Updated Ableton Remote Script in:"
  echo "  $TARGET_DIR"
fi

echo ""
echo "============================================================"
echo "  Update complete!"
echo "============================================================"
echo "  1. If Ableton Live 12 is open, restart it once so the"
echo "     updated Remote Script loads."
echo "  2. Restart 'start.command' if it was already running."
echo ""
read -n 1 -s -r -p "Press any key to close..."
echo ""
