#!/usr/bin/env bash
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"

GUI_VENV="${GUI_VENV:-$REPO/.venv-gui}"
SCI_VENV="${SCI_VENV:-$REPO/.venv-sci}"

log() { printf '\033[1m==>\033[0m %s\n' "$*"; }

log "GUI/dev venv: $GUI_VENV (--system-site-packages for apt PyGObject/XApp/cairo)"
if [ ! -d "$GUI_VENV" ]; then
  python3 -m venv --system-site-packages "$GUI_VENV"
fi
"$GUI_VENV/bin/pip" install --upgrade pip >/dev/null
"$GUI_VENV/bin/pip" install -e "$REPO/packages/fan-control[dev]" -e "$REPO/packages/fanviz" -e "$REPO/packages/data-collect" pytest-asyncio

log "Analysis venv: $SCI_VENV (separate: system scipy is numpy-1.x-compiled)"
if [ ! -d "$SCI_VENV" ]; then
  python3 -m venv "$SCI_VENV"
fi
"$SCI_VENV/bin/pip" install --upgrade pip >/dev/null
"$SCI_VENV/bin/pip" install -e "$REPO/packages/fanlab" pytest nbclient nbformat >/dev/null || \
  "$SCI_VENV/bin/pip" install -e "$REPO/packages/fanlab" pytest

cat <<'MSG'

Done.
  GUI/dev tests:  .venv-gui/bin/python -m pytest packages/fan-control/tests -q -m "not gui"
  GUI tests:      env -u DISPLAY .venv-gui/bin/python -m pytest ... -q -m gui  (needs Xvfb)
  Fanlab tests:   .venv-sci/bin/python -m pytest packages/fanlab/tests -q
  Full gate:      ./scripts/check.sh
MSG
