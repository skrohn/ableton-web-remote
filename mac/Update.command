#!/bin/bash
set -e

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REPO="skrohn/ableton-web-remote"
FALLBACK_BRANCH="main"
API_URL="https://api.github.com/repos/${REPO}/releases/latest"

echo "============================================================"
echo "  Ableton Web Remote — Updater (macOS)"
echo "============================================================"
echo ""
echo "Checking latest release on GitHub (${REPO})..."

TAG=""
if RELEASE_JSON="$(curl -fsSL -H "Accept: application/vnd.github+json" "$API_URL" 2>/dev/null)"; then
  TAG="$(printf '%s' "$RELEASE_JSON" | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)"
fi

if [ -n "$TAG" ]; then
  ZIP_URL="https://github.com/${REPO}/archive/refs/tags/${TAG}.zip"
  LABEL="$TAG"
else
  ZIP_URL="https://github.com/${REPO}/archive/refs/heads/${FALLBACK_BRANCH}.zip"
  LABEL="${FALLBACK_BRANCH} (latest)"
fi

echo "Downloading Ableton Web Remote ${LABEL}..."

TMP_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

ZIP_FILE="$TMP_DIR/release.zip"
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
EXTRACT_ROOT="$TMP_DIR/extracted"
mkdir -p "$EXTRACT_ROOT"
unzip -q "$ZIP_FILE" -d "$EXTRACT_ROOT"

EXTRACTED_DIR="$(find "$EXTRACT_ROOT" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
if [ -z "$EXTRACTED_DIR" ] || [ ! -d "$EXTRACTED_DIR/remote_script/AbletonWebRemote" ]; then
  echo "ERROR: Unexpected archive layout."
  read -n 1 -s -r -p "Press any key to close..."
  echo ""
  exit 1
fi

echo "Updating files in: $APP_DIR"
cp -R "$EXTRACTED_DIR"/. "$APP_DIR"/
chmod +x "$APP_DIR"/mac/*.command "$APP_DIR"/dev/*.command "$APP_DIR"/dev/server.py 2>/dev/null || true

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
echo "  Updated to ${LABEL}!"
echo "============================================================"
echo "  If Ableton Live 12 is open, restart it once so the"
echo "  updated Remote Script loads."
echo ""
read -n 1 -s -r -p "Press any key to close..."
echo ""
