#!/usr/bin/env bash
# Build fan-control with PyInstaller
set -euo pipefail

cd "$(dirname "$0")/.."

# Find pyinstaller (prefer venv, fallback to system)
PYINSTALLER=""
if [ -x ".venv/bin/pyinstaller" ]; then
    PYINSTALLER=".venv/bin/pyinstaller"
elif command -v pyinstaller &>/dev/null; then
    PYINSTALLER="pyinstaller"
else
    echo "ERROR: pyinstaller not found. Install with: uv pip install pyinstaller"
    exit 1
fi

echo "╔══════════════════════════════════════╗"
echo "║  Building fan-control (PyInstaller)  ║"
echo "╚══════════════════════════════════════╝"
echo "Using: $PYINSTALLER"

# Clean previous builds
rm -rf build/ dist/

# Build
$PYINSTALLER fan-control.spec --clean --noconfirm

echo ""
echo "╔══════════════════════════════════════╗"
echo "║  Build complete!                     ║"
echo "╚══════════════════════════════════════╝"
echo ""
echo "Binary: dist/fan-control"
echo "Size:   $(du -sh dist/fan-control | cut -f1)"
echo ""
echo "Run with: ./dist/fan-control"
echo "Or install: cp dist/fan-control /usr/local/bin/"
