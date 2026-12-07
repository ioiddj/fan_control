#!/usr/bin/env bash
# Wrapper script for launching fan-control-gui in a new terminal.
# This handles the case where double-clicking a .desktop file
# needs to spawn a terminal window.

# Find a terminal emulator.
# Prefer terminals that work non-interactively; gnome-terminal fails here
# with "Failed to get screen from object path" (ISS-002).
TERM=""
for t in xfce4-terminal konsole mate-terminal alacritty kitty wezterm xterm gnome-terminal; do
    if command -v "$t" &>/dev/null; then
        TERM="$t"
        break
    fi
done

# Find the binary
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN=""
# `fan-control` is the headless CLI alias since CHG-028; the GUI binary is
# `fan-control-gui` on an installed system. In a source checkout, the
# scripts/fan-control file is still the GUI entry point.
if [ -x "$SCRIPT_DIR/fan-control" ]; then
    BIN="$SCRIPT_DIR/fan-control"
elif [ -x "/usr/local/bin/fan-control-gui" ]; then
    BIN="/usr/local/bin/fan-control-gui"
elif [ -x "$HOME/.local/bin/fan-control-gui" ]; then
    BIN="$HOME/.local/bin/fan-control-gui"
fi

if [ -z "$BIN" ]; then
    echo "ERROR: fan-control-gui binary not found" >&2
    exit 1
fi

if [ -n "$TERM" ] && [ "$TERM" != "xterm" ]; then
    # Dedicated terminal emulator — open a new window
    case "$TERM" in
        gnome-terminal)    "$TERM" -- "$BIN" ;;
        konsole)           "$TERM" -e "$BIN" ;;
        xfce4-terminal)    "$TERM" -e "$BIN" ;;
        mate-terminal)     "$TERM" -e "$BIN" ;;
        alacritty)         "$TERM" "$BIN" ;;
        kitty)             "$TERM" "$BIN" ;;
        wezterm)           "$TERM" "$BIN" ;;
        *)                 "$TERM" -e "$BIN" ;;
    esac
else
    # Fallback: run directly (user must already be in a terminal)
    exec "$BIN"
fi
