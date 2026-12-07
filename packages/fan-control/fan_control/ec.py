"""ec — the Dell EC cooling register: one model, one write path.

The EC on m15 R2 / Alienware exposes **one** cooling level register through two
per-fan views: ``cooling_device23`` (``dell-smm-fan1``) and ``cooling_device24``
(``dell-smm-fan3``). Verified by hand on 2026-09-30 with the daemon stopped:

    write cooling_device23 cur_state=2  ->  cd23=2 cd24=2
    write cooling_device24 cur_state=0  ->  cd23=0 cd24=0   # fan1 zeroed too

``cur_state`` is therefore **not per-fan**, and a mixed "CPU on + GPU off"
posture is not expressible: commanding the GPU fan off necessarily commands
the CPU fan off. That is ISS-010.

Why this module exists
----------------------
The EC write path had **two** implementations, and they disagreed:

* ``fan_control.hardware.apply_fans`` (the control surface) wrote the
  off-fan's ``cur_state=0`` *after* the on-fan's duty, so ``fanctl apply`` with
  the GPU-off profile zeroed the **CPU fan** on the shared register — the
  exact defect ISS-010 was opened for, reached through the other door.
* ``scripts/fan_enforcer.py`` (the daemon) refused the mixed posture and kept
  the CPU fan cooling.

Both were "correct" against their own tests, because each had its own. The
seam between them is the bug farm ISS-011 describes. This module is the one
implementation, and both the daemon and the control surfaces call it.

The rule, in one place
----------------------
A shared register can hold one level for the whole bus. So:

* **All off** — the operator's explicit call; the bus is zeroed.
* **Any fan wants duty** — the bus is driven to a cooling level and *no*
  off-fan may zero it afterwards. A mixed request is degraded to "everyone
  who wanted duty runs", loudly, because honouring it means stopping the CPU
  fan.
* **Only auto fans** — each is handed back to the BIOS.

The level is written **once**, after the duties, because the register is
shared: writing it per fan is what zeroed the CPU fan.
"""

from __future__ import annotations

import glob
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

COOLING_DEVICE_GLOB = "/sys/class/thermal/cooling_device*"

#: Discrete EC levels. The EC honours these, not intermediate duty.
LEVEL_OFF = 0
LEVEL_MEDIUM = 1
LEVEL_FULL = 2


def read_int(path: Path) -> Optional[int]:
    """Read an integer sysfs file, or None if it is unreadable."""
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def write_int(path: Path, value: int) -> bool:
    """Write an integer sysfs file. False when the write was refused."""
    try:
        path.write_text(str(value))
        return True
    except (OSError, PermissionError):
        return False


def read_str(path: Path) -> Optional[str]:
    try:
        return path.read_text().strip()
    except OSError:
        return None


_COOLING_DEVICE_CACHE: dict[int, Path | None] = {}


def find_cooling_device(fan_index: int) -> Path | None:
    """Find the cooling device backing fan <fan_index> (``dell-smm-fan<i>``)."""
    cached = _COOLING_DEVICE_CACHE.get(fan_index)
    if cached is not None:
        if cached.exists():
            return cached
        _COOLING_DEVICE_CACHE.pop(fan_index, None)
    for cd in sorted(glob.glob(COOLING_DEVICE_GLOB)):
        p = Path(cd)
        if read_str(p / "type") == f"dell-smm-fan{fan_index}":
            _COOLING_DEVICE_CACHE[fan_index] = p
            return p
    return None


def set_level(fan_index: int, level: int) -> bool:
    """Set the discrete EC level. The register is shared: this moves every fan."""
    level = max(LEVEL_OFF, min(LEVEL_FULL, level))
    cd = find_cooling_device(fan_index)
    if cd is None:
        return False
    return write_int(cd / "cur_state", level)


def get_level(fan_index: int) -> Optional[int]:
    """Read the discrete EC level, if exposed."""
    cd = find_cooling_device(fan_index)
    if cd is None:
        return None
    return read_int(cd / "cur_state")


@dataclass
class Plan:
    """The write plan for one posture.

    Off requests are never silently dropped: an explicit ``0`` is a manual
    override and is honoured by writing per-fan PWM 0 with manual enable. The
    shared cooling level is never driven to 0 while any fan wants duty, so a
    mixed posture (some on, some off) is flagged ``conflicted`` and the
    operator must decide whether to accept that the off fan stays off even if
    that means the on fan shares the bus.
    """

    on: dict[int, int] = field(default_factory=dict)
    off: list[int] = field(default_factory=list)
    autos: list[int] = field(default_factory=list)
    dropped: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    conflicted: bool = False

    @property
    def all_off(self) -> bool:
        return bool(self.off) and not self.on and not self.autos

    @property
    def level(self) -> int:
        """The shared level this plan drives the bus to.

        Full for any fan asking for 255, otherwise the medium level — which is
        the only way to ask for "quiet but cooling" on this hardware, because
        an intermediate raw duty is inert unless the level is driven too
        (ISS-009).
        """
        if not self.on:
            return LEVEL_OFF
        return LEVEL_FULL if max(self.on.values()) >= 255 else LEVEL_MEDIUM


def plan(fans: dict[int, int]) -> Plan:
    """Turn a duty map into a write plan, honouring the shared level.

    ``fans`` maps fan index to duty: ``-1`` auto, ``0`` off, ``1..255`` duty.
    Fan indices are normalised to ``int``: they arrive as strings from a JSON
    intent file at least as often as from code.
    """
    normalised: dict[int, int] = {}
    for key, value in fans.items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            continue
        normalised[idx] = int(value)

    autos = sorted(i for i, v in normalised.items() if v < 0)
    offs = sorted(i for i, v in normalised.items() if v == 0)
    on = {i: max(1, min(255, v)) for i, v in normalised.items() if v > 0}
    result = Plan(on=on, off=offs, autos=autos)
    if result.all_off or not offs:
        return result

    # Mixed: some fans want duty, some want off. Off is a manual override and
    # is honoured per-fan (PWM 0 + manual enable) while on-fans keep bus duty.
    #
    # Holding the GPU fan off on this shared EC register requires the CPU fan
    # to be actively driven (manual/full). If CPU is off/auto while GPU is
    # requested off, or driven below full, coerce CPU to max so the bus stays
    # driven and the GPU fan can be held at its EC floor.
    if 3 in offs and result.on.get(1, 0) < 255:
        if 1 in offs:
            result.dropped = [1]
        result.on[1] = 255
        result.off = [i for i in offs if i != 1]
        result.autos = [i for i in autos if i != 1]
        result.notes.append(
            "CPU fan forced to max to hold GPU fan off on the shared register"
        )
    elif 1 in offs and on:
        # CPU fan must never be zeroed while another fan needs cooling.
        result.on[1] = 255
        result.off = [i for i in offs if i != 1]
        result.dropped = [1]
        result.notes.append(
            "CPU fan off refused while another fan needs cooling; coerced to max"
        )

    # The shared register cannot hold one fan still while another turns, so a
    # mixed posture is always flagged conflicted: the operator asked for
    # something the bus cannot express exactly, and the off fans are held by
    # per-fan PWM rather than the shared level.
    result.conflicted = True
    return result


def apply_plan(hwmon_path: str, p: Plan) -> bool:
    """Write a plan to the hardware.

    The order is load-bearing and is the whole content of ISS-010:

    1. duties first, CPU fan last among them;
    2. the shared level **once**, after the duties;
    3. never a level write of 0 while any fan wants duty.
    """
    hw = Path(hwmon_path)
    ok = True

    if p.all_off:
        for idx in p.off:
            _manual(hw, idx, True)
            ok = _pwm(hw, idx, 0) and ok
        if p.off:
            # Write level=0 once (shared register) — every fan stops.
            ok = set_level(p.off[0], LEVEL_OFF) and ok
        return ok

    # Write on fans first: manual enable + per-fan PWM duty.
    if p.on:
        for idx in sorted(p.on, key=lambda i: (i == 1, i)):
            _manual(hw, idx, True)
            ok = _pwm(hw, idx, p.on[idx]) and ok
        # One level write for the whole bus. Writing it per fan is what
        # zeroed the CPU fan.
        strongest = max(p.on, key=lambda i: (p.on[i], i == 1))
        ok = set_level(strongest, p.level) and ok

    # Write off fans last so the off state persists. Per-fan PWM 0 with
    # manual enable keeps the fan off even though the bus level may be full
    # for the on fans. Never write shared level=0 here — that would stop the
    # on fans too (ISS-010, and the GPU-off override the operator asked for).
    if p.off:
        for idx in p.off:
            _manual(hw, idx, True)
            ok = _pwm(hw, idx, 0) and ok

    # Return autos to BIOS control
    for idx in p.autos:
        _manual(hw, idx, None)

    return ok


def _manual(hw: Path, fan_index: int, enabled: Optional[bool]) -> bool:
    """Set pwmN_enable. ``None`` means automatic (BIOS)."""
    value = 2 if enabled is None else (1 if enabled else 2)
    return write_int(hw / f"pwm{fan_index}_enable", value)


def _pwm(hw: Path, fan_index: int, value: int) -> bool:
    return write_int(hw / f"pwm{fan_index}", value)
