#!/usr/bin/env bash
# Supervised long-running collection for the fan degradation study.
#
# Wraps data_collect.runner with the operational concerns a multi-day run needs
# and a bare `python -m data_collect.runner --duration 86400` does not:
#
#   * consent is asserted ONCE here, explicitly, and refused loudly if absent
#   * fan-control posture is made EXPLICIT, because it is part of the
#     experimental condition. The enforcer writes the EC every 1.5 s to hold the
#     profile; that is both the fan's operating point and potentially audible
#     coil activity in the acoustic channel, so a run with it active measures
#     something different from a run without it. The posture is recorded in
#     every manifest regardless of what you choose here.
#
#     --keep-fan-control (the DEFAULT) leaves the enforcer running. The CPU fan
#     on this machine has reached 100C repeatedly; removing its cooling to get a
#     marginally cleaner acoustic channel is a bad trade, and a multi-day run
#     with no CPU cooling is not a risk worth taking for a dataset. Use
#     --stop-fan-control only for a short, supervised run where the acoustic
#     baseline matters more than throughput, and understand you are accepting
#     whatever the thermal guard does about it.
#   * SIGTERM/SIGINT stop the collector cleanly so status.json ends as
#     active=false and the applet shows idle
#   * a preflight refusal is treated as fatal, not "it started anyway"
#
# Usage:
#   scripts/collect-long.sh start [--tier light|medium|full] [--interval N]
#                                  [--hours N] [--label NAME] [--stop-fan-control]
#   scripts/collect-long.sh status
#   scripts/collect-long.sh stop
#
# Consent: requires DATA_COLLECT_CONSENT=1 in the environment for start, plus
# the flags below. This is the same gate
# packages/data-collect/data_collect/consent.py enforces; this script does not
# weaken it, it just makes the long-run invocation readable.

set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$REPO/.venv/bin/python"
# The collector is a workspace member now; run it from its own directory so
# `python -m data_collect.runner` resolves without an install step.
COLLECT_DIR="$REPO/packages/data-collect"
PIDFILE="$REPO/data/.collect.pid"
LOGDIR="$REPO/data/collect-logs"

# Conservative defaults. Tighter than what the fan wants, so the data is not
# produced by a machine pinned at its thermal ceiling.
TIER="light"
INTERVAL=5
HOURS=24
LABEL="long"
CAMERA_OK=""
# Default: leave cooling alone. See the header for why.
STOP_FAN_CONTROL=0

log()  { printf '  %s\n' "$*"; }
die()  { printf 'collect-long: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    start|stop|status) ACTION="$1"; shift ;;
    --tier)     TIER="$2"; shift 2 ;;
    --interval) INTERVAL="$2"; shift 2 ;;
    --hours)    HOURS="$2"; shift 2 ;;
    --label)    LABEL="$2"; shift 2 ;;
    --camera-ok) CAMERA_OK="--camera-ok"; shift ;;
    --keep-fan-control) STOP_FAN_CONTROL=0; shift ;;
    --stop-fan-control) STOP_FAN_CONTROL=1; shift ;;
    *) die "unknown argument: $1" ;;
  esac
done
ACTION="${ACTION:-status}"

is_running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

cmd_status() {
  if is_running; then
    local pid; pid="$(cat "$PIDFILE")"
    log "collecting (pid $pid)"
    local latest
    latest="$(ls -td "$REPO"/data/collect_* 2>/dev/null | head -1)"
    if [ -n "$latest" ] && [ -f "$latest/status.json" ]; then
      /usr/bin/python3 - "$latest" <<'PY'
import json, sys
from pathlib import Path
st = json.loads((Path(sys.argv[1]) / "status.json").read_text())
print(f"  run     : {st['run_id']}")
print(f"  tier    : {st['tier']}   sources: {st['n_sources']}")
print(f"  cadence : {st['interval_s']}s   ticks: {st['tick']}")
print(f"  active  : {st['active']}   {st.get('message','')}")
PY
    fi
  else
    log "not collecting"
  fi
  log "fan-control: $(systemctl is-active fan-enforcer 2>/dev/null || echo unknown) / $(systemctl is-active thermal-guard 2>/dev/null || echo unknown)"
}

cmd_stop() {
  is_running || { log "not running"; return 0; }
  local pid; pid="$(cat "$PIDFILE")"
  log "stopping pid $pid (SIGTERM, so the collector finalises status.json)"
  kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 20); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.5
  done
  kill -0 "$pid" 2>/dev/null && { log "still alive; SIGKILL"; kill -KILL "$pid" 2>/dev/null || true; }
  rm -f "$PIDFILE"
  # Put the fans back under the enforcer's held profile.
  if systemctl is-active --quiet fan-enforcer; then
    log "fan-control: enforcer already active, intent retained"
  else
    log "fan-control: enforcer was stopped for the run; starting it again"
    systemctl --user start fan-enforcer.service 2>/dev/null \
      || sudo -n systemctl start fan-enforcer.service 2>/dev/null \
      || log "  WARNING could not restart fan-enforcer — check cooling"
  fi
  log "stopped"
}

cmd_start() {
  is_running && die "already running (pid $(cat "$PIDFILE")) — stop it first"
  [ -x "$PY" ] || die "missing $PY — see packages/data-collect/README.md for setup"
  [ "${DATA_COLLECT_CONSENT:-}" = "1" ] \
    || die "refusing to start: DATA_COLLECT_CONSENT=1 is not set.
     This collects sensors on this machine; see packages/data-collect/CONSENT.md."

  # Preflight: prove the gate refuses, so a silent bypass is caught before a
  # multi-day run starts.
  if "$PY" -m data_collect.runner --tier "$TIER" >/dev/null 2>&1; then
    die "PREFLIGHT FAILED: the consent gate accepted a run with no consent.
     Refusing to start a long run against a gate that does not refuse."
  fi

  mkdir -p "$LOGDIR" "$(dirname "$PIDFILE")"
  local stamp log_file
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  log_file="$LOGDIR/collect_${stamp}_${LABEL}.log"

  # Optional: stop fan_control for a short supervised acoustic run.
  local enforcer_was_active=0
  if [ "$STOP_FAN_CONTROL" -eq 1 ] \
     && { systemctl is-active --quiet fan-enforcer 2>/dev/null \
       || systemctl --user is-active --quiet fan-enforcer 2>/dev/null; }; then
    enforcer_was_active=1
    log "stopping fan-enforcer (it writes the EC every 1.5s; that is audible)"
    systemctl --user stop fan-enforcer.service 2>/dev/null \
      || sudo -n systemctl stop fan-enforcer.service 2>/dev/null \
      || log "  WARNING could not stop fan-enforcer — acoustic baseline will be contaminated"
    # The guard stays on: it is the safety net and it only throttles on heat.
  elif [ "$STOP_FAN_CONTROL" -eq 0 ]; then
    log "fan-control: left RUNNING (default). Acoustic baseline will include"
    log "  the enforcer's 1.5s EC writes; recorded in the manifest as posture."
    log "  Use --stop-fan-control for a short supervised acoustic-pure run."
  fi
  # shellcheck disable=SC2064
  trap "log 'interrupted; restoring fan-control'; [ $enforcer_was_active -eq 1 ] && { systemctl --user start fan-enforcer.service 2>/dev/null || sudo -n systemctl start fan-enforcer.service 2>/dev/null || true; }; rm -f '$PIDFILE'" INT TERM

  log "starting: tier=$TIER interval=${INTERVAL}s hours=$HOURS label=$LABEL"
  log "log: $log_file"
  # shellcheck disable=SC2086
  ( cd "$COLLECT_DIR" && "$PY" -m data_collect.runner --tier "$TIER" --i-have-permission $CAMERA_OK \
      --interval "$INTERVAL" --duration "$(python3 -c "print(int($HOURS*3600))")" \
      --label "$LABEL" ) >>"$log_file" 2>&1 &
  echo $! > "$PIDFILE"
  log "pid $(cat "$PIDFILE")"
  log "check with: scripts/collect-long.sh status"
}

case "$ACTION" in
  start)  cmd_start ;;
  stop)   cmd_stop ;;
  status) cmd_status ;;
esac
