#!/bin/bash
set -e

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TARGET_BASE="$HOME/Music/Ableton/User Library/Remote Scripts"
TARGET_DIR="$TARGET_BASE/AbletonWebRemote"
SOURCE_DIR="$ROOT_DIR/remote_script/AbletonWebRemote"

echo "============================================================"
echo "  Ableton Web Remote — Installer for Ableton Live 12 (macOS)"
echo "============================================================"
echo ""

if [ ! -d "$SOURCE_DIR" ]; then
  echo "ERROR: Could not find $SOURCE_DIR"
  read -n 1 -s -r -p "Press any key to close..."
  echo ""
  exit 1
fi

mkdir -p "$TARGET_BASE"
rm -rf "$TARGET_DIR"
cp -R "$SOURCE_DIR" "$TARGET_DIR"
rm -rf "$TARGET_DIR/__pycache__"

echo "Installed AbletonWebRemote to:"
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
echo "Tip: Double-click 'mac/Open-Remote.command' to open the QR code"
echo "in your browser so your bandmates can scan it!"
echo ""
read -n 1 -s -r -p "Press any key to close..."
echo ""
