"""Selection state + all 6 selection animation modes."""

from __future__ import annotations

from enum import Enum
from typing import Any

from fanviz.colors import ColorRGB, BRAND_B
from fanviz.cairo_utils import draw_marching_ants, draw_glow, draw_hazard_stripes, draw_border_shift
from fanviz.animations import oscillate, sawtooth


class SelectionMode(Enum):
    NONE = "none"
    BORDER_SHIFT = "border_shift"
    MARCHING_ANTS = "marching_ants"
    GLOW_PULSE = "glow_pulse"
    HAZARD_STATIC = "hazard_static"
    HAZARD_STREAMING = "hazard_streaming"


def render_selection(
    cr: Any,
    cx: float,
    cy: float,
    radius: float,
    mode: SelectionMode,
    frame: int,
    selected: bool = False,
    color: ColorRGB | None = None,
    line_width: float = 2.0,
) -> None:
    """Render the selection indicator for a fan widget.

    Called every frame. mode determines the visual effect.
    """
    if not selected or mode == SelectionMode.NONE:
        return

    if color is None:
        color = BRAND_B

    if mode == SelectionMode.BORDER_SHIFT:
        draw_border_shift(cr, cx, cy, radius + 4, color, line_width)

    elif mode == SelectionMode.MARCHING_ANTS:
        offset = sawtooth(frame, period=20.0) * 20.0
        draw_marching_ants(
            cr, cx, cy, radius + 4,
            dash_offset=offset,
            color=color,
            line_width=line_width,
        )

    elif mode == SelectionMode.GLOW_PULSE:
        intensity = oscillate(frame, period=30.0) * 0.6 + 0.2
        draw_glow(cr, cx, cy, radius, color, intensity=intensity)

    elif mode == SelectionMode.HAZARD_STATIC:
        draw_hazard_stripes(
            cr, cx, cy, radius + 6,
            stripe_width=3.0,
            offset=0.0,
            alpha=0.4,
        )

    elif mode == SelectionMode.HAZARD_STREAMING:
        offset = sawtooth(frame, period=24.0) * 24.0
        draw_hazard_stripes(
            cr, cx, cy, radius + 6,
            stripe_width=3.0,
            offset=offset,
            alpha=0.5,
        )
