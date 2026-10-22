#!/usr/bin/env python3
"""Supervised long-running collection for the fan degradation study.

Wraps data_collect.runner with the operational concerns a multi-day run needs
and a bare ``--duration 86400`` does not:

* consent is asserted ONCE, explicitly, and refused loudly if absent
* fan-control posture is made explicit, because it is part of the experimental
  condition (see --keep-fan-control / --stop-fan-control below)
* SIGTERM/SIGINT reach the collector, so a supervised stop finalises
  status.json and the applet shows idle rather than a phantom COLLECTING
* a preflight refusal is FATAL: if the consent gate ever stops refusing, the
  long run does not start

Written in Python rather than bash deliberately, per the repo's python-first
rule. The earlier bash version of this script had two real bugs in an afternoon:
it invoked the runner by file path (which fails on its relative imports) and it
called ``wg-quick``-style tooling with assumptions that did not hold. Argument
parsing and validation in shell is where those mistakes live; here they are
unit-testable and the shell layer is gone entirely.

Usage::

    data_collect/long_run.py start [--tier light|medium|full] [--interval N]
                                   [--hours N] [--label NAME] [--stop-fan-control]
    data_collect/long_run.py status
    data_collect/long_run.py stop
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .paths import repo_root

REPO = repo_root()
PIDFILE = REPO / "data" / ".collect.pid"
LOGDIR = REPO / "data" / "collect-logs"

#: Defaults chosen so the data is not produced by a machine pinned at its
#: thermal ceiling, which would make the run unrepresentative.
DEFAULT_TIER = "light"
DEFAULT_INTERVAL = 5.0
DEFAULT_HOURS = 24.0
DEFAULT_LABEL = "long"

TIERS = ("light", "medium", "full")


class Refusal(Exception):
    """Raised when a precondition for starting is not met."""


@dataclass(frozen=True)
class Options:
    tier: str
    interval: float
    hours: float
    label: str
    camera_ok: bool
    stop_fan_control: bool

    @property
    def duration_s(self) -> float:
        return self.hours * 3600.0


# ── helpers ─────────────────────────────────────────────────────────────────

def _systemctl(args: list[str], timeout: float = 10.0) -> str:
    """Run systemctl, returning stdout. Empty string on any failure."""
    try:
        r = subprocess.run(
            ["systemctl", *args],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout or "").strip()


def _is_active(unit: str) -> bool:
    """True when a unit is active, trying user scope then system scope."""
    return _systemctl(["is-active", unit]) == "active" or _systemctl(
        ["--user", "is-active", unit]
    ) == "active"


def _stop_unit(unit: str) -> bool:
    """Stop a unit in whichever scope owns it. True if a stop was issued."""
    for args in (["--user", "stop", unit], ["stop", unit]):
        if _is_active(unit):
            try:
                subprocess.run(["systemctl", *args], capture_output=True,
                               timeout=30, check=False)
            except (OSError, subprocess.SubprocessError):
                continue
            return True
    return False


def _start_unit(unit: str) -> bool:
    for args in (["--user", "start", unit], ["start", unit]):
        try:
            r = subprocess.run(["systemctl", *args], capture_output=True,
                               timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0:
            return True
    return False


def running_pid() -> int | None:
    """PID of a live collector, or None. A stale pidfile is cleaned up."""
    if not PIDFILE.exists():
        return None
    try:
        pid = int(PIDFILE.read_text().strip())
    except (OSError, ValueError):
        PIDFILE.unlink(missing_ok=True)
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        PIDFILE.unlink(missing_ok=True)
        return None
    except PermissionError:
        return pid
    return pid


def latest_run() -> Path | None:
    """Most recently modified collect_* directory, if any."""
    data = REPO / "data"
    if not data.is_dir():
        return None
    candidates = [p for p in data.glob("collect_*") if p.is_dir()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def read_status(run: Path) -> dict:
    try:
        return json.loads((run / "status.json").read_text())
    except (OSError, ValueError):
        return {}


# ── commands ────────────────────────────────────────────────────────────────

def cmd_status() -> int:
    pid = running_pid()
    if pid is None:
        print("  not collecting")
    else:
        print(f"  collecting (pid {pid})")
        run = latest_run()
        if run is not None:
            st = read_status(run)
            if st:
                print(f"  run     : {st.get('run_id')}")
                print(f"  tier    : {st.get('tier')}   sources: {st.get('n_sources')}")
                print(f"  cadence : {st.get('interval_s')}s   ticks: {st.get('tick')}")
                print(f"  active  : {st.get('active')}   {st.get('message', '')}")
    print(f"  fan-control: {_systemctl(['is-active', 'fan-enforcer']) or 'unknown'}"
          f" / {_systemctl(['is-active', 'thermal-guard']) or 'unknown'}")
    return 0


def cmd_stop() -> int:
    pid = running_pid()
    if pid is None:
        print("  not running")
        return 0
    print(f"  stopping pid {pid} (SIGTERM, so the collector finalises status.json)")
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    for _ in range(20):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.5)
    else:
        print("  still alive; SIGKILL")
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    PIDFILE.unlink(missing_ok=True)
    if _is_active("fan-enforcer"):
        print("  fan-control: enforcer already active, intent retained")
    else:
        print("  fan-control: enforcer was stopped for the run; starting it again")
        if not _start_unit("fan-enforcer"):
            print("    WARNING could not restart fan-enforcer - check cooling")
    print("  stopped")
    return 0


def _consent_env_set() -> bool:
    return os.environ.get("DATA_COLLECT_CONSENT") == "1"


def _preflight(tier: str) -> None:
    """Refuse to start if the consent gate does not refuse.

    A long run is exactly the case where a silently-broken gate does the most
    damage: three days of collection nobody meant to authorise.
    """
    r = subprocess.run(
        [sys.executable, "-m", "data_collect.runner", "--tier", tier],
        cwd=REPO, capture_output=True, timeout=60, check=False,
    )
    if r.returncode == 0:
        raise Refusal(
            "PREFLIGHT FAILED: the consent gate accepted a run with no consent. "
            "Refusing to start a long run against a gate that does not refuse."
        )


def cmd_start(opts: Options) -> int:
    if running_pid() is not None:
        raise Refusal(f"already running (pid {running_pid()}) - stop it first")

    if not _consent_env_set():
        raise Refusal(
            "refusing to start: DATA_COLLECT_CONSENT=1 is not set.\n"
            "     This collects sensors on this machine; see packages/data-collect/CONSENT.md."
        )

    _preflight(opts.tier)

    LOGDIR.mkdir(parents=True, exist_ok=True)
    PIDFILE.parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    log_file = LOGDIR / f"collect_{stamp}_{opts.label}.log"

    enforcer_was_active = False
    if opts.stop_fan_control and _is_active("fan-enforcer"):
        enforcer_was_active = True
        print("  stopping fan-enforcer (it writes the EC every 1.5s; that is audible)")
        if not _stop_unit("fan-enforcer"):
            print("    WARNING could not stop fan-enforcer - acoustic baseline "
                  "will be contaminated")
    elif not opts.stop_fan_control:
        print("  fan-control: left RUNNING (default). The acoustic baseline "
              "includes the enforcer's 1.5s EC writes; recorded in the manifest "
              "as posture.")
        print("    Use --stop-fan-control for a short supervised acoustic-pure run.")

    argv = [
        sys.executable, "-m", "data_collect.runner",
        "--tier", opts.tier,
        "--i-have-permission",
        "--interval", str(opts.interval),
        "--duration", str(opts.duration_s),
        "--label", opts.label,
    ]
    if opts.camera_ok:
        argv.append("--camera-ok")

    print(f"  starting: tier={opts.tier} interval={opts.interval}s "
          f"hours={opts.hours} label={opts.label}")
    print(f"  log: {log_file}")

    with log_file.open("ab") as fh:
        proc = subprocess.Popen(argv, cwd=REPO, stdout=fh, stderr=fh)
    PIDFILE.write_text(str(proc.pid), encoding="utf-8")
    print(f"  pid {proc.pid}")

    # Supervise in the foreground so the caller keeps control (Ctrl-C) and the
    # fan-control posture is always restored. The collector itself handles
    # SIGTERM by finalising status.json.
    try:
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
        return 0
    finally:
        PIDFILE.unlink(missing_ok=True)
        if enforcer_was_active:
            print("  restoring fan-enforcer")
            _start_unit("fan-enforcer")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="data_collect/long_run.py",
        description="Supervised long-running collection. Consent is required.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    start = sub.add_parser("start", help="start collecting (foreground, supervised)")
    start.add_argument("--tier", choices=TIERS, default=DEFAULT_TIER)
    start.add_argument("--interval", type=float, default=DEFAULT_INTERVAL)
    start.add_argument("--hours", type=float, default=DEFAULT_HOURS)
    start.add_argument("--label", default=DEFAULT_LABEL)
    start.add_argument("--camera-ok", action="store_true",
                       help="tier 'full' activates /dev/video0")
    start.add_argument("--stop-fan-control", action="store_true",
                       help="stop the enforcer for a short supervised acoustic run "
                            "(the CPU fan is then unprotected - not for long runs)")

    sub.add_parser("status", help="report whether a run is active")
    sub.add_parser("stop", help="stop a run and restore fan-control")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "status":
        return cmd_status()
    if args.command == "stop":
        return cmd_stop()
    try:
        return cmd_start(Options(
            tier=args.tier,
            interval=args.interval,
            hours=args.hours,
            label=args.label,
            camera_ok=args.camera_ok,
            stop_fan_control=args.stop_fan_control,
        ))
    except Refusal as exc:
        print(f"collect-long: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
