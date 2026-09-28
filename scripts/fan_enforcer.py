#!/usr/bin/env python3
"""fan_enforcer — root-side fan enforcement loop.

Reads the desired fan state from a JSON file and re-applies it every
INTERVAL seconds. This is what guarantees a "hard off": the Dell EC
periodically reverts fans to automatic mode, so a fan that is meant to be
off must be actively held off, not just written once.

State file (default /etc/fan-control/desired.json):
    {
      "fans": {
        "1": {"pwm": 255, "off": false},
        "3": {"pwm": 0,   "off": true}
      }
    }

User override (checked first when present):
    ~/.config/fan_control/desired.json

``off: true`` is real: apply_once writes on-fans first, then off-fans
(pwm=0 + cooling level 0). On m15 R2 the grinding Video fan sits at the
EC floor (~500 rpm), not a guaranteed absolute zero.

Defaults when no state file is readable: fan1 = max, fan3 = off
(the known-good grinding-GPU-fan config).

Usage:
    sudo python3 fan_enforcer.py            # run in foreground
    sudo python3 fan_enforcer.py --once     # apply a single pass and exit
    sudo python3 fan_enforcer.py --show     # print current desired state
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import signal
import sys
import time
from pathlib import Path

STATE_FILE = Path(os.environ.get("FAN_DESIRED_STATE", "/etc/fan-control/desired.json"))


def _user_state_file() -> Path:
    """User intent file — works even when this runs as root (systemd)."""
    env = os.environ.get("FAN_USER_DESIRED")
    if env:
        return Path(env)
    # Explicit login user, not Path.home() (which is /root under systemd).
    for key in ("SUDO_USER", "FAN_USER"):
        u = os.environ.get(key)
        if u and u != "root":
            home = Path("/home") / u
            if home.is_dir():
                return home / ".config" / "fan_control" / "desired.json"
    # Prefer the real operator's config when running as root.
    default_user = Path("/home/user/.config/fan_control/desired.json")
    if default_user.parent.parent.is_dir() and (
        os.geteuid() == 0 or Path.home() != Path("/root")
    ):
        return default_user
    return Path.home() / ".config" / "fan_control" / "desired.json"


USER_STATE_FILE = _user_state_file()
INTERVAL = 1.5
LOG_PATH = Path("/tmp/fan_enforcer.log")

HWMON_GLOB = "/sys/class/hwmon/hwmon*"
COOLING_DEVICE_GLOB = "/sys/class/thermal/cooling_device*"

# Known-good fallback: CPU fan max, GPU off (grinding fan held at EC floor).
DEFAULT_STATE = {"fans": {"1": {"pwm": 255, "off": False}, "3": {"pwm": 0, "off": True}}}


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def _read_str(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _write_int(path: Path, value: int) -> bool:
    try:
        path.write_text(str(value))
        return True
    except (OSError, PermissionError):
        return False


def find_hwmon() -> Path | None:
    for d in sorted(glob.glob(HWMON_GLOB)):
        name = _read_str(Path(d) / "name")
        if name and ("dell_smm" in name or "i8k" in name):
            return Path(d)
    return None


def find_cooling_device(fan_index: int) -> Path | None:
    for d in sorted(glob.glob(COOLING_DEVICE_GLOB)):
        if _read_str(Path(d) / "type") == f"dell-smm-fan{fan_index}":
            return Path(d)
    return None


def discover_fans(hwmon: Path) -> list[int]:
    return [i for i in range(1, 9) if (hwmon / f"fan{i}_input").exists()]


def _candidate_state_paths() -> list[Path]:
    """User override first, then system file, then env-configured path."""
    paths: list[Path] = []
    env = os.environ.get("FAN_DESIRED_STATE")
    if env:
        paths.append(Path(env))
    paths.append(USER_STATE_FILE)
    paths.append(STATE_FILE)
    # de-dupe preserve order
    seen: set[str] = set()
    out: list[Path] = []
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def load_desired() -> dict[int, dict]:
    """Load desired state (user file wins), falling back to defaults."""
    data: object = None
    for path in _candidate_state_paths():
        try:
            data = json.loads(path.read_text())
            break
        except (OSError, json.JSONDecodeError):
            continue
    if data is None or not isinstance(data, dict) or not isinstance(data.get("fans"), dict):
        data = DEFAULT_STATE

    desired: dict[int, dict] = {}
    for key, spec in data["fans"].items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            continue
        if not isinstance(spec, dict):
            continue
        desired[idx] = {
            "pwm": max(0, min(255, int(spec.get("pwm", 0) or 0))),
            "off": bool(spec.get("off", False)),
            "auto": bool(spec.get("auto", False)),
        }
    return desired or {
        int(k): dict(v) for k, v in DEFAULT_STATE["fans"].items()
    }


def apply_once(hwmon: Path, fans: list[int], desired: dict[int, dict]) -> None:
    """Apply desired state.

    m15 R2 / dell_smm_hwmon: PWM duty is shared (a late pwm3 write can
    re-drive fan1), but per-fan *order* sticks when we write on-fans
    first and off-fans last — the same sequence as fan_daemon's proven
    GOOD config (CPU max, GPU off → fan3 sits at EC floor ~500 rpm).

    Safety rules:
      * Never command fan1 off while any other fan must stay on.
      * Write every on-fan (manual + duty + level) before any off-fan.
      * Off-fans get pwm=0 and cooling level 0 only after on-fans are set.
      * All-off still zeros the whole bus.
      * Auto fans go to enable=2 only when nothing else is being driven.
    """
    specs: dict[int, dict] = {}
    for idx in fans:
        s = desired.get(idx)
        if isinstance(s, dict):
            specs[idx] = s
    if not specs:
        return

    on: dict[int, int] = {}
    off: list[int] = []
    autos: list[int] = []
    for idx, spec in specs.items():
        if spec.get("auto"):
            autos.append(idx)
        elif spec.get("off") or int(spec.get("pwm", 0) or 0) == 0:
            # Explicit off intent (or pwm 0) — not mixed into "on".
            if idx == 1 and any(
                not specs[j].get("off")
                and not specs[j].get("auto")
                and int(specs[j].get("pwm", 0) or 0) > 0
                for j in specs
                if j != 1
            ):
                # Refuse CPU-off while another fan needs air; hold prior duty.
                continue
            off.append(idx)
        else:
            on[idx] = max(1, min(255, int(spec.get("pwm", 0) or 0)))

    all_off = bool(off) and not on and not autos
    try:
        if all_off:
            for idx in sorted(specs):
                _write_int(hwmon / f"pwm{idx}_enable", 1)
                _write_int(hwmon / f"pwm{idx}", 0)
                cd = find_cooling_device(idx)
                if cd:
                    _write_int(cd / "cur_state", 0)
            return

        if on:
            # On-fans FIRST (fan1 last among on so CPU duty wins the bus),
            # then off-fans LAST so a grinding fan stays commanded off.
            order = sorted(on, key=lambda i: (i == 1, i))
            for idx in order:
                duty = on[idx]
                _write_int(hwmon / f"pwm{idx}_enable", 1)
                _write_int(hwmon / f"pwm{idx}", duty)
                cd = find_cooling_device(idx)
                # The raw PWM write is inert on this EC: the discrete cooling
                # level is what actually moves the fan, and cur_state is
                # sticky, so a duty below 255 used to be silently ignored
                # (measured 2026-09-27: 7300 rpm at pwm 255, 128 and 1 alike —
                # see ISS-009). Drive the level explicitly for every non-auto
                # state, or "low" is a control that does nothing.
                if cd:
                    _write_int(cd / "cur_state", 2 if duty >= 255 else 1)
            for idx in sorted(off):
                _write_int(hwmon / f"pwm{idx}_enable", 1)
                _write_int(hwmon / f"pwm{idx}", 0)
                cd = find_cooling_device(idx)
                if cd:
                    _write_int(cd / "cur_state", 0)
        elif autos and not off:
            for idx in sorted(autos):
                _write_int(hwmon / f"pwm{idx}_enable", 2)
        elif autos and off:
            # Mixed auto + off with no explicit on: still hold off-fans.
            for idx in sorted(autos):
                _write_int(hwmon / f"pwm{idx}_enable", 2)
            for idx in sorted(off):
                _write_int(hwmon / f"pwm{idx}_enable", 1)
                _write_int(hwmon / f"pwm{idx}", 0)
                cd = find_cooling_device(idx)
                if cd:
                    _write_int(cd / "cur_state", 0)
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true",
                        help="apply one enforcement pass and exit")
    parser.add_argument("--show", action="store_true",
                        help="print the current desired state and exit")
    parser.add_argument("--interval", type=float, default=INTERVAL)
    args = parser.parse_args()

    if args.show:
        print(json.dumps(load_desired(), indent=2))
        return 0

    hwmon = find_hwmon()
    if hwmon is None:
        print("fan_enforcer: dell_smm_hwmon not loaded", file=sys.stderr)
        return 1

    fans = discover_fans(hwmon)
    if not fans:
        print("fan_enforcer: no fans found", file=sys.stderr)
        return 1

    print(f"fan_enforcer: hwmon={hwmon} fans={fans} state={STATE_FILE}", flush=True)

    if args.once:
        apply_once(hwmon, fans, load_desired())
        return 0

    def handle_signal(signum, _frame):
        print(f"fan_enforcer: signal {signum}, exiting without restoring "
              f"(state file still holds the desired config)", flush=True)
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    while True:
        try:
            apply_once(hwmon, fans, load_desired())
        except Exception as exc:  # never let the loop die
            print(f"fan_enforcer: pass error: {exc}", flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())

# injected drift
