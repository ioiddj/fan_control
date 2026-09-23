#!/usr/bin/env bash
# Uninstall fan-control
set -euo pipefail

echo "Uninstalling fan-control..."
rm -f /usr/local/bin/fan-control
rm -f /usr/local/bin/fan-control-launch
rm -f ~/.local/share/applications/fan-control.desktop
command -v update-desktop-database &>/dev/null && update-desktop-database ~/.local/share/applications/ 2>/dev/null || true
echo "Done."
