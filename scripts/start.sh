#!/usr/bin/env bash
# Open Web Controller - one-command launcher for Linux / macOS.
# Creates .venv next to the repo, installs dependencies only when requirements.txt changes,
# then starts the server (the lobby opens in your browser). Extra args are passed through,
# e.g.  scripts/start.sh --backend demo --port 5050
set -euo pipefail
cd "$(dirname "$0")/.."

PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3.9 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.9+ was not found."
  echo "  Install it from https://www.python.org/downloads/ (or: sudo apt install python3 python3-venv)"
  exit 1
fi

# A venv whose creation failed half-way (Debian/Ubuntu without python3-venv leaves .venv/bin/python
# but no pip) is recreated instead of being reused forever.
if [ -d .venv ] && { [ ! -x .venv/bin/python ] || ! .venv/bin/python -m pip --version >/dev/null 2>&1; }; then
  echo "Found an incomplete virtual environment (.venv); recreating it..."
  rm -rf .venv
fi
if [ ! -x .venv/bin/python ]; then
  echo "Creating virtual environment (.venv)..."
  if ! "$PY" -m venv .venv || ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    rm -rf .venv
    PYVER=$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
    echo "Could not create a virtual environment (Python's venv/ensurepip module is missing)."
    echo "  On Debian/Ubuntu run:  sudo apt install python3-venv   (or: sudo apt install python${PYVER}-venv)"
    echo "  Then run this script again."
    exit 1
  fi
fi

STAMP=.venv/.owc-requirements.sha256
HASH=$("$PY" -c 'import hashlib,sys; print(hashlib.sha256(open("requirements.txt","rb").read()).hexdigest())')
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$HASH" ]; then
  echo "Installing dependencies (first run or requirements changed)..."
  .venv/bin/python -m pip install --disable-pip-version-check -q --upgrade pip
  .venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt
  if [ "$(uname -s)" = "Linux" ] && ! .venv/bin/python -c 'import evdev' >/dev/null 2>&1; then
    # Optional real-gamepad driver. It compiles from source; without it the app runs in demo mode.
    echo "Installing the Linux gamepad driver (evdev)..."
    if ! .venv/bin/python -m pip install --disable-pip-version-check -q 'evdev>=1.6'; then
      echo "  evdev could not be built - continuing without it (demo mode, no real gamepad)."
      echo "  To fix: sudo apt install gcc python3-dev linux-libc-dev && .venv/bin/python -m pip install evdev"
    fi
  fi
  echo "$HASH" > "$STAMP"
fi

exec .venv/bin/python app.py "$@"
