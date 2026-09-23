#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

case "${1:-}" in
    --cli|cli)
        shift
        exec "$DIR/.venv/bin/python" -m fan_control.cli "$@"
        ;;
    *)
        exec "$DIR/.venv/bin/python" -m fan_control
        ;;
esac
