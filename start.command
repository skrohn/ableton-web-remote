#!/bin/bash
set -e

cd "$(dirname "$0")"

find_python() {
  for candidate in \
    "$(command -v python3 2>/dev/null || true)" \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3" \
    "/usr/bin/python3"
  do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then
      if "$candidate" -c "import sys; assert sys.version_info >= (3, 8)" >/dev/null 2>&1; then
        echo "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(find_python || true)"
if [ -z "$PYTHON_BIN" ]; then
  echo "Python 3.8+ is required to run Ableton Web Remote."
  echo "Install it via Homebrew ('brew install python') or Xcode Command Line Tools ('xcode-select --install')."
  read -n 1 -s -r -p "Press any key to close..."
  echo ""
  exit 1
fi

PORT="${PORT:-8080}"
exec "$PYTHON_BIN" server.py --port "$PORT"
