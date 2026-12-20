#!/bin/bash
set -e

cd "$(dirname "$0")"

TARGET_BASE="$HOME/Music/Ableton/User Library/Remote Scripts"
TARGET_DIR="$TARGET_BASE/AbletonWebRemote"
SOURCE_DIR="$(pwd)/remote_script/AbletonWebRemote"

echo "============================================================"
echo "  Ableton Web Remote — Installer for Ableton Live 12 (macOS)"
echo "============================================================"
echo ""

if [ ! -d "$SOURCE_DIR" ]; then
  echo "ERROR: Could not find $SOURCE_DIR"
  exit 1
fi

mkdir -p "$TARGET_BASE"
rm -rf "$TARGET_DIR"
cp -R "$SOURCE_DIR" "$TARGET_DIR"
rm -rf "$TARGET_DIR/__pycache__"

echo "Installed self-contained Remote Script to:"
echo "  $TARGET_DIR"
echo ""
echo "Next steps in Ableton Live 12:"
echo "  1. Restart Ableton Live 12 (if it is already open)."
echo "  2. Open Settings (Cmd + ,) -> Link, Tempo & MIDI."
echo "  3. Under 'Control Surface', select: AbletonWebRemote"
echo "     (Leave Input and Output set to 'None'.)"
echo ""
echo "That's it! The web remote starts automatically whenever Ableton"
echo "Live 12 is open (no separate server or Python needed)."
echo ""
echo "Tip: Double-click 'open_remote.command' to open it in your browser"
echo "and tap the QR icon in the top-right to share with your band!"
echo ""
read -n 1 -s -r -p "Press any key to close..."
echo ""
