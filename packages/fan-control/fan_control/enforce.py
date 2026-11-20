"""enforce — the fan daemon: one implementation, inside the package.

This is the code that was ``scripts/fan_enforcer.py``: a standalone script,
vendored by hand to ``/usr/local/lib/fan-control/`` and run by
``fan-enforcer.service`` as root. It had its own copies of the hwmon
discovery, the cooling-device discovery and the level/duty write path, while
the control surface had a second copy in ``fan_control.hardware``. Two copies
of the EC write path is how "the CPU fan was silently switched off" happened
(ISS-010), and how the control surface and the daemon came to disagree about
what posture they were enforcing (ISS-011).

So the implementation lives here now, next to the code that has to agree with
it, and the sysfs writes go through :mod:`fan_control.ec` — the one write
path.

What it does
------------
Reads the desired fan state from the intent file and re-applies it every
``INTERVAL`` seconds. The repetition is the point: the Dell EC periodically
reverts fans to automatic mode, so a fan that is meant to be held off must be
actively held off, not just written once.

Which file it reads
-------------------
The intent module owns that, and it is the only reader: ``$FAN_DESIRED_STATE``
or ``/etc/fan-control/desired.json``, with the legacy
``~/.config/fan_control/desired.json`` as a read-only fallback.

The old script had its own precedence — *user file first* — which meant the
legacy copy silently won whenever ``FAN_DESIRED_STATE`` was not set, and
every write to the system file was ignored. The unit pins the environment
variable, so the bug was masked; the code underneath still had it. Reading
through :mod:`fan_control.intent` removes the second precedence entirely
rather than relying on the unit to paper over it.
"""

from __future__ import annotations

import argparse
import contextvars
import glob
import json
import signal
import sys
import time
from pathlib import Path
from typing import Optional

from . import ec, intent

HWMON_GLOB = "/sys/class/hwmon/hwmon*"

#: How often the loop re-applies the intent.
INTERVAL = 1.5

#: How often a still-true warning may be restated. The planner runs every
#: INTERVAL seconds, so an unconditional write is ~57,600 identical lines a
#: day; that is how ISS-010 became invisible in the journal. State a warning
#: when it changes, then re-state it this often so a condition that never
#: resolves is still visible to whoever reads the journal later.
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


def find_hwmon() -> Optional[Path]:
    """Find the dell_smm/i8k hwmon directory."""
    for d in sorted(glob.glob(HWMON_GLOB)):
        name = ec.read_str(Path(d) / "name")
        if name and ("dell_smm" in name or "i8k" in name):
            return Path(d)
    return None


_FAN_CACHE: dict[str, tuple[tuple[int, ...], float]] = {}


def discover_fans(hwmon: Path) -> list[int]:
    """The fan indices this hwmon exposes."""
    key = str(hwmon)
    cached = _FAN_CACHE.get(key)
    if cached is not None:
        return list(cached[0])
    fans = tuple(i for i in range(1, 9) if (hwmon / f"fan{i}_input").exists())
    _FAN_CACHE[key] = (fans, 0.0)
    return list(fans)


def load_desired(path: Optional[Path] = None) -> dict[int, int]:
    """Load the desired state as a duty map: -1 auto, 0 off, 1..255 duty.

    The intent module owns the file and its precedence; this only converts.
    An unreadable or malformed file yields an empty map, which the caller
    treats as "nothing to enforce" — never as "enforce the default", because
    a default written at 1.5-second intervals is a fan command the operator
    never gave.
    """
    intents = intent.load(path)
    return {idx: item.duty for idx, item in intents.items()}


def resolve_intents(
    desired: dict[int, int], fans: list[int]
) -> tuple[dict[int, int], list[int], list[int]]:
    """Split desired state into (on-duty, off, auto), honouring the shared level.

    Thin wrapper over :func:`fan_control.ec.plan`, kept because the daemon's
    callers and tests speak in terms of "resolve". The rules — and why they
    exist — are documented in :mod:`fan_control.ec`.
    """
    scoped = {idx: desired[idx] for idx in fans if idx in desired}
    p = ec.plan(scoped)
    if p.conflicted:
        _warn_once(
            f"mixed:{sorted(p.off)}:{sorted(p.on)}",
            f"fan_enforcer: honoured off override for fan(s) {sorted(p.off)} "
            f"while {sorted(p.on)} run; shared bus holds duty, off held by per-fan PWM "
            f"(see ISS-010)",
        )
    else:
        # Nothing unexpressible this pass: let a cleared condition be
        # forgotten, so a recurrence is stated rather than silently suppressed
        # forever.
        _warn_once(None, "")
    return p.on, p.off, p.autos


#: Last scoped intent signature written to hardware, per execution context.
#: This is recorded, not used to skip writes: the Dell EC periodically reverts
#: fans to automatic mode, so the daemon must re-apply every INTERVAL seconds
#: even when the intent is unchanged (see the module docstring and
#: HARDWARE_NOTES.md). Skipping identical passes silently loses the hold — a
#: fanctl hold only observes, it does not reapply. ContextVar (not a plain
#: global) keeps this per thread/context so the daemon loop and GTK GUI
#: callbacks never share state.
_LAST_APPLIED: contextvars.ContextVar[tuple[tuple[int, int], ...] | None] = (
    contextvars.ContextVar("fan_control_enforcer_last_applied", default=None)
)


def apply_once(hwmon: Path, fans: list[int], desired: dict[int, int]) -> bool:
    """Re-apply the desired state once, every pass.

    The write sequence lives in :func:`fan_control.ec.apply_plan`; this only
    scopes the intent to the fans this machine actually has and applies it.
    There is deliberately no "unchanged intent" short-circuit: the repetition
    is what defeats the EC's periodic revert to auto. Returns True when a
    hardware write happened.
    """
    scoped = {idx: desired[idx] for idx in fans if idx in desired}
    if not scoped:
        return False
    signature = tuple(sorted(scoped.items()))
    ec.apply_plan(str(hwmon), ec.plan(scoped))
    _LAST_APPLIED.set(signature)
    return True


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="fan enforcement daemon")
    parser.add_argument("--once", action="store_true",
                        help="apply one enforcement pass and exit")
    parser.add_argument("--show", action="store_true",
                        help="print the current desired state and exit")
    parser.add_argument("--interval", type=float, default=INTERVAL)
    args = parser.parse_args(argv)

    if args.show:
        print(json.dumps(load_desired(), indent=2, sort_keys=True))
        return 0

    hwmon = find_hwmon()
    if hwmon is None:
        print("fan_enforcer: dell_smm_hwmon not loaded", file=sys.stderr)
        return 1

    fans = discover_fans(hwmon)
    if not fans:
        print("fan_enforcer: no fans found", file=sys.stderr)
        return 1

    print(
        f"fan_enforcer: hwmon={hwmon} fans={fans} "
        f"state={intent.INTENT_PATH}",
        flush=True,
    )

    if args.once:
        apply_once(hwmon, fans, load_desired())
        return 0

    def handle_signal(signum, _frame):
        print(
            f"fan_enforcer: signal {signum}, exiting without restoring "
            f"(state file still holds the desired config)",
            flush=True,
        )
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    while True:
        try:
            apply_once(hwmon, fans, load_desired())
        except Exception as exc:  # never let the loop die
            print(f"fan_enforcer: pass error: {exc}", flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
