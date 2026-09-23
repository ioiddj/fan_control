#!/usr/bin/env bash
# Install fan-control system-wide:
#   1. Copy binary to /usr/local/bin
#   2. Copy launcher wrapper
#   3. Install .desktop file for app launcher
set -euo pipefail

cd "$(dirname "$0")/.."

echo "╔══════════════════════════════════════╗"
echo "║      Installing fan-control          ║"
echo "╚══════════════════════════════════════╝"

# Check binary exists (PyInstaller single-file or Nuitka standalone)
BIN_SRC=""
if [ -f dist/fan-control ]; then
    BIN_SRC="dist/fan-control"
elif [ -f dist/run_build.dist/fan-control ]; then
    BIN_SRC="dist/run_build.dist/fan-control"
else
    echo "ERROR: no built binary found. Build first with:"
    echo "  ./scripts/build-pyinstaller.sh   (preferred)"
    echo "  ./scripts/build-nuitka.sh        (alternative)"
    exit 1
fi
echo "Using binary: $BIN_SRC"

# Install binary (user-local by default; /usr/local/bin if PREFIX set)
PREFIX="${PREFIX:-$HOME/.local/bin}"
mkdir -p "$PREFIX"

# Install binary
echo "Installing binary to $PREFIX/fan-control..."
cp "$BIN_SRC" "$PREFIX/fan-control"
chmod +x "$PREFIX/fan-control"

# Install launcher script
echo "Installing launcher to $PREFIX/fan-control-launch..."
cp scripts/launch.sh "$PREFIX/fan-control-launch"
chmod +x "$PREFIX/fan-control-launch"

# Update .desktop file with correct paths
echo "Installing desktop entry..."
mkdir -p ~/.local/share/applications
sed "s|/home/user/fan_control/scripts/launch.sh|$PREFIX/fan-control-launch|g" \
    fan-control.desktop > ~/.local/share/applications/fan-control.desktop

# Update database
if command -v update-desktop-database &>/dev/null; then
    update-desktop-database ~/.local/share/applications/ 2>/dev/null || true
fi

echo ""
echo "╔══════════════════════════════════════╗"
echo "║  Installed successfully!             ║"
echo "╚══════════════════════════════════════╝"
echo ""
echo "Run from anywhere:  fan-control"
echo "Or find 'Fan Control' in your app launcher."
echo "To uninstall:  rm $PREFIX/fan-control $PREFIX/fan-control-launch ~/.local/share/applications/fan-control.desktop"
