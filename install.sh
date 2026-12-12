#!/usr/bin/env bash
# Linux counterpart to install.bat.
#
# The venv lives OUTSIDE the repo on purpose: the repo may sit on an NTFS drive
# shared with Windows, where symlinks and exec bits are unreliable, and `venv/`
# in the repo is already the Windows venv. A project-specific venv is the
# normal setup. Override the location with PHOTO_STUDIO_VENV.
set -euo pipefail
cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"

VENV="${PHOTO_STUDIO_VENV:-$HOME/venvs/photo_editor}"
PKGS=(numpy pillow onnxruntime PySide6-Essentials huggingface_hub)

echo "[1/5] Preparing virtual environment at $VENV ..."
if [ -x "$VENV/bin/python" ]; then
    echo "      Already exists, reusing."
elif command -v uv >/dev/null 2>&1; then
    # uv hardlinks packages from its cache, which saves disk space.
    uv venv "$VENV"
else
    python3 -m venv "$VENV"
fi

echo "[2/5] Installing dependencies ..."
if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$VENV/bin/python" "${PKGS[@]}"
else
    "$VENV/bin/python" -m pip install --upgrade pip
    "$VENV/bin/python" -m pip install "${PKGS[@]}"
fi

echo "[3/5] Downloading ONNX models (skips files already present) ..."
"$VENV/bin/python" download_models.py

echo "[4/5] Checking system Qt libraries ..."
# Qt 6.5+ needs libxcb-cursor0 for the xcb platform plugin; missing it gives
# an opaque "could not load the Qt platform plugin" error at startup.
# Capture first: with pipefail, `ldconfig | grep -q` can falsely fail when grep
# exits early and ldconfig gets SIGPIPE.
LDCACHE="$(ldconfig -p 2>/dev/null || true)"
if ! grep -q 'libxcb-cursor\.so\.0' <<<"$LDCACHE"; then
    echo "WARNING: libxcb-cursor.so.0 not found. On Debian/Ubuntu run:"
    echo "             sudo apt install libxcb-cursor0"
    echo "         On Wayland, if the app still fails to start, try: QT_QPA_PLATFORM=xcb ./PhotoStudio.sh"
fi

echo "[5/5] Running import smoke test ..."
"$VENV/bin/python" -c "import numpy, PIL, onnxruntime; from PySide6 import QtWidgets, QtGui, QtCore, QtPrintSupport; print('      OK')"

echo "Done. Launch with ./PhotoStudio.sh"
