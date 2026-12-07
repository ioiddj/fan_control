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
THERMAL_GUARD_UNIT="/etc/systemd/system/thermal-guard.service"
THERMAL_GUARD_UNIT_SRC="$REPO/scripts/thermal-guard.service"
CLOCK_DBUS_UNIT="/etc/systemd/system/fan-clock-dbus.service"
CLOCK_DBUS_UNIT_SRC="$REPO/scripts/fan-clock-dbus.service"
CLOCK_DBUS_CONF_DST="/etc/dbus-1/system.d/org.fancontrol.ClockSurfaces.conf"
CLOCK_DBUS_CONF_SRC="$REPO/scripts/clock-dbus.conf"
CLOCK_DBUS_ACTIVATION_DST="/usr/share/dbus-1/system-services/org.fancontrol.ClockSurfaces.service"
CLOCK_DBUS_ACTIVATION_SRC="$REPO/scripts/org.fancontrol.ClockSurfaces.service"
STATE_DIR="/etc/fan-control"
STATE_FILE="$STATE_DIR/desired.json"
UDEV_RULE="/etc/udev/rules.d/60-fan-control.rules"
UDEV_LEGACY="/etc/udev/rules.d/95-fan-control.rules"
SUDOERS="/etc/sudoers.d/fan-control-modprobe"
MANIFEST="/var/lib/fan-control/install-manifest"
# The project CLI is shipped under /opt, but the documented operator command
# is `fanctl triage`. Without this link that name resolves to ubuntu-fan's
# /usr/sbin/fanctl, which has no `triage` subcommand. /usr/local/bin precedes
# /usr/sbin on PATH, and the distro binary is left untouched.
CLI_LINK="/usr/local/bin/fanctl"
# The headless CLI is the primary command: install it under all three names
# the docs and operators use — `fanctl` (canonical), plus the short `fan` and
# the friendly `fan-control`. The GUI moves to its own explicit name so a CLI
# alias never shadows the tray launcher.
FAN_LINK="/usr/local/bin/fan"
FAN_CONTROL_LINK="/usr/local/bin/fan-control"
# The GUI launcher must be on PATH for the tray/menu .desktop Exec to work, and
# the .desktop file itself is installed twice: once for the applications menu
# (start menu) and once on the Desktop as a clickable shortcut.
GUI_LINK="/usr/local/bin/fan-control-gui"
DESKTOP_SRC="$REPO/packages/fan-control/assets/fan-control.desktop"
CONTROLLING_USER="${SUDO_USER:-${USER:-user}}"
# Resolve the controlling user's home explicitly. Under sudo, $HOME is /root,
# so deriving the autostart path from it would install the session entry for
# root and the tray would silently never start for the person using the machine.
TARGET_HOME="$(getent passwd "$CONTROLLING_USER" | cut -d: -f6)"
[ -n "$TARGET_HOME" ] || TARGET_HOME="$HOME"
AUTOSTART="$TARGET_HOME/.config/autostart/fan-control.desktop"
MENU_ENTRY="$TARGET_HOME/.local/share/applications/fan-control.desktop"
DESKTOP_SHORTCUT="$TARGET_HOME/Desktop/fan-control.desktop"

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
  [ -f "$THERMAL_GUARD_UNIT" ] && ok "thermal-guard unit present" || bad "thermal-guard unit missing: $THERMAL_GUARD_UNIT"
  [ -f "$CLOCK_DBUS_UNIT" ] && ok "clock-dbus unit present" || bad "clock-dbus unit missing: $CLOCK_DBUS_UNIT"
  [ -f "$CLOCK_DBUS_CONF_DST" ] && ok "clock-dbus D-Bus policy present" || bad "clock-dbus D-Bus policy missing: $CLOCK_DBUS_CONF_DST"
  [ -f "$CLOCK_DBUS_ACTIVATION_DST" ] && ok "clock-dbus activation file present" || bad "clock-dbus activation file missing: $CLOCK_DBUS_ACTIVATION_DST"
  [ -f "$UDEV_RULE" ] && ok "udev rule present" || soft "udev rule missing: $UDEV_RULE"
  [ -f "$SUDOERS" ] && ok "sudoers rule present" || soft "sudoers rule missing: $SUDOERS"
  [ -f "$AUTOSTART" ] && ok "session autostart present" \
                      || soft "no session autostart; the tray will not appear"
  local cli_link target
  for cli_link in "$CLI_LINK" "$FAN_LINK" "$FAN_CONTROL_LINK"; do
    if [ -L "$cli_link" ]; then
      target="$(readlink -f "$cli_link" 2>/dev/null || true)"
      if [ "$target" = "$REPO/scripts/fanctl" ]; then
        ok "CLI on PATH at $cli_link -> checkout"
      else
        bad "DRIFT: $cli_link -> ${target:-?} (expected $REPO/scripts/fanctl)"
        echo "           the alias runs a stale CLI; fix: sudo scripts/install.sh"
      fi
    else
      soft "no CLI link at $cli_link"
    fi
  done
  if [ -L "$GUI_LINK" ]; then
    target="$(readlink -f "$GUI_LINK" 2>/dev/null || true)"
    if [ "$target" = "$REPO/scripts/fan-control" ]; then
      ok "GUI launcher on PATH at $GUI_LINK -> checkout"
    else
      bad "DRIFT: $GUI_LINK -> ${target:-?} (expected $REPO/scripts/fan-control)"
      echo "           the GUI launcher runs a stale script; fix: sudo scripts/install.sh"
    fi
  else
    soft "no GUI launcher at $GUI_LINK; desktop launchers will not start"
  fi
  [ -f "$MENU_ENTRY" ] && ok "start-menu entry present" \
                       || soft "no start-menu entry; Fan Control is absent from the app menu"
  [ -f "$DESKTOP_SHORTCUT" ] && ok "Desktop shortcut present" \
                             || soft "no Desktop shortcut"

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

  # The PATH bootstrap imports ctl.py from the installed package too; a stale
  # copy launches the wrong GUI name (CHG-028) even when the alias is correct.
  local installed_ctl
  installed_ctl="$(installed_module ctl.py)"
  if [ -n "$installed_ctl" ] && [ -f "$installed_ctl" ]; then
    if cmp -s "$installed_ctl" "$REPO/packages/fan-control/fan_control/ctl.py"; then
      ok "installed CLI module matches the working copy"
    else
      bad "DRIFT: $installed_ctl differs from the working copy"
      echo "           the PATH CLI runs this stale copy; fix: sudo scripts/install.sh"
    fi
  fi

  if command -v systemctl >/dev/null 2>&1; then
    local state
    state="$(systemctl is-active fan-enforcer.service 2>/dev/null || true)"
    [ "$state" = "active" ] && ok "fan-enforcer.service active" \
                           || bad "fan-enforcer.service is '${state:-unknown}', fans may be unheld"
    state="$(systemctl is-active thermal-guard.service 2>/dev/null || true)"
    [ "$state" = "active" ] && ok "thermal-guard.service active" \
                           || bad "thermal-guard.service is '${state:-unknown}', thermal guard unavailable"
    state="$(systemctl is-active fan-clock-dbus.service 2>/dev/null || true)"
    [ "$state" = "active" ] && ok "fan-clock-dbus.service active" \
                           || bad "fan-clock-dbus.service is '${state:-unknown}', clock service unavailable"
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
  [ -f "$THERMAL_GUARD_UNIT_SRC" ] || die "missing $THERMAL_GUARD_UNIT_SRC"
  [ -f "$CLOCK_DBUS_UNIT_SRC" ] || die "missing $CLOCK_DBUS_UNIT_SRC"
  [ -f "$CLOCK_DBUS_CONF_SRC" ] || die "missing $CLOCK_DBUS_CONF_SRC"
  [ -f "$CLOCK_DBUS_ACTIVATION_SRC" ] || die "missing $CLOCK_DBUS_ACTIVATION_SRC"
  [ -f "$REPO/scripts/60-fan-control.rules" ] \
    || die "missing $REPO/scripts/60-fan-control.rules"
  [ -f "$REPO/scripts/fanctl" ] || die "missing $REPO/scripts/fanctl (headless CLI)"
  [ -f "$REPO/scripts/fan-control" ] \
    || die "missing $REPO/scripts/fan-control (GUI launcher)"
  [ -f "$DESKTOP_SRC" ] || die "missing $DESKTOP_SRC (desktop/menu launcher)"
}

# The daemon module as it is installed on this machine, or empty when it
# cannot be found. The unit runs this file, so this is the thing that has to
# match the working copy.
installed_module() {
  # Locate a module in the installed package (defaults to the daemon). Used by
  # --health and by install_daemon_source so refresh and drift check agree.
  local module="${1:-enforce.py}"
  local candidate
  for candidate in \
    "$PKG_VENV"/lib/python*/site-packages/fan_control/"$module" \
    "$PKG_VENV"/lib/python*/dist-packages/fan_control/"$module" \
    /usr/lib/python3*/site-packages/fan_control/"$module"; do
    [ -f "$candidate" ] && { printf '%s\n' "$candidate"; return 0; }
  done
  return 0
}

installed_daemon_module() { installed_module enforce.py; }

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

  # The unit runs the *installed* package, so a rerun must also refresh the
  # Python modules that carry behaviour. Health reports DRIFT and tells the
  # operator to reinstall, but until now reinstalling only removed the
  # vendored copy — the drift never healed. Refresh the live daemon module and
  # the CLI module the PATH bootstrap imports, and restart the service when
  # the daemon actually changed.
  local module installed source daemon_changed=0
  for module in enforce.py ctl.py; do
    installed="$(installed_module "$module")"
    source="$REPO/packages/fan-control/fan_control/$module"
    if [ -n "$installed" ] && [ -f "$installed" ]; then
      if cmp -s "$installed" "$source"; then
        log "installed $module already matches the working copy"
      else
        backup "$installed"
        if [ "$DRY_RUN" -eq 1 ]; then
          log "DRY-RUN  would refresh $installed from $source"
        else
          install -m 0644 -o root -g root "$source" "$installed"
          log "RUN      refreshed installed module $installed"
          [ "$module" = "enforce.py" ] && daemon_changed=1
        fi
      fi
    else
      soft "cannot locate installed $module; package install may be incomplete"
    fi
  done
  if [ "$daemon_changed" -eq 1 ] && command -v systemctl >/dev/null 2>&1; then
    run systemctl restart fan-enforcer.service
    log "RUN      restarted fan-enforcer.service to load the refreshed module"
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

install_thermal_guard() {
  backup "$THERMAL_GUARD_UNIT"
  run install -m 0644 -o root -g root "$THERMAL_GUARD_UNIT_SRC" "$THERMAL_GUARD_UNIT"
  if command -v systemctl >/dev/null 2>&1; then
    run systemctl daemon-reload
    run systemctl enable --now thermal-guard.service
    run systemctl restart thermal-guard.service
  else
    warn "systemctl absent; skipping thermal-guard activation"
  fi
}

install_clock_dbus() {
  backup "$CLOCK_DBUS_UNIT"
  backup "$CLOCK_DBUS_CONF_DST"
  backup "$CLOCK_DBUS_ACTIVATION_DST"
  run install -m 0644 -o root -g root "$CLOCK_DBUS_UNIT_SRC" "$CLOCK_DBUS_UNIT"
  run install -d -m 0755 -o root -g root "$(dirname "$CLOCK_DBUS_CONF_DST")"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "DRY-RUN  would install $CLOCK_DBUS_CONF_DST (user=$CONTROLLING_USER)"
  else
    sed "s/<policy user=\"user\">/<policy user=\"$CONTROLLING_USER\">/" \
      "$CLOCK_DBUS_CONF_SRC" > "$CLOCK_DBUS_CONF_DST"
    chmod 0644 "$CLOCK_DBUS_CONF_DST"
    chown root:root "$CLOCK_DBUS_CONF_DST"
    log "RUN      installed $CLOCK_DBUS_CONF_DST (user=$CONTROLLING_USER)"
  fi
  run install -d -m 0755 -o root -g root "$(dirname "$CLOCK_DBUS_ACTIVATION_DST")"
  run install -m 0644 -o root -g root "$CLOCK_DBUS_ACTIVATION_SRC" "$CLOCK_DBUS_ACTIVATION_DST"

  if command -v systemctl >/dev/null 2>&1; then
    run systemctl daemon-reload
  fi
  # Reload D-Bus config without restarting the daemon on a live desktop.
  if [ "$DRY_RUN" -eq 1 ]; then
    log "DRY-RUN  would reload D-Bus config and start fan-clock-dbus.service"
  else
    if command -v busctl >/dev/null 2>&1; then
      busctl call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig >/dev/null 2>&1 \
        || warn "D-Bus ReloadConfig failed; clock service may need a session restart"
    elif command -v gdbus >/dev/null 2>&1; then
      gdbus call --system --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.ReloadConfig >/dev/null 2>&1 \
        || warn "D-Bus ReloadConfig failed; clock service may need a session restart"
    else
      warn "no busctl/gdbus; cannot reload D-Bus config safely"
    fi
  fi
  if command -v systemctl >/dev/null 2>&1; then
    run systemctl enable --now fan-clock-dbus.service
    run systemctl restart fan-clock-dbus.service
  else
    warn "systemctl absent; skipping fan-clock-dbus activation"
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

install_cli() {
  # Expose the shipped headless bootstrap on PATH under all three names:
  # `fanctl` (canonical), `fan` (short) and `fan-control` (friendly).
  local link
  for link in "$CLI_LINK" "$FAN_LINK" "$FAN_CONTROL_LINK"; do
    backup "$link"
    run ln -sfn "$REPO/scripts/fanctl" "$link"
  done
}

install_launchers() {
  # One GUI launcher on PATH, one start-menu entry and one Desktop shortcut.
  # The .desktop file is installed from the single source asset so the three
  # never drift; TryExec uses the absolute GUI_LINK so a GUI session whose PATH
  # lacks /usr/local/bin still shows a working entry. The headless CLI owns the
  # `fan`/`fan-control` names (installed by install_cli).
  backup "$GUI_LINK"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "DRY-RUN  would link $GUI_LINK -> $REPO/scripts/fan-control"
  else
    mkdir -p "$(dirname "$GUI_LINK")"
    run ln -sfn "$REPO/scripts/fan-control" "$GUI_LINK"
    log "RUN      linked $GUI_LINK -> $REPO/scripts/fan-control"
  fi

  local dest
  for dest in "$MENU_ENTRY" "$DESKTOP_SHORTCUT"; do
    backup "$dest"
    if [ "$DRY_RUN" -eq 1 ]; then
      log "DRY-RUN  would install launcher $dest"
    else
      run install -d -m 0755 -o "$CONTROLLING_USER" -g "$CONTROLLING_USER" "$(dirname "$dest")"
      install -m 0755 -o "$CONTROLLING_USER" -g "$CONTROLLING_USER" "$DESKTOP_SRC" "$dest"
      log "RUN      installed launcher $dest"
    fi
  done
  if command -v update-desktop-database >/dev/null 2>&1 && [ "$DRY_RUN" -eq 0 ]; then
    update-desktop-database "$TARGET_HOME/.local/share/applications" >/dev/null 2>&1 || true
    log "RUN      refreshed applications menu database"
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

  # The menu/Desktop launchers are installed from the asset in
  # install_launchers(), so their Icon line cannot drift from this asset.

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
    backup "$f"
    run rm -f "$f"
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
    echo "thermal_guard_unit=$THERMAL_GUARD_UNIT"
    echo "clock_dbus_unit=$CLOCK_DBUS_UNIT"
    echo "clock_dbus_conf=$CLOCK_DBUS_CONF_DST"
    echo "clock_dbus_activation=$CLOCK_DBUS_ACTIVATION_DST"
    echo "state=$STATE_FILE"
    echo "udev=$UDEV_RULE"
    echo "autostart=$AUTOSTART"
    echo "cli=$CLI_LINK"
    echo "cli_fan=$FAN_LINK"
    echo "cli_fan_control=$FAN_CONTROL_LINK"
    echo "gui_link=$GUI_LINK"
    echo "menu_entry=$MENU_ENTRY"
    echo "desktop_shortcut=$DESKTOP_SHORTCUT"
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
  install_thermal_guard
  install_clock_dbus
  # After the unit, so the service is already running the package by the time
  # the second implementation disappears.
  install_daemon_source
  install_udev_and_sudoers
  install_cli
  install_launchers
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
