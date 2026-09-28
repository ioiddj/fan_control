#!/usr/bin/env bash
# Reverse scripts/install.sh.
#
# Removes the system service, the installed enforcer, the udev rule and the
# session autostart entry. Your fan intent is PRESERVED by default: deleting
# someone's chosen fan state because they uninstalled a control panel is a
# nasty surprise, and the file is one command away if they really want it gone.
#
# Usage:
#   scripts/uninstall.sh --dry-run     # show what would be removed
#   scripts/uninstall.sh --purge-intent  # also delete the recorded fan state
set -Eeuo pipefail

LIB_DIR="/usr/local/lib/fan-control"
UNIT="/etc/systemd/system/fan-enforcer.service"
STATE_DIR="/etc/fan-control"
STATE_FILE="$STATE_DIR/desired.json"
UDEV_RULE="/etc/udev/rules.d/60-fan-control.rules"
UDEV_LEGACY="/etc/udev/rules.d/95-fan-control.rules"
SUDOERS="/etc/sudoers.d/fan-control-modprobe"
MANIFEST="/var/lib/fan-control/install-manifest"
CONTROLLING_USER="${SUDO_USER:-${USER:-user}}"
# Resolve the controlling user's home explicitly: under sudo $HOME is /root, so
# deriving the autostart path from it would target root's session.
TARGET_HOME="$(getent passwd "$CONTROLLING_USER" | cut -d: -f6)"
[ -n "$TARGET_HOME" ] || TARGET_HOME="$HOME"
AUTOSTART="$TARGET_HOME/.config/autostart/fan-control.desktop"

DRY_RUN=0
PURGE_INTENT=0

log()  { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
die()  { printf '%s  ERROR: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >&2; exit 1; }

run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    log "DRY-RUN  $*"
  else
    log "RUN      $*"
    "$@"
  fi
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)      DRY_RUN=1 ;;
    --purge-intent) PURGE_INTENT=1 ;;
    -h|--help)      sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done

if [ "$(id -u)" -ne 0 ]; then
  [ "$DRY_RUN" -eq 1 ] && die "--dry-run needs root for an accurate plan; re-run with sudo"
  exec sudo --preserve-env=XDG_CONFIG_HOME "$0" "$@"
fi

log "removing fan-control system integration (dry_run=$DRY_RUN)"

# Stop the surfaces first so nothing re-creates what we are about to delete.
# The bracket keeps the pattern from matching this script's own command line.
# This one is NOT wrapped in run(): it has to stay inside the dry-run guard, or
# a --dry-run would kill the running panel while claiming to change nothing.
if [ "$DRY_RUN" -eq 1 ]; then
  log "DRY-RUN  would stop the tray surface (fan_control.gui.surface)"
else
  if pkill -f 'fan_control[.]gui[.]surface' 2>/dev/null; then
    log "RUN      stopped the tray surface"
  fi
  sleep 1
fi

if command -v systemctl >/dev/null 2>&1; then
  run systemctl disable --now fan-enforcer.service
fi
run rm -f "$UNIT"
run rm -rf "$LIB_DIR"
run rm -f "$UDEV_RULE"
run rm -f "$UDEV_LEGACY"
run rm -f "$SUDOERS"
run rm -f "$MANIFEST"
run rm -f "$AUTOSTART"

if command -v udevadm >/dev/null 2>&1; then
  run udevadm control --reload
fi
if command -v systemctl >/dev/null 2>&1; then
  run systemctl daemon-reload
fi

# Only remove the state dir when it is ours and empty of anything else.
if [ "$PURGE_INTENT" -eq 1 ]; then
  run rm -f "$STATE_FILE"
  run rmdir "$STATE_DIR"
  log "RUN      removed recorded fan intent"
else
  log "kept $STATE_FILE (pass --purge-intent to delete it)"
fi

echo
log "uninstalled. fans revert to BIOS/EC automatic control."
log "note: /home/user/fan_control itself was NOT touched - this only removed"
log "      the system integration, so the checkout and your manual survive."
