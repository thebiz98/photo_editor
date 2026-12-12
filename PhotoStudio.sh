#!/usr/bin/env bash
# Linux launcher (counterpart to PhotoStudio.bat). Venv is created by install.sh.
set -euo pipefail
# readlink -f so launching through a symlink (e.g. from ~/bin) still finds main.py.
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"

VENV="${PHOTO_STUDIO_VENV:-$HOME/venvs/photo_editor}"
if [ ! -x "$VENV/bin/python" ]; then
    echo "Virtual environment not found at $VENV - run ./install.sh first." >&2
    exit 1
fi
exec "$VENV/bin/python" main.py "$@"
