"""Info text labels at cardinal positions around the fan center."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from fanviz.sizes import FanSize, get_font_size
from fanviz.colors import ColorRGB
from fanviz.theme import get_theme


class InfoPosition(Enum):
    TOP = "top"
    RIGHT = "right"
    BOTTOM = "bottom"
    LEFT = "left"
    TOP_LEFT = "top_left"
    TOP_RIGHT = "top_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_RIGHT = "bottom_right"


@dataclass
class InfoText:
    """A text label at a cardinal position around the fan center."""
    text: str = ""
    position: InfoPosition = InfoPosition.BOTTOM
    size: FanSize = FanSize.MD
    color: ColorRGB | None = None
    visible: bool = True
    show_leader_line: bool = False

    def render(self, cr: Any, cx: float, cy: float, fan_radius: float) -> None:
        if not self.visible or not self.text:
            return

        theme = get_theme()
        font_size = max(8, get_font_size(self.size) - 2)
        offset = fan_radius * 0.65

        tx, ty = self._text_position(cx, cy, offset)

        cr.save()

        # Leader line
        if self.show_leader_line:
            line_color = theme.tokens.colors.fg_faint
            cr.set_source_rgba(line_color.r, line_color.g, line_color.b, 0.4)
            cr.set_line_width(0.5)
            cr.move_to(cx, cy)
            cr.line_to(tx, ty)
            cr.stroke()

        # Text
        cr.select_font_face("sans-serif", 0, 0)
        cr.set_font_size(font_size)
        ext = cr.text_extents(self.text)

        color = self.color or theme.tokens.colors.fg_muted
        cr.set_source_rgba(color.r, color.g, color.b, 0.8)
        cr.move_to(tx - ext.width / 2, ty + ext.height / 2)
        cr.show_text(self.text)

        cr.restore()

    def _text_position(self, cx: float, cy: float, offset: float) -> tuple[float, float]:
        pos = self.position
        if pos == InfoPosition.TOP:
            return (cx, cy - offset)
        elif pos == InfoPosition.BOTTOM:
            return (cx, cy + offset)
        elif pos == InfoPosition.LEFT:
            return (cx - offset, cy)
        elif pos == InfoPosition.RIGHT:
            return (cx + offset, cy)
        elif pos == InfoPosition.TOP_LEFT:
            return (cx - offset * 0.707, cy - offset * 0.707)
        elif pos == InfoPosition.TOP_RIGHT:
            return (cx + offset * 0.707, cy - offset * 0.707)
        elif pos == InfoPosition.BOTTOM_LEFT:
            return (cx - offset * 0.707, cy + offset * 0.707)
        elif pos == InfoPosition.BOTTOM_RIGHT:
            return (cx + offset * 0.707, cy + offset * 0.707)
        return (cx, cy)
