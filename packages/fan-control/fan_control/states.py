"""states — the fan states this hardware actually has, measured not assumed.

Why this module exists
----------------------
A 0-255 PWM dial was going to be built, and it would have been a lie. On this
m15 R2 the raw PWM write is inert: the EC keeps driving whatever discrete
cooling level it was last given, and `cur_state` is sticky. Measured on
2026-09-27 with the enforcer stopped and the level written directly:

    level 1 (MEDIUM)  7000 -> 2700 rpm over ~9 s
    level 2 (FULL)    2400 -> 7100 rpm over ~7 s
    pwm 255 / 128 / 1 all read 7300 rpm   (ISS-009)

So the machine has four reachable states, not 256. This module is the single
source of truth for that set: the RPM each state was measured at, the
sysfs writes that produce it, and the compensation rule that keeps a held-off
GPU fan from taking the CPU with it.

Every UI in this project binds its controls from `ALL_STATES` and its labels
and meters from `describe()`. A control surface that invents its own states is
how a slider ended up on a panel that moved but changed nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from . import config


class FanState(Enum):
    """The four states the EC actually honours."""

    OFF = "off"
    LOW = "low"
    FULL = "full"
    AUTO = "auto"

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def duty(self) -> int:
        """Intent duty: 0 off, -1 auto, else the band value for this state."""
        return _DUTY[self]


#: Ordering for menus and meters: coolest first.
ALL_STATES: tuple[FanState, ...] = (
    FanState.OFF,
    FanState.LOW,
    FanState.FULL,
    FanState.AUTO,
)

_LABELS = {
    FanState.OFF: "Off",
    FanState.LOW: "Low",
    FanState.FULL: "Full",
    FanState.AUTO: "Auto",
}

#: Duty written to intent. LOW sits in the middle of the 1-254 band because
#: the band is what the enforcer maps to cooling level 1; the exact number is
#: not meaningful on the hardware and must not be presented as if it were.
_DUTY = {
    FanState.OFF: 0,
    FanState.LOW: 128,
    FanState.FULL: 255,
    FanState.AUTO: -1,
}

#: Duty band that means "drive cooling level 1". Anything at or above FULL_DUTY
#: is level 2. Kept here so the enforcer and the UI cannot disagree.
LOW_MAX_DUTY = 254
FULL_DUTY = 255

#: Discrete cooling level per state (0 off, 1 medium, 2 full).
#: AUTO has no level: it hands the bus to the EC via pwm*_enable=2.
_LEVEL = {
    FanState.OFF: 0,
    FanState.LOW: 1,
    FanState.FULL: 2,
    FanState.AUTO: None,
}


@dataclass(frozen=True)
class MeasuredState:
    """What a state was observed to do, so the UI can promise nothing more."""

    state: FanState
    rpm_low: Optional[int]
    rpm_high: Optional[int]
    settle_seconds: Optional[int]
    note: str


#: Measured on this machine, not taken from a datasheet. `rpm_low`/`rpm_high`
#: are the steady band seen in the probe; `settle_seconds` is how long the fan
#: took to get there, which is why the UI shows a settling state instead of
#: snapping to a number the fan has not reached yet.
MEASURED: dict[FanState, MeasuredState] = {
    FanState.OFF: MeasuredState(
        FanState.OFF, 500, 700, 6,
        "EC floor. Software zero is not achievable on this machine; the EC "
        "owns the final drive.",
    ),
    FanState.LOW: MeasuredState(
        FanState.LOW, 4200, 4400, 6,
        "Cooling level 1. Spins down over ~5 s rather than stepping. A probe "
        "with the enforcer stopped read 2700 rpm while still decelerating; "
        "4300 rpm is the value that holds once the daemon is driving it.",
    ),
    FanState.FULL: MeasuredState(
        FanState.FULL, 7100, 7400, 7,
        "Cooling level 2. What the CPU fan runs at under agent load.",
    ),
    FanState.AUTO: MeasuredState(
        FanState.AUTO, None, None, None,
        "Hands the bus to the EC. Actual speed is the EC's business, not ours.",
    ),
}

#: Seconds a UI should treat a change as still settling before trusting rpm.
SETTLE_SECONDS = 10


def cooling_level(state: FanState) -> Optional[int]:
    return _LEVEL[state]


def state_for_duty(duty: int) -> FanState:
    """Map an intent duty back to a state. Bands, not the literal number."""
    if duty < 0:
        return FanState.AUTO
    if duty == 0:
        return FanState.OFF
    if duty >= FULL_DUTY:
        return FanState.FULL
    return FanState.LOW


def resolve(fans: dict[int, int]) -> dict[int, FanState]:
    """Apply the compensation rule, then name the resulting state per fan.

    The rule matters here: asking for GPU-off forces CPU-full, so a UI that
    offered "GPU off" without saying so would leave the operator believing
    their CPU choice was honoured when it was overridden.
    """
    adjusted, notes, refusal = config.check_profile_safety(fans)
    if refusal is not None:
        raise ValueError(refusal)
    del notes
    return {idx: state_for_duty(duty) for idx, duty in adjusted.items()}


def describe(state: FanState) -> str:
    """One line for a tooltip or a log. Honest about what is not measured."""
    m = MEASURED[state]
    if m.rpm_low is None:
        return f"{state.label} - {m.note}"
    band = f"{m.rpm_low}" if m.rpm_low == m.rpm_high else f"{m.rpm_low}-{m.rpm_high}"
    return f"{state.label} - {band} rpm (measured, ~{m.settle_seconds}s to settle)"


def meter_bounds(state: FanState) -> tuple[int, int]:
    """Range for a gauge. AUTO is given the full observed span, labelled so."""
    m = MEASURED[state]
    low, high = m.rpm_low, m.rpm_high
    if low is None or high is None:
        return 0, 8000
    return max(0, low - 500), high + 500
