"""Cairo drawing helpers — hazard patterns, glow effects, dash utilities."""

from __future__ import annotations

import math
from typing import Any

from fanviz.colors import ColorRGB


def draw_hazard_stripes(
    cr: Any,
    cx: float,
    cy: float,
    radius: float,
    stripe_width: float = 4.0,
    color_a: ColorRGB | None = None,
    color_b: ColorRGB | None = None,
    offset: float = 0.0,
    alpha: float = 0.6,
) -> None:
    """Draw diagonal hazard stripes (yellow/black) in a circular region."""
    if color_a is None:
        color_a = ColorRGB(1.0, 0.937, 0.204)  # warn yellow
    if color_b is None:
        color_b = ColorRGB(0.13, 0.13, 0.13)   # near-black

    cr.save()
    # Clip to circle
    cr.new_sub_path()
    cr.arc(cx, cy, radius, 0, 2 * math.pi)
    cr.clip()

    # Draw diagonal stripes via repeated lines
    step = stripe_width * 2
    diag = radius * 2
    cr.set_line_width(stripe_width)

    n_stripes = int(diag / step) + 2
    for i in range(-n_stripes, n_stripes + 1):
        x_off = i * step + (offset % step)
        if i % 2 == 0:
            cr.set_source_rgba(color_a.r, color_a.g, color_a.b, alpha)
        else:
            cr.set_source_rgba(color_b.r, color_b.g, color_b.b, alpha)
        cr.move_to(cx + x_off - diag, cy - diag)
        cr.line_to(cx + x_off + diag, cy + diag)
        cr.stroke()

    cr.restore()


def draw_glow(
    cr: Any,
    cx: float,
    cy: float,
    radius: float,
    color: ColorRGB,
    intensity: float = 0.5,
    layers: int = 4,
) -> None:
    """Draw concentric glow rings around a circle (for selection pulse)."""
    cr.save()
    for i in range(layers):
        r = radius + (i + 1) * 3
        a = intensity * (1.0 - i / layers)
        cr.set_source_rgba(color.r, color.g, color.b, a)
        cr.set_line_width(2.0 - i * 0.4)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
    cr.restore()


def draw_marching_ants(
    cr: Any,
    cx: float,
    cy: float,
    radius: float,
    dash_offset: float = 0.0,
    color: ColorRGB | None = None,
    line_width: float = 2.0,
    dash_len: float = 6.0,
    gap_len: float = 4.0,
) -> None:
    """Draw animated dashed circle (marching ants selection indicator)."""
    if color is None:
        color = ColorRGB(0.420, 0.314, 1.0)  # brand_b

    cr.save()
    cr.set_dash([dash_len, gap_len], dash_offset)
    cr.set_source_rgba(color.r, color.g, color.b, 0.9)
    cr.set_line_width(line_width)
    cr.arc(cx, cy, radius, 0, 2 * math.pi)
    cr.stroke()
    cr.set_dash([])  # reset
    cr.restore()


def draw_border_shift(
    cr: Any,
    cx: float,
    cy: float,
    radius: float,
    color: ColorRGB,
    line_width: float = 2.0,
) -> None:
    """Draw a solid color border (selection via color change)."""
    cr.save()
    cr.set_source_rgba(color.r, color.g, color.b, 0.9)
    cr.set_line_width(line_width)
    cr.arc(cx, cy, radius, 0, 2 * math.pi)
    cr.stroke()
    cr.restore()


def draw_blade_bezier(
    cr: Any,
    hub_r: float,
    blade_r: float,
    half_arc: float,
    detail: str = "full",
) -> None:
    """Draw a single blade shape using Bézier curves.

    Assumes cr is already translated/rotated to blade origin.
    detail: 'full' = Bézier curves, 'simple' = straight lines, 'minimal' = triangles.
    """
    if detail == "minimal":
        cr.move_to(hub_r * 0.7, -half_arc * hub_r * 0.3)
        cr.line_to(blade_r, 0.0)
        cr.line_to(hub_r * 0.7, half_arc * hub_r * 0.3)
        cr.close_path()
        return

    if detail == "simple":
        cr.move_to(hub_r, -half_arc * 0.5)
        cr.line_to(blade_r, -half_arc * 0.2)
        cr.line_to(blade_r, half_arc * 0.2)
        cr.line_to(hub_r, half_arc * 0.5)
        cr.close_path()
        return

    # Full Bézier curves (original fan_viz approach)
    mid_r = blade_r * 0.55
    cr.move_to(hub_r * math.cos(-half_arc * 0.6), hub_r * math.sin(-half_arc * 0.6))
    cr.curve_to(
        mid_r * math.cos(-half_arc * 0.9), mid_r * math.sin(-half_arc * 0.9),
        blade_r * 0.8 * math.cos(-half_arc * 0.7), blade_r * 0.8 * math.sin(-half_arc * 0.7),
        blade_r * math.cos(-half_arc * 0.3), blade_r * math.sin(-half_arc * 0.3),
    )
    cr.line_to(blade_r, 0.0)
    cr.curve_to(
        blade_r * 0.8 * math.cos(half_arc * 0.7), blade_r * 0.8 * math.sin(half_arc * 0.7),
        mid_r * math.cos(half_arc * 0.9), mid_r * math.sin(half_arc * 0.9),
        hub_r * math.cos(half_arc * 0.6), hub_r * math.sin(half_arc * 0.6),
    )
    cr.close_path()
