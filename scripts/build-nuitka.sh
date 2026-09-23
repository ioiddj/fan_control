#!/usr/bin/env bash
# Build fan-control with Nuitka
set -euo pipefail

cd "$(dirname "$0")/.."

# Find python (prefer venv)
PYTHON=""
if [ -x ".venv/bin/python" ]; then
    PYTHON=".venv/bin/python"
else
    PYTHON="python3"
fi

echo "╔══════════════════════════════════════╗"
echo "║   Building fan-control (Nuitka)      ║"
echo "╚══════════════════════════════════════╝"
echo "Using: $PYTHON"

# Clean previous builds
rm -rf build/ dist/ fan-control.bin fan-control.dist/

# Build with Nuitka
# --standalone: self-contained folder (avoids AV false positives from --onefile)
# --follow-imports: include all imported modules
# --include-package-data: include data files from packages
$PYTHON -m nuitka \
    --standalone \
    --follow-imports \
    --include-package-data=textual \
    --include-package-data=pyfiglet \
    --include-package-data=plotext \
    --include-package-data=rich \
    --output-dir=dist \
    --output-filename=fan-control \
    run_build.py

echo ""
echo "╔══════════════════════════════════════╗"
echo "║  Build complete!                     ║"
echo "╚══════════════════════════════════════╝"
echo ""
echo "Binary: dist/run_build.dist/fan-control"
echo "Size:   $(du -sh dist/run_build.dist/ | cut -f1)"
echo ""
echo "Run with: ./dist/run_build.dist/fan-control"
echo "Or install the whole folder: cp -r dist/run_build.dist/ /opt/fan-control/"
