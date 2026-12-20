#!/bin/bash
set -e

URL_FILE="$HOME/Music/Ableton/User Library/Remote Scripts/AbletonWebRemote/current_url.txt"
URL="http://localhost:8080"

if [ -f "$URL_FILE" ]; then
  SAVED="$(tr -d '\r\n' < "$URL_FILE")"
  if [ -n "$SAVED" ]; then
    URL="$SAVED"
  fi
fi

echo "Opening Ableton Web Remote QR Code at: ${URL}/?qr=1"
open "${URL}/?qr=1"
