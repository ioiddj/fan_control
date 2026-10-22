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


def find_cooling_device(fan_index: int) -> Optional[Path]:
    """Find the cooling device backing fan <fan_index> (``dell-smm-fan<i>``)."""
    for cd in sorted(glob.glob(COOLING_DEVICE_GLOB)):
        if read_str(Path(cd) / "type") == f"dell-smm-fan{fan_index}":
            return Path(cd)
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
    """The write plan for one posture, after the shared-level rules are applied.

    ``dropped`` lists the off requests that could not be honoured. They are
    not an error: the shared register cannot hold one fan still while another
    turns. They are reported, because silently dropping a request is how the
    operator ends up with a posture they did not ask for.
    """

    on: dict[int, int] = field(default_factory=dict)
    off: list[int] = field(default_factory=list)
    autos: list[int] = field(default_factory=list)
    dropped: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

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

    # Mixed: something wants duty and something wants off. The shared register
    # cannot give one fan air and the other none, so the off requests are
    # dropped rather than the CPU fan being stopped. The CPU fan is forced to
    # max if it was not already in the plan, because it is the one that must
    # keep cooling.
    result.dropped = list(offs)
    result.off = []
    result.on.setdefault(1, 255)
    result.notes.append(
        f"shared EC cooling level cannot hold {result.dropped} off while "
        f"{sorted(result.on)} run; dropped the off request and kept cooling"
    )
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
            ok = set_level(idx, LEVEL_OFF) and ok
        return ok

    if p.on:
        for idx in sorted(p.on, key=lambda i: (i == 1, i)):
            _manual(hw, idx, True)
            ok = _pwm(hw, idx, p.on[idx]) and ok
        # One level write for the whole bus. Writing it per fan is what
        # zeroed the CPU fan.
        strongest = max(p.on, key=lambda i: (p.on[i], i == 1))
        ok = set_level(strongest, p.level) and ok
    elif p.autos and p.off:
        for idx in p.off:
            _manual(hw, idx, True)
            ok = _pwm(hw, idx, 0) and ok
            ok = set_level(idx, LEVEL_OFF) and ok
        for idx in p.autos:
            _manual(hw, idx, None)  # back to the BIOS
    elif p.autos:
        for idx in p.autos:
            _manual(hw, idx, None)
    return ok


def _manual(hw: Path, fan_index: int, enabled: Optional[bool]) -> bool:
    """Set pwmN_enable. ``None`` means automatic (BIOS)."""
    value = 2 if enabled is None else (1 if enabled else 2)
    return write_int(hw / f"pwm{fan_index}_enable", value)


def _pwm(hw: Path, fan_index: int, value: int) -> bool:
    return write_int(hw / f"pwm{fan_index}", value)
