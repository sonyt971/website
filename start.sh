#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed. Please install Python 3.10+ from https://www.python.org/downloads/"
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
fi

echo "Activating virtual environment and installing dependencies..."
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip >/dev/null
pip install -r requirements.txt

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo
  echo "Note: ffmpeg is not installed. 1080p/4K merging will be disabled until you install it."
  echo "  macOS:          brew install ffmpeg"
  echo "  Ubuntu/Debian:  sudo apt-get install -y ffmpeg"
  echo
fi

echo
echo "Starting ReelFetch at http://127.0.0.1:5000 ..."
python app.py
