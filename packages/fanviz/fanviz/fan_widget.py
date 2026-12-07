"""Core fan widget — Cairo-drawn animated fan with all variants and sizes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Any

from fanviz.sizes import FanSize, get_hub_radius, get_stroke_width, get_blade_detail
from fanviz.colors import ColorRGB, FG_FAINT
from fanviz.theme import get_theme
from fanviz.selection import SelectionMode, render_selection
from fanviz.cairo_utils import draw_blade_bezier
from fanviz.animations import AnimationEngine


class ColorVariant(Enum):
    SOLID = "solid"
    OUTLINE = "outline"
    GHOST = "ghost"
    ANIMATED = "animated"


class StyleVariant(Enum):
    DEFAULT = "default"
    COMPACT = "compact"
    MINIMAL = "minimal"


@dataclass
class FanProps:
    """All configurable properties for a fan widget."""
    rpm: int = 0
    pwm: int = 0
    pwm_max: int = 255
    mode: str = "AUTO"
    size: FanSize = FanSize.MD
    color_variant: ColorVariant = ColorVariant.SOLID
    style: StyleVariant = StyleVariant.DEFAULT
    selected: bool = False
    selection: SelectionMode = SelectionMode.BORDER_SHIFT
    num_blades: int = 5
    anim_speed: float = 1.0
    show_pwm_arc: bool = True
    show_hub: bool = True
    blade_half_arc: float = 0.52


# Global animation engine
_engine: AnimationEngine | None = None


def _get_engine() -> AnimationEngine:
    global _engine
    if _engine is None:
        _engine = AnimationEngine()
    return _engine


class FanWidget:
    """Animated fan visualization. Attach to a Gtk.DrawingArea.

    Usage:
        widget = FanWidget()
        widget.attach(drawing_area)
        widget.update(rpm=3200, mode="AUTO", pwm=128)
    """

    NUM_BLADES = 5
    SMOOTHING = 0.08

    def __init__(self, props: FanProps | None = None) -> None:
        self.props = props or FanProps()
        self._target_rpm: float = 0.0
        self._display_rpm: float = 0.0
        self._angle: float = 0.0
        self._frame: int = 0
        self._widget: Any = None
        self._alive: bool = False

    def attach(self, widget: Any) -> None:
        self._widget = widget
        widget.connect("draw", self._on_draw)
        widget.set_app_paintable(True)
        self._alive = True
        _get_engine().register(self)
        _get_engine().ensure_running()

    def detach(self) -> None:
        self._alive = False
        _get_engine().unregister(self)
        self._widget = None

    def update(self, **kwargs: object) -> None:
        """Update props. Accepts any FanProps field name."""
        changed = False
        for key, val in kwargs.items():
            if hasattr(self.props, key) and getattr(self.props, key) != val:
                object.__setattr__(self.props, key, val)
                changed = True
        if "rpm" in kwargs:
            self._target_rpm = float(self.props.rpm)
        if changed and self._widget is not None:
            self._widget.queue_draw()
        if changed or self.needs_animation():
            _get_engine().ensure_running()

    def _is_visible(self) -> bool:
        """Whether the drawing area is mapped (i.e. its tab is on screen).

        A hidden widget must not keep the shared 12fps timer alive: the fan
        looks identical to nobody, and the engine's tick would still fire and
        iterate every registered widget. A test/widget without ``get_mapped``
        is treated as visible so the animation still runs.
        """
        if self._widget is None:
            return False
        try:
            return bool(self._widget.get_mapped())
        except Exception:
            return True

    def needs_animation(self) -> bool:
        if not self._alive or not self._is_visible():
            return False
        if abs(self._target_rpm - self._display_rpm) > 0.5 or self._display_rpm > 0.5:
            return True
        if self.props.color_variant == ColorVariant.ANIMATED and (
            self._display_rpm > 0 or self._target_rpm > 0
        ):
            return True
        if self.props.selected and self.props.selection in (
            SelectionMode.MARCHING_ANTS,
            SelectionMode.GLOW_PULSE,
            SelectionMode.HAZARD_STREAMING,
        ):
            return True
        return False

    # ── animation tick ──

    def on_animation_tick(self, frame: int, dt: float) -> None:
        if not self._alive:
            return
        self._frame = frame
        prev_rpm = self._display_rpm
        prev_angle = self._angle

        diff = self._target_rpm - self._display_rpm
        self._display_rpm += diff * self.SMOOTHING
        if abs(diff) < 0.5:
            self._display_rpm = self._target_rpm
        if self._display_rpm > 0:
            rps = self._display_rpm / 60.0
            self._angle += rps * 2.0 * math.pi * dt * self.props.anim_speed
            self._angle %= 2.0 * math.pi

        needs_draw = (
            abs(self._display_rpm - prev_rpm) > 1e-3
            or abs(self._angle - prev_angle) > 1e-6
        )
        # Animated color cycles with frame while the fan is active.
        if self.props.color_variant == ColorVariant.ANIMATED and (
            self._display_rpm > 0 or self._target_rpm > 0
        ):
            needs_draw = True
        # Some selection effects are time-varying.
        if self.props.selected and self.props.selection in (
            SelectionMode.MARCHING_ANTS,
            SelectionMode.GLOW_PULSE,
            SelectionMode.HAZARD_STREAMING,
        ):
            needs_draw = True

        if needs_draw and self._widget is not None:
            try:
                if not self._widget.get_mapped():
                    return
            except Exception:
                pass
            self._widget.queue_draw()

    # ── color derivation ──

    def _blade_color(self) -> ColorRGB:
        theme = get_theme()
        c = theme.tokens.colors
        if self.props.mode == "OFF":
            return FG_FAINT
        if self.props.color_variant == ColorVariant.ANIMATED:
            return self._animated_color()
        if self.props.color_variant == ColorVariant.OUTLINE:
            return c.brand_b
        if self.props.color_variant == ColorVariant.GHOST:
            return FG_FAINT
        # SOLID — mode-dependent
        if self.props.mode == "MANUAL":
            return c.brand_b
        return c.success

    def _animated_color(self) -> ColorRGB:
        """Cyclic rainbow-ish color for animated variant."""
        t = (self._frame % 120) / 120.0
        r = (math.sin(t * 2.0 * math.pi) + 1.0) / 2.0
        g = (math.sin(t * 2.0 * math.pi + 2.094) + 1.0) / 2.0
        b = (math.sin(t * 2.0 * math.pi + 4.189) + 1.0) / 2.0
        return ColorRGB(r, g, b)

    def _blade_alpha(self) -> float:
        if self.props.color_variant == ColorVariant.GHOST:
            return 0.25
        if self.props.color_variant == ColorVariant.OUTLINE:
            return 0.0
        if self._display_rpm < 1:
            return 0.6
        return 0.85

    def _stator_color(self) -> ColorRGB:
        theme = get_theme()
        return theme.tokens.colors.sep

    def _hub_color(self) -> ColorRGB:
        return FG_FAINT

    def _pwm_arc_color(self) -> ColorRGB:
        return self._blade_color()

    # ── drawing ──

    def _on_draw(self, widget: Any, cr: Any) -> bool:
        alloc = widget.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        if w <= 1 or h <= 1:
            return False

        radius = min(w, h) / 2.0 - 8
        if radius < 10:
            return False

        cx, cy = w / 2.0, h / 2.0
        theme = get_theme()
        detail = get_blade_detail(self.props.size)
        stroke_w = get_stroke_width(self.props.size)

        # Selection layer (behind fan)
        render_selection(
            cr, cx, cy, radius,
            mode=self.props.selection,
            frame=self._frame,
            selected=self.props.selected,
            line_width=stroke_w,
        )

        # Stator ring
        self._draw_stator(cr, cx, cy, radius, theme)

        # Blades
        self._draw_blades(cr, cx, cy, radius, detail, theme)

        # Hub
        if self.props.show_hub:
            self._draw_hub(cr, cx, cy, theme)

        # PWM arc
        if self.props.show_pwm_arc:
            self._draw_pwm_arc(cr, cx, cy, radius, theme)

        return False

    def _draw_stator(self, cr: Any, cx: float, cy: float, r: float, theme: Any) -> None:
        color = self._stator_color()
        stroke_w = get_stroke_width(self.props.size)
        cr.set_source_rgba(color.r, color.g, color.b, 0.8)
        cr.set_line_width(stroke_w)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        # Inner ring
        cr.set_line_width(stroke_w * 0.5)
        cr.arc(cx, cy, r * 0.92, 0, 2 * math.pi)
        cr.stroke()

    def _draw_blades(self, cr: Any, cx: float, cy: float, r: float, detail: str, theme: Any) -> None:
        color = self._blade_color()
        alpha = self._blade_alpha()
        blade_r = r * 0.88
        hub_r = get_hub_radius(self.props.size)
        half_arc = self.props.blade_half_arc
        n = self.props.num_blades

        if self.props.color_variant == ColorVariant.OUTLINE:
            stroke_w = get_stroke_width(self.props.size)
            for i in range(n):
                angle = self._angle + (2.0 * math.pi * i / n)
                cr.save()
                cr.translate(cx, cy)
                cr.rotate(angle)
                draw_blade_bezier(cr, hub_r, blade_r, half_arc, detail)
                cr.set_source_rgba(color.r, color.g, color.b, 0.8)
                cr.set_line_width(stroke_w)
                cr.stroke()
                cr.restore()
        else:
            for i in range(n):
                angle = self._angle + (2.0 * math.pi * i / n)
                cr.save()
                cr.translate(cx, cy)
                cr.rotate(angle)
                draw_blade_bezier(cr, hub_r, blade_r, half_arc, detail)
                cr.set_source_rgba(color.r, color.g, color.b, alpha)
                cr.fill_preserve()
                cr.set_source_rgba(color.r, color.g, color.b, alpha * 0.5)
                cr.set_line_width(0.5)
                cr.stroke()
                cr.restore()

    def _draw_hub(self, cr: Any, cx: float, cy: float, theme: Any) -> None:
        hub_r = get_hub_radius(self.props.size)
        color = self._hub_color()
        cr.set_source_rgba(color.r, color.g, color.b, 0.9)
        cr.arc(cx, cy, hub_r, 0, 2 * math.pi)
        cr.fill()
        # Ring
        sep = theme.tokens.colors.sep
        cr.set_source_rgba(sep.r, sep.g, sep.b, 0.7)
        cr.set_line_width(1.0)
        cr.arc(cx, cy, hub_r, 0, 2 * math.pi)
        cr.stroke()
        # Center dot
        fg = theme.tokens.colors.fg
        cr.set_source_rgba(fg.r, fg.g, fg.b, 0.9)
        cr.arc(cx, cy, 2.0, 0, 2 * math.pi)
        cr.fill()

    def _draw_pwm_arc(self, cr: Any, cx: float, cy: float, r: float, theme: Any) -> None:
        if self.props.mode == "OFF":
            return
        arc_r = r + 6
        start = math.radians(-135)
        end = math.radians(135)
        sweep = end - start
        fill_end = start + sweep * (self.props.pwm / max(1, self.props.pwm_max))

        # Background arc
        sep = theme.tokens.colors.sep
        cr.set_source_rgba(sep.r, sep.g, sep.b, 0.3)
        cr.set_line_width(3.0)
        cr.arc(cx, cy, arc_r, start, end)
        cr.stroke()

        # Filled portion
        if self.props.pwm > 0:
            color = self._pwm_arc_color()
            cr.set_source_rgba(color.r, color.g, color.b, 0.7)
            cr.arc(cx, cy, arc_r, start, fill_end)
            cr.stroke()

    def destroy(self) -> None:
        self.detach()
