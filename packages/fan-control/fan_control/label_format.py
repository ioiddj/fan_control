"""Panel label formatting: units, whitelist tokens, trend, health, speed meters.

SSOT for what the Cinnamon applet displays. The applet must not reimplement
these rules — it receives a pre-rendered ``label`` from ``panel_state``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Final

DEFAULT_LABEL_TEMPLATE: Final = "{cpu}°{unit} {rpm1}"

LABEL_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "cpu",
        "gpu",
        "unit",
        "rpm1",
        "rpm3",
        "pct1",
        "pct3",
        "level",
        "trend",
        "health",
        "grind",
        "guard",
    }
)

_TOKEN_RE: Final = re.compile(r"\{([a-z0-9_]+)\}")
_BAD_SPEC_RE: Final = re.compile(r"\{[a-z0-9_]+\.[^}]*\}")
_LABEL_MAX: Final = 48

_UNIT_SYMBOLS: Final = {"c": "C", "f": "F"}


def unit_label(unit: str) -> str:
    """Display symbol for temperature unit (C/F)."""
    key = unit.strip().lower()
    if key not in _UNIT_SYMBOLS:
        raise ValueError(f"unknown unit: {unit!r}")
    return _UNIT_SYMBOLS[key]


def c_to_display(celsius: float | None, unit: str) -> int | None:
    """Convert °C to rounded display value for unit."""
    unit_label(unit)  # validate
    if celsius is None:
        return None
    if unit.strip().lower() == "f":
        return round(celsius * 9.0 / 5.0 + 32.0)
    return round(celsius)


def render_label(template: str, data: Mapping[str, object], *, unit: str) -> str:
    """Substitute whitelist tokens from data into panel template."""
    sym = unit_label(unit)
    values: dict[str, str] = {"unit": sym}
    for key in LABEL_TOKENS:
        if key == "unit" or key not in data:
            continue
        raw = data[key]
        if raw is None:
            values[key] = ""
        elif isinstance(raw, float):
            if key == "grind":
                text = f"{raw:.2f}".rstrip("0").rstrip(".")
                values[key] = text or "0"
            else:
                values[key] = str(int(round(raw)))
        else:
            values[key] = str(raw)

    # Drop format-specs ({cpu:.2f}) before whitelist substitution.
    scrubbed = _BAD_SPEC_RE.sub("", template)

    def _sub(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in LABEL_TOKENS:
            return ""
        return values.get(name, "")

    out = _TOKEN_RE.sub(_sub, scrubbed)
    # Strip leftover brace artifacts from user typos.
    out = out.replace("{", "").replace("}", "")
    return out[:_LABEL_MAX]


def trend_of(samples: Sequence[float], *, deadband: float = 1.0) -> str:
    """Temperature direction from recent °C samples with deadband."""
    if len(samples) < 2:
        return "unknown"
    window = list(samples[-5:])
    delta = window[-1] - window[0]
    if delta >= deadband:
        return "rising"
    if delta <= -deadband:
        return "falling"
    return "stable"


def health_light(
    pkg_c: float | None, *, level: int, apply_ok: bool | None
) -> str:
    """R/Y/G health light for panel and popover badges."""
    if pkg_c is None:
        return "gray"
    if level >= 3 or pkg_c >= 97 or apply_ok is False:
        return "red"
    if level >= 1 or pkg_c >= 90:
        return "yellow"
    return "green"


def meter_fill(
    rpm: int | None, *, max_rpm: int = 8000, segments: int = 5
) -> int:
    """Segments to light for inline speed meter (volume-style)."""
    if segments < 1 or segments > 16:
        raise ValueError(f"segments must be 1..16, got {segments}")
    if rpm is None or rpm <= 0 or max_rpm <= 0:
        return 0
    filled = int(round((rpm / max_rpm) * segments))
    if rpm > 0 and filled == 0:
        return 1
    return max(0, min(segments, filled))


def format_tray_temperature(
    temp_c: float | None,
    *,
    show: bool = True,
    unit: str = "c",
) -> str:
    """Format temperature for tray/panel icon label.

    Returns "" when hidden, "--°C/--°F" when unavailable, otherwise a rounded
    value with unit suffix. Used by GTK tray surfaces; keep this as the SSOT.
    """
    if not show:
        return ""
    unit_key = unit.strip().lower()
    suffix = "°F" if unit_key == "f" else "°C"
    if temp_c is None:
        return f"--{suffix}"
    value = (temp_c * 9.0 / 5.0 + 32.0) if unit_key == "f" else temp_c
    return f"{value:.0f}{suffix}"
