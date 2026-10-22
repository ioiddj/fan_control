"""Anchored metric badges — display values at 8 positions around the fan."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from fanviz.sizes import FanSize, get_font_size, get_metric_offset
from fanviz.colors import ColorRGB
from fanviz.theme import get_theme


class MetricPosition(Enum):
    TOP = "top"
    RIGHT = "right"
    BOTTOM = "bottom"
    LEFT = "left"
    TOP_LEFT = "top_left"
    TOP_RIGHT = "top_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_RIGHT = "bottom_right"


class MetricFormat(Enum):
    RPM = "rpm"
    PERCENT = "percent"
    WATTS = "watts"
    HERTZ = "hertz"
    RAW = "raw"


def _format_value(value: float, fmt: MetricFormat) -> str:
    if fmt == MetricFormat.RPM:
        return f"{int(value)}"
    elif fmt == MetricFormat.PERCENT:
        return f"{int(value)}%"
    elif fmt == MetricFormat.WATTS:
        return f"{value:.0f}W"
    elif fmt == MetricFormat.HERTZ:
        if value >= 1_000_000:
            return f"{value/1_000_000:.1f}GHz"
        if value >= 1_000:
            return f"{value/1_000:.0f}MHz"
        return f"{int(value)}Hz"
    return str(int(value))


@dataclass
class MetricBadge:
    """A metric value displayed at a fixed position around the fan."""
    value: float = 0.0
    label: str = ""
    position: MetricPosition = MetricPosition.BOTTOM
    format: MetricFormat = MetricFormat.RPM
    size: FanSize = FanSize.MD
    color: ColorRGB | None = None
    visible: bool = True

    def render(self, cr: Any, cx: float, cy: float, fan_radius: float) -> None:
        """Draw the metric badge at the configured position."""
        if not self.visible:
            return

        theme = get_theme()
        offset = get_metric_offset(self.size)
        font_size = get_font_size(self.size)
        text = _format_value(self.value, self.format)
        label = self.label

        # Calculate position
        bx, by = self._badge_position(cx, cy, fan_radius, offset)

        cr.save()

        # Value text
        cr.select_font_face("monospace", 0, 1)
        cr.set_font_size(font_size)
        ext = cr.text_extents(text)

        if self.color is not None:
            color = self.color
        else:
            color = theme.tokens.colors.fg
        cr.set_source_rgba(color.r, color.g, color.b, 0.95)
        cr.move_to(bx - ext.width / 2, by + ext.height / 2)
        cr.show_text(text)

        # Label text (smaller, below/above value)
        if label:
            cr.set_font_size(max(8, font_size - 4))
            label_color = theme.tokens.colors.fg_muted
            cr.set_source_rgba(label_color.r, label_color.g, label_color.b, 0.7)
            lext = cr.text_extents(label)
            label_y = by + ext.height / 2 + font_size * 0.9
            cr.move_to(bx - lext.width / 2, label_y)
            cr.show_text(label)

        cr.restore()

    def _badge_position(self, cx: float, cy: float, r: float, offset: float) -> tuple[float, float]:
        pos = self.position
        if pos == MetricPosition.TOP:
            return (cx, cy - r - offset)
        elif pos == MetricPosition.BOTTOM:
            return (cx, cy + r + offset)
        elif pos == MetricPosition.LEFT:
            return (cx - r - offset, cy)
        elif pos == MetricPosition.RIGHT:
            return (cx + r + offset, cy)
        elif pos == MetricPosition.TOP_LEFT:
            d = (r + offset) * 0.707
            return (cx - d, cy - d)
        elif pos == MetricPosition.TOP_RIGHT:
            d = (r + offset) * 0.707
            return (cx + d, cy - d)
        elif pos == MetricPosition.BOTTOM_LEFT:
            d = (r + offset) * 0.707
            return (cx - d, cy + d)
        elif pos == MetricPosition.BOTTOM_RIGHT:
            d = (r + offset) * 0.707
            return (cx + d, cy + d)
        return (cx, cy)
