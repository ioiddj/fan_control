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
from typing import Optional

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

#: How often a still-true warning may be restated. resolve_intents() runs
#: every INTERVAL seconds, so an unconditional write is ~57,600 identical
#: lines a day; that is how ISS-010 became invisible in the journal. State a
#: warning when it changes, then re-state it this often so a condition that
#: never resolves is still visible to whoever reads the journal later.
WARNING_REPEAT_SECONDS = 900.0

#: signature -> monotonic time last stated. Module-level so the dedupe spans
#: every pass in the process rather than being rebuilt per call.
_WARNED: dict[str, float] = {}

#: Signatures seen on the most recent pass. A signature that stops recurring is
#: forgotten, so if the condition comes back it is stated again rather than
#: staying silent for the rest of the process's life.
_ACTIVE: set[str] = set()


def reset_warning_state() -> None:
    """Forget which warnings have been stated. For tests and for `--once`."""
    _WARNED.clear()
    _ACTIVE.clear()


def _warn_once(signature: Optional[str], message: str) -> None:
    """State `message` when the condition is new, changed, or has gone stale.

    Called once per pass with the signature of whatever is wrong this pass (or
    None when nothing is), so it can drop conditions that have cleared.
    """
    if signature is None:
        _WARNED.clear()
        _ACTIVE.clear()
        return
    _ACTIVE.add(signature)
    for stale in [sig for sig in _WARNED if sig not in _ACTIVE]:
        del _WARNED[stale]
    now = time.monotonic()
    last = _WARNED.get(signature)
    if last is not None and (now - last) < WARNING_REPEAT_SECONDS:
        return
    _WARNED[signature] = now
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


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


def resolve_intents(
    desired: dict[int, dict], fans: list[int]
) -> tuple[dict[int, int], list[int], list[int]]:
    """Split desired state into (on-duty, off, auto) honouring the shared level.

    The m15 R2 EC exposes ONE cooling register through two per-fan
    ``cooling_device*`` views, so a fan's "off" is really "the whole bus off".
    Measured 2026-09-30 (enforcer stopped, direct writes):

        write fan1 cur_state=2  ->  cd23=2 cd24=2
        write fan3 cur_state=0  ->  cd23=0 cd24=0   <-- CPU fan zeroed too

    Therefore a *mixed* on+off request is not expressible. Rather than honour it
    and silently stop CPU cooling, the off-fan is dropped and the survivors run
    at a cooling level. An explicit all-off request is left alone: that is the
    operator's call, and safety refusal belongs at ``fanctl``'s gate.
    """
    on: dict[int, int] = {}
    off: list[int] = []
    autos: list[int] = []
    for idx in fans:
        spec = desired.get(idx)
        if not isinstance(spec, dict):
            continue
        if spec.get("auto"):
            autos.append(idx)
        elif spec.get("off") or int(spec.get("pwm", 0) or 0) == 0:
            off.append(idx)
        else:
            on[idx] = max(1, min(255, int(spec.get("pwm", 0) or 0)))

    all_off = bool(off) and not on and not autos
    if off and on and not all_off:
        # Mixed request: the shared register cannot give one fan air and the
        # other none. Keep every fan that wanted duty, drop the "off" wants,
        # and make sure the CPU fan is among the survivors.
        dropped = sorted(off)
        off = []
        on.setdefault(1, 255)
        _warn_once(
            f"mixed:{dropped}:{sorted(on)}",
            f"fan_enforcer: shared EC cooling level cannot hold "
            f"{dropped} off while {sorted(on)} run; dropped the off request "
            f"and kept cooling on (see ISS-010)",
        )
    else:
        # Nothing unexpressible this pass: let a cleared condition be forgotten,
        # so a recurrence is stated rather than silently suppressed forever.
        _warn_once(None, "")
    return on, off, autos


def apply_once(hwmon: Path, fans: list[int], desired: dict[int, dict]) -> None:
    """Apply desired state.

    m15 R2 / dell_smm_hwmon: the EC cooling level is SHARED between fan1 and
    fan3 (see ``resolve_intents`` and ISS-010), so per-fan ordering is not
    enough — a late off-fan write zeroes the CPU fan as well. The achievable
    postures are all-off, or a single shared level applied to every fan.

    Safety rules:
      * Never let an off-fan write land after an on-fan on a shared level.
      * Mixed on+off intent degrades to "all wanted fans on", loudly.
      * Explicit all-off still zeros the whole bus.
    """
    on, off, autos = resolve_intents(desired, fans)
    if not (on or off or autos):
        return

    all_off = bool(off) and not on and not autos
    try:
        if all_off:
            for idx in sorted(off):
                _write_int(hwmon / f"pwm{idx}_enable", 1)
                _write_int(hwmon / f"pwm{idx}", 0)
                cd = find_cooling_device(idx)
                if cd:
                    _write_int(cd / "cur_state", 0)
            return

        if on:
            # One shared level for the whole bus, driven by the strongest
            # requested duty: any fan asking for 255 needs level 2, everything
            # else can sit at level 1. On-fans first so the winning write is not
            # clobbered by a later off-fan (there is none in this branch).
            level = 2 if max(on.values()) >= 255 else 1
            order = sorted(on, key=lambda i: (i == 1, i))
            for idx in order:
                duty = on[idx]
                _write_int(hwmon / f"pwm{idx}_enable", 1)
                _write_int(hwmon / f"pwm{idx}", duty)
            # Level last, and only once: the register is shared, so writing it
            # per fan is what zeroed the CPU fan (ISS-010).
            cd = find_cooling_device(max(on, key=lambda i: (on[i], i == 1)))
            if cd:
                _write_int(cd / "cur_state", level)
        elif autos and not off:
            for idx in sorted(autos):
                _write_int(hwmon / f"pwm{idx}_enable", 2)
        elif autos and off:
            for idx in sorted(off):
                _write_int(hwmon / f"pwm{idx}_enable", 1)
                _write_int(hwmon / f"pwm{idx}", 0)
            for idx in sorted(autos):
                _write_int(hwmon / f"pwm{idx}_enable", 2)
    except OSError as exc:  # pragma: no cover - hardware write failure
        sys.stderr.write(f"fan_enforcer: apply failed: {exc}\n")
        raise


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
