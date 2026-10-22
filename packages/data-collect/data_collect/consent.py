"""Consent gate for the collection tiers.

Deliberately awkward to satisfy by accident. There is no ``--yes``, no
``--force``, and no environment variable that unlocks the ``full`` tier. The
point is that a forgotten flag or a careless script cannot start camera
capture on someone's machine.

See ``CONSENT.md`` for the disclosure this enforces.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum

CONSENT_ENV = "DATA_COLLECT_CONSENT"
#: Must be set explicitly for ANY collection. There is no default.
CONSENT_VALUE = "1"


class Tier(str, Enum):
    """Collection depth. Cumulative: higher tiers include lower ones."""

    LIGHT = "light"
    MEDIUM = "medium"
    FULL = "full"

    @property
    def rank(self) -> int:
        return {"light": 0, "medium": 1, "full": 2}[self.value]

    @property
    def needs_camera_flag(self) -> bool:
        return self is Tier.FULL


@dataclass(frozen=True)
class Consent:
    """What the operator has actually asserted, resolved from all inputs."""

    tier: Tier
    permission_flag: bool
    consent_env: str | None
    camera_flag: bool

    @property
    def permission_ok(self) -> bool:
        return self.permission_flag and self.consent_env == CONSENT_VALUE

    @property
    def camera_ok(self) -> bool:
        return self.tier is not Tier.FULL or self.camera_flag

    @property
    def granted(self) -> bool:
        return self.permission_ok and self.camera_ok

    def missing(self) -> list[str]:
        """Human-readable list of what is still required."""
        need: list[str] = []
        if not self.permission_flag:
            need.append("--i-have-permission")
        if self.consent_env != CONSENT_VALUE:
            need.append(f"{CONSENT_ENV}={CONSENT_VALUE} in the environment")
        if not self.camera_flag and self.tier.needs_camera_flag:
            need.append("--camera-ok (tier 'full' activates /dev/video0)")
        return need

    def refusal(self) -> str:
        if self.granted:
            return ""
        return (
            f"refusing to collect at tier '{self.tier.value}'. Missing: "
            + ", ".join(self.missing())
            + "\nRead packages/data-collect/CONSENT.md before instrumenting a machine you"
            " do not own."
        )


def resolve(tier: str, *, permission: bool, camera_ok: bool) -> Consent:
    return Consent(
        tier=Tier(tier),
        permission_flag=permission,
        consent_env=os.environ.get(CONSENT_ENV),
        camera_flag=camera_ok,
    )


def describe_plan(tier: Tier) -> str:
    """What a given tier would touch. Printed on refusal so the refusal is
    informative rather than just a 'no'."""
    base = [
        "temperatures (CPU/GPU/NVMe), fan RPM + EC cooling level,",
        "throttle counters, load average, acoustic features (0.5 s, no PCM saved)",
    ]
    medium = [
        "nvidia-smi utilisation/power/clocks, per-core temps,",
        "process CPU/memory, disk I/O counters, uptime",
    ]
    full = [
        "CAMERA FRAME CAPTURE (/dev/video0), wifi/BT link state, ambient light",
    ]
    lines = [f"tier '{tier.value}' would collect:"]
    lines += [f"  - {b}" for b in base]
    if tier.rank >= Tier.MEDIUM.rank:
        lines += [f"  - {m}" for m in medium]
    if tier.rank >= Tier.FULL.rank:
        lines += [f"  - {f}" for f in full]
    lines.append("  (nothing is transmitted off the machine; no audio is saved)")
    return "\n".join(lines)
