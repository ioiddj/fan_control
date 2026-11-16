#!/usr/bin/env bash
# Install fan-control as a system service + session tray.
#
# The one thing this script exists to guarantee: the parts that must work at
# boot live OUTSIDE the ecryptfs-encrypted home. /home/user is unreadable until
# the user logs in, so anything a boot-time unit points at has to be installed
# under /usr/local or /etc. A unit pointing into the home directory fails on
# every boot with "[Errno 2] No such file or directory" and fans sit unheld.
#
# It also writes a manifest, and --health compares the installed enforcer
# against the working copy, because a stale copy under /usr/local is the
# failure mode that wastes the most time: the fix lands in the repo and nothing
# changes.
#
# Usage:
#   scripts/install.sh              # install (idempotent)
#   scripts/install.sh --dry-run    # show every action, change nothing
#   scripts/install.sh --health     # verify the installed system, no changes
#   scripts/uninstall.sh            # reverse everything this installs
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# The importable package lives in a workspace member, so this is the directory
# that has to be on PYTHONPATH for `python3 -m fan_control...` to resolve.
PKG_DIR="$REPO/packages/fan-control"

LIB_DIR="/usr/local/lib/fan-control"
# Where the vendored copy of the daemon used to live. It is removed, not
# refreshed: a second implementation of the EC write path is the defect
# ISS-011 describes.
ENFORCER_DST="$LIB_DIR/fan_enforcer.py"
# The installed package the unit actually runs.
PKG_VENV="/opt/fan-control/.venv"
UNIT="/etc/systemd/system/fan-enforcer.service"
UNIT_SRC="$REPO/scripts/fan-enforcer.service"
STATE_DIR="/etc/fan-control"
STATE_FILE="$STATE_DIR/desired.json"
UDEV_RULE="/etc/udev/rules.d/60-fan-control.rules"
UDEV_LEGACY="/etc/udev/rules.d/95-fan-control.rules"
SUDOERS="/etc/sudoers.d/fan-control-modprobe"
MANIFEST="/var/lib/fan-control/install-manifest"
CONTROLLING_USER="${SUDO_USER:-${USER:-user}}"
# Resolve the controlling user's home explicitly. Under sudo, $HOME is /root,
# so deriving the autostart path from it would install the session entry for
# root and the tray would silently never start for the person using the machine.
TARGET_HOME="$(getent passwd "$CONTROLLING_USER" | cut -d: -f6)"
[ -n "$TARGET_HOME" ] || TARGET_HOME="$HOME"
AUTOSTART="$TARGET_HOME/.config/autostart/fan-control.desktop"

DRY_RUN=0
ACTION="install"

log()  { printf '%s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
warn() { printf '%s  WARNING: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >&2; }
die()  { printf '%s  ERROR: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >&2; exit 1; }

run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    log "DRY-RUN  $*"
  else
    log "RUN      $*"
    "$@"
  fi
}

need_root() {
  if [ "$(id -u)" -ne 0 ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
      die "--dry-run still needs root for the plan to be accurate; re-run with sudo"
    fi
    log "not root; re-executing under sudo (set CONTROLLING_USER if wrong)"
    exec sudo --preserve-env=CONTROLLING_USER "$0" "$@"
  fi
}

backup() {
  # Every file we overwrite gets a timestamped copy, so a bad install is
  # reversible without needing the original checkout.
  local path="$1"
  [ -e "$path" ] || return 0
  local bak
  bak="${path}.bak.$(date '+%Y%m%d%H%M%S')"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "DRY-RUN  would back up $path -> $bak"
  else
    cp -a "$path" "$bak"
    log "backup   $path -> $bak"
  fi
}

# ── health ───────────────────────────────────────────────────────────────────

health() {
  local fail=0 warn_count=0
  ok()   { printf '  [ OK ]   %s\n' "$1"; }
  bad()  { printf '  [FAIL]   %s\n' "$1"; fail=1; }
  soft() { printf '  [WARN]   %s\n' "$1"; warn_count=$((warn_count + 1)); }

  echo "fan-control health"
  echo

  if [ -f "$ENFORCER_DST" ]; then
    bad "a second implementation of the daemon is installed at $ENFORCER_DST"
    echo "           the daemon now lives in the package; a vendored copy is the"
    echo "           defect ISS-011 describes. fix: sudo scripts/install.sh"
  else
    ok "no vendored daemon copy (the daemon is a package module)"
  fi
  if [ -d "$STATE_DIR" ]; then ok "state dir $STATE_DIR"; else bad "state dir missing: $STATE_DIR"; fi
  [ -f "$STATE_FILE" ] && ok "intent file present" || bad "intent file missing: $STATE_FILE"
  [ -f "$UNIT" ] && ok "unit file present" || bad "unit file missing: $UNIT"
  [ -f "$UDEV_RULE" ] && ok "udev rule present" || soft "udev rule missing: $UDEV_RULE"
  [ -f "$SUDOERS" ] && ok "sudoers rule present" || soft "sudoers rule missing: $SUDOERS"
  [ -f "$AUTOSTART" ] && ok "session autostart present" \
                      || soft "no session autostart; the tray will not appear"

  # The drift check that matters most: the service runs the *installed*
  # package, so the installed module and the working copy must agree.
  local installed_module
  installed_module="$(installed_daemon_module)"
  if [ -n "$installed_module" ] && [ -f "$installed_module" ]; then
    if cmp -s "$installed_module" "$REPO/packages/fan-control/fan_control/enforce.py"; then
      ok "installed daemon module matches the working copy"
    else
      bad "DRIFT: $installed_module differs from the working copy"
      echo "           the service runs the installed copy, so repo edits do nothing."
      echo "           fix: sudo scripts/install.sh"
    fi
  else
    soft "cannot locate the installed daemon module (venv not found under $PKG_DIR)"
  fi

  if command -v systemctl >/dev/null 2>&1; then
    local state
    state="$(systemctl is-active fan-enforcer.service 2>/dev/null || true)"
    [ "$state" = "active" ] && ok "fan-enforcer.service active" \
                           || bad "fan-enforcer.service is '${state:-unknown}', fans may be unheld"
  fi

  # Any surviving world-writable pwm rule is a latent hazard.
  for rule in /etc/udev/rules.d/*fan-control*.rules; do
    [ -e "$rule" ] || continue
    # Strip comments first: the shipped rule explains the old `chmod a+w`
    # mistake in prose, and grepping the raw file would flag its own warning.
    if sed 's/#.*//' "$rule" | grep -q 'chmod a+w'; then
      soft "$rule chmods hwmon pwm world-writable on every device"
    fi
  done
  local live
  live="$(ls -l /sys/class/hwmon/hwmon*/pwm1 2>/dev/null | head -1 | awk '{print $1, $3}')"
  case "$live" in
    ""|"-rw-------"*) ok "pwm attributes are not world-writable" ;;
    *) soft "pwm attributes are $live" ;;
  esac

  if [ -x "$REPO/.venv/bin/pytest" ] || command -v pytest >/dev/null 2>&1; then
    ok "test runner available"
  else
    soft "no pytest available; cannot run the suite"
  fi

  echo
  if [ "$fail" -ne 0 ]; then
    echo "health: FAILED (run: sudo scripts/install.sh)"
    return 1
  fi
  echo "health: OK${warn_count:+ ($warn_count warning(s))}"
  return 0
}

# ── install ──────────────────────────────────────────────────────────────────

require_sources() {
  [ -f "$REPO/packages/fan-control/fan_control/enforce.py" ] \
    || die "missing packages/fan-control/fan_control/enforce.py"
  [ -f "$UNIT_SRC" ] || die "missing $UNIT_SRC"
  [ -f "$REPO/scripts/60-fan-control.rules" ] \
    || die "missing $REPO/scripts/60-fan-control.rules"
}

# The daemon module as it is installed on this machine, or empty when it
# cannot be found. The unit runs this file, so this is the thing that has to
# match the working copy.
installed_daemon_module() {
  local candidate
  for candidate in \
    "$PKG_VENV"/lib/python*/site-packages/fan_control/enforce.py \
    "$PKG_VENV"/lib/python*/dist-packages/fan_control/enforce.py \
    /usr/lib/python3*/site-packages/fan_control/enforce.py; do
    [ -f "$candidate" ] && { printf '%s\n' "$candidate"; return 0; }
  done
  return 0
}

install_daemon_source() {
  # The daemon is a module of the package, not a vendored script.
  #
  # There used to be a second copy of the EC write path at
  # /usr/local/lib/fan-control/fan_enforcer.py, installed from here and run
  # by the unit. Two copies is how the control surface and the daemon came to
  # disagree about the shared cooling register — and the disagreement stopped
  # the CPU fan (ISS-010, ISS-011). So the copy is removed, not refreshed.
  if [ -f "$ENFORCER_DST" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
      log "DRY-RUN  would remove the legacy vendored copy $ENFORCER_DST"
    else
      run rm -f "$ENFORCER_DST"
      log "removed the legacy vendored copy ($ENFORCER_DST)"
    fi
  fi
}

install_state_dir() {
  # Owned by the controlling user, mirroring the udev delegation of raw fan
  # control, so a slider move never demands a password. Root can always read.
  run install -d -m 0755 -o "$CONTROLLING_USER" -g "$CONTROLLING_USER" "$STATE_DIR"
  if [ -f "$STATE_FILE" ]; then
    run chown "$CONTROLLING_USER:$CONTROLLING_USER" "$STATE_FILE"
    run chmod 0644 "$STATE_FILE"
  else
    log "creating default intent (CPU full, GPU fan held off)"
    if [ "$DRY_RUN" -eq 1 ]; then
      log "DRY-RUN  would write default $STATE_FILE"
    else
      # Same shape and formatting the intent spine writes, so the file looks
      # identical whether a tool or this installer created it.
      cat > "$STATE_FILE" <<'JSON'
{
  "version": 2,
  "fans": {
    "1": {
      "pwm": 255,
      "off": false,
      "auto": false
    },
    "3": {
      "pwm": 0,
      "off": true,
      "auto": false
    }
  }
}
JSON
      chown "$CONTROLLING_USER:$CONTROLLING_USER" "$STATE_FILE"
      chmod 0644 "$STATE_FILE"
    fi
  fi
}

install_unit() {
  backup "$UNIT"
  run install -m 0644 -o root -g root "$UNIT_SRC" "$UNIT"
  if command -v systemctl >/dev/null 2>&1; then
    run systemctl daemon-reload
    run systemctl enable fan-enforcer.service
    run systemctl restart fan-enforcer.service
  else
    warn "systemctl absent; skipping unit activation"
  fi
}

install_udev_and_sudoers() {
  backup "$UDEV_RULE"
  run install -m 0644 -o root -g root "$REPO/scripts/60-fan-control.rules" "$UDEV_RULE"
  # The legacy rule chmod'd pwm world-writable on every hwmon device and was
  # only narrowed again by a later rule. Remove it so there is one scoped rule
  # rather than two that contradict each other.
  if [ -f "$UDEV_LEGACY" ]; then
    backup "$UDEV_LEGACY"
    run rm -f "$UDEV_LEGACY"
  fi
  if command -v udevadm >/dev/null 2>&1; then
    run udevadm control --reload
    run udevadm trigger --subsystem-match=hwmon
  fi
  if [ "$DRY_RUN" -eq 0 ]; then
    printf '%%sudo ALL=(root) NOPASSWD: /sbin/modprobe dell_smm_hwmon force=1\n' > "$SUDOERS"
    chmod 0440 "$SUDOERS"
    log "RUN      installed $SUDOERS"
  else
    log "DRY-RUN  would install $SUDOERS"
  fi
}

install_autostart() {
  backup "$AUTOSTART"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "DRY-RUN  would write $AUTOSTART"
    return 0
  fi
  mkdir -p "$(dirname "$AUTOSTART")"
  cat > "$AUTOSTART" <<EOF
[Desktop Entry]
Type=Application
Name=Fan Control
GenericName=Fan tray and control panel
Comment=Tray icon for fan speed, profiles and thermal guard. Click for the control panel.
Exec=env PYTHONPATH=$PKG_DIR /usr/bin/python3 -m fan_control.gui.surface
Icon=fan-control
Categories=System;HardwareSettings;
Keywords=fan;cooling;tray;thermal;dell;alienware;
StartupNotify=false
X-GNOME-Autostart-enabled=true
EOF
  log "RUN      wrote $AUTOSTART"
}

install_icon() {
  # Install the app icon into the controlling user's hicolor theme so
  # desktop launchers and tray icon-name lookups resolve the current asset.
  local src="$PKG_DIR/assets/icons/fan-control.svg"
  [ -f "$src" ] || { warn "icon source missing: $src"; return 0; }

  for dir in \
    "$TARGET_HOME/.local/share/icons/hicolor/scalable/apps" \
    "$TARGET_HOME/.local/share/icons/hicolor/scalable/status"; do
    if [ "$DRY_RUN" -eq 1 ]; then
      log "DRY-RUN  would install icon to $dir/fan-control.svg"
    else
      run install -d -m 0755 -o "$CONTROLLING_USER" -g "$CONTROLLING_USER" "$dir"
      install -m 0644 -o "$CONTROLLING_USER" -g "$CONTROLLING_USER" "$src" "$dir/fan-control.svg"
      log "RUN      installed icon $dir/fan-control.svg"
    fi
  done

  # Keep the user menu launcher icon name in sync if it exists.
  local menu="$TARGET_HOME/.local/share/applications/fan-control.desktop"
  if [ -f "$menu" ]; then
    backup "$menu"
    if [ "$DRY_RUN" -eq 1 ]; then
      log "DRY-RUN  would ensure Icon=fan-control in $menu"
    else
      sed -i 's/^Icon=.*/Icon=fan-control/' "$menu" || true
      log "RUN      updated icon in $menu"
    fi
  fi

  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    if [ "$DRY_RUN" -eq 1 ]; then
      log "DRY-RUN  would refresh icon cache for $TARGET_HOME/.local/share/icons/hicolor"
    else
      gtk-update-icon-cache -f -t "$TARGET_HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
      log "RUN      refreshed hicolor icon cache"
    fi
  fi
}

remove_legacy_desktop_entries() {
  # Pre-unification builds installed separate Tray/Sliders menu entries.
  # The unified app is "Fan Control" only.
  for f in \
    "$TARGET_HOME/.local/share/applications/fan-control-tray.desktop" \
    "$TARGET_HOME/.local/share/applications/fan-control-slider.desktop" \
    /usr/share/applications/fan-control-tray.desktop \
    /usr/share/applications/fan-control-slider.desktop \
    /usr/local/share/applications/fan-control-tray.desktop \
    /usr/local/share/applications/fan-control-slider.desktop; do
    [ -f "$f" ] || continue
    if [ "$DRY_RUN" -eq 1 ]; then
      log "DRY-RUN  would remove legacy $f"
    else
      backup "$f"
      rm -f "$f"
      log "RUN      removed legacy $f"
    fi
  done
}

write_manifest() {
  if [ "$DRY_RUN" -eq 1 ]; then
    log "DRY-RUN  would record manifest $MANIFEST"
    return 0
  fi
  mkdir -p "$(dirname "$MANIFEST")"
  {
    echo "installed=$(date '+%Y-%m-%dT%H:%M:%S%z')"
    echo "repo=$REPO"
    echo "enforcer=$ENFORCER_DST"
    echo "enforcer_sha=$(sha256sum "$ENFORCER_DST" 2>/dev/null | cut -d' ' -f1)"
    echo "unit=$UNIT"
    echo "state=$STATE_FILE"
    echo "udev=$UDEV_RULE"
    echo "autostart=$AUTOSTART"
  } > "$MANIFEST"
  log "RUN      recorded manifest $MANIFEST"
}

main() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --dry-run) DRY_RUN=1 ;;
      --health)  ACTION="health" ;;
      -h|--help)
        sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
        exit 0 ;;
      *) die "unknown option: $1" ;;
    esac
    shift
  done

  if [ "$ACTION" = "health" ]; then
    health
    exit $?
  fi

  require_sources
  need_root "$@"

  log "repo=$REPO user=$CONTROLLING_USER home=$TARGET_HOME dry_run=$DRY_RUN"
  install_state_dir
  install_unit
  # After the unit, so the service is already running the package by the time
  # the second implementation disappears.
  install_daemon_source
  install_udev_and_sudoers
  install_autostart
  install_icon
  remove_legacy_desktop_entries
  write_manifest

  if [ "$DRY_RUN" -eq 1 ]; then
    echo
    log "dry run complete; nothing was changed"
    exit 0
  fi

  echo
  log "installed. verifying:"
  echo
  health
}

main "$@"
