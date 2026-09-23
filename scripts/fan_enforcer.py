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

``off`` is intent only on shared-PWM ECs (m15 R2): apply_once holds a
single shared duty = max(pwm) among fans that must stay on, and never
writes duty/level 0 unless every fan is off. Independent GPU-fan stop
is not available without killing CPU cooling.

Defaults when the file is missing or unreadable: fan1 = max, fan3 = off
intent (holds shared duty 255 for a grinding GPU fan).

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
INTERVAL = 1.5
LOG_PATH = Path("/tmp/fan_enforcer.log")

HWMON_GLOB = "/sys/class/hwmon/hwmon*"
COOLING_DEVICE_GLOB = "/sys/class/thermal/cooling_device*"

# Known-good fallback: CPU fan max, GPU "off" intent.
# On shared-PWM hardware the enforcer holds duty 255 (see apply_once) so
# the GPU-off flag never zeros the CPU fan.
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


def load_desired() -> dict[int, dict]:
    """Load desired state, falling back to defaults on any error."""
    try:
        data = json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        data = DEFAULT_STATE
    if not isinstance(data, dict) or not isinstance(data.get("fans"), dict):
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

    m15 R2 / dell_smm_hwmon exposes a *shared* PWM duty: writing pwm3=0
    also zeros pwm1 (and cooling level 0 on one fan zeros the others).
    A profile that turns the GPU fan off while leaving the CPU fan on
    therefore kills CPU cooling if we write per-fan values naively.

    Safety rules:
      * Compute one shared duty = max(pwm) among fans that must stay on.
      * Never write duty 0 (or cooling level 0) unless *every* fan is off.
      * Fans marked off while shared duty > 0 are left to the shared bus
        (cannot be independently stopped on this EC without stopping all).
    """
    specs: dict[int, dict] = {}
    for idx in fans:
        s = desired.get(idx)
        if isinstance(s, dict):
            specs[idx] = s
    if not specs:
        return

    all_off = all(bool(s.get("off")) for s in specs.values())
    on_pwms = [
        int(s.get("pwm", 0) or 0)
        for s in specs.values()
        if not s.get("off") and not s.get("auto")
    ]
    any_auto = any(bool(s.get("auto")) for s in specs.values())

    try:
        if all_off:
            shared = 0
        elif on_pwms:
            shared = max(0, min(255, max(on_pwms)))
        elif any_auto:
            for idx in sorted(specs):
                _write_int(hwmon / f"pwm{idx}_enable", 2)
            return
        else:
            return

        # Shared duty: every fan gets the same safe value; fan1 written last.
        order = sorted(specs, key=lambda i: (i == 1, i))
        for idx in order:
            spec = specs[idx]
            if spec.get("auto") and not on_pwms and not all_off:
                _write_int(hwmon / f"pwm{idx}_enable", 2)
                continue
            _write_int(hwmon / f"pwm{idx}_enable", 1)
            _write_int(hwmon / f"pwm{idx}", shared)

        # Cooling levels: shared EC — when duty is on, every fan gets
        # level 2 (independent 0 is unavailable and may stick a fan off).
        # Only drive 0 when the shared duty is 0 (all-off).
        for idx in sorted(specs):
            cd = find_cooling_device(idx)
            if not cd:
                continue
            if shared == 0:
                _write_int(cd / "cur_state", 0)
            elif shared >= 255:
                _write_int(cd / "cur_state", 2)
            # mid duty: leave discrete level alone (PWM holds the bus)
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
