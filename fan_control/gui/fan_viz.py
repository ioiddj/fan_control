"""Animated fan blade visualization — Cairo DrawingArea that spins at actual RPM."""

from __future__ import annotations

import math
from typing import Any

from fan_control.gui.colors import BRAND_B, DANGER, FG, FG_FAINT, FG_MUTED, SEP, SUCCESS


class FanViz:
    """Manages a Gtk.DrawingArea that renders an animated fan.

    The fan has 5 geometric blades (Magi aesthetic — clean Bézier curves),
    a center hub, and a stator ring.  Blade rotation speed matches the
    physical fan's RPM via exponential smoothing at 30 fps.
    """

    NUM_BLADES = 5
    FPS = 30
    TICK_MS = 1000 // FPS
    SMOOTHING = 0.08  # exponential approach factor per frame
    BLADE_ARC = 0.52  # radians — half-width of each blade at the tip

    def __init__(self) -> None:
        self._target_rpm: float = 0.0
        self._display_rpm: float = 0.0
        self._angle: float = 0.0
        self._mode: str = "AUTO"  # AUTO / MANUAL / OFF
        self._pwm: int = 0
        self._pwm_max: int = 255
        self._tid: int = 0
        self._alive: bool = True
        self._widget: Any = None

    def attach(self, widget: Any) -> None:
        """Bind to a Gtk.DrawingArea and start the animation loop."""
        self._widget = widget
        widget.connect("draw", self._on_draw)
        widget.set_app_paintable(True)
        self._tid = 0
        self._alive = True
        self._start_tick()

    def _start_tick(self) -> None:
        if self._tid:
            return
        from gi.repository import GLib
        self._tid = GLib.timeout_add(self.TICK_MS, self._tick)

    def _tick(self) -> bool:
        if not self._alive:
            self._tid = 0
            return False
        diff = self._target_rpm - self._display_rpm
        self._display_rpm += diff * self.SMOOTHING
        if abs(diff) < 0.5:
            self._display_rpm = self._target_rpm
        # advance rotation angle (radians per frame)
        if self._display_rpm > 0:
            rps = self._display_rpm / 60.0
            self._angle += rps * 2.0 * math.pi * (self.TICK_MS / 1000.0)
            self._angle %= 2.0 * math.pi
        if self._widget is not None:
            self._widget.queue_draw()
        return True

    def stop(self) -> None:
        """Stop the animation timer."""
        self._alive = False
        if self._tid:
            from gi.repository import GLib
            GLib.source_remove(self._tid)
            self._tid = 0

    def update(self, rpm: int, mode: str, pwm: int, pwm_max: int = 255) -> None:
        """Update the target state.  Call from the refresh loop."""
        self._target_rpm = float(rpm)
        self._mode = mode
        self._pwm = pwm
        self._pwm_max = max(1, pwm_max)

    # ── drawing ──────────────────────────────────────────────────────────

    def _on_draw(self, widget: Any, cr: Any) -> bool:
        alloc = widget.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        if w <= 1 or h <= 1:
            return False

        cx, cy = w / 2.0, h / 2.0 - 10  # center offset slightly up for text space
        radius = min(w, h - 40) / 2.0 - 8  # leave room for RPM text below
        if radius < 10:
            return False

        self._draw_stator(cr, cx, cy, radius)
        self._draw_blades(cr, cx, cy, radius)
        self._draw_hub(cr, cx, cy)
        self._draw_pwm_arc(cr, cx, cy, radius)
        self._draw_text(widget, cr, cx, cy, radius)
        return False

    def _stator_color(self) -> tuple[float, float, float]:
        return SEP

    def _blade_color(self) -> tuple[float, float, float]:
        if self._mode == "OFF":
            return FG_FAINT
        if self._mode == "MANUAL":
            return BRAND_B
        return SUCCESS

    def _blade_alpha(self) -> float:
        if self._display_rpm < 1:
            return 0.6
        return 0.85

    def _draw_stator(self, cr: Any, cx: float, cy: float, r: float) -> None:
        # Outer ring
        cr.set_source_rgb(*self._stator_color())
        cr.set_line_width(2.0)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        # Inner ring (subtle)
        cr.set_line_width(0.5)
        cr.arc(cx, cy, r * 0.92, 0, 2 * math.pi)
        cr.stroke()

    def _draw_blades(self, cr: Any, cx: float, cy: float, r: float) -> None:
        color = self._blade_color()
        alpha = self._blade_alpha()
        blade_r = r * 0.88  # blade tip radius (inside stator)
        hub_r = r * 0.18    # hub radius

        for i in range(self.NUM_BLADES):
            angle = self._angle + (2.0 * math.pi * i / self.NUM_BLADES)
            cr.save()
            cr.translate(cx, cy)
            cr.rotate(angle)

            # Blade body — curved polygon
            hw = self.BLADE_ARC  # half angular width at tip
            cr.move_to(hub_r * math.cos(-hw * 0.6), hub_r * math.sin(-hw * 0.6))

            # Leading edge (Bézier to tip)
            mid_r = blade_r * 0.55
            cr.curve_to(
                mid_r * math.cos(-hw * 0.9), mid_r * math.sin(-hw * 0.9),
                blade_r * 0.8 * math.cos(-hw * 0.7), blade_r * 0.8 * math.sin(-hw * 0.7),
                blade_r * math.cos(-hw * 0.3), blade_r * math.sin(-hw * 0.3),
            )
            # Tip
            cr.line_to(blade_r, 0.0)
            # Trailing edge (Bézier back to hub)
            cr.curve_to(
                blade_r * 0.8 * math.cos(hw * 0.7), blade_r * 0.8 * math.sin(hw * 0.7),
                mid_r * math.cos(hw * 0.9), mid_r * math.sin(hw * 0.9),
                hub_r * math.cos(hw * 0.6), hub_r * math.sin(hw * 0.6),
            )
            cr.close_path()

            # Fill
            cr.set_source_rgba(color[0], color[1], color[2], alpha)
            cr.fill_preserve()
            # Stroke
            cr.set_source_rgba(color[0], color[1], color[2], alpha * 0.5)
            cr.set_line_width(0.5)
            cr.stroke()

            cr.restore()

    def _draw_hub(self, cr: Any, cx: float, cy: float) -> None:
        # Center hub circle
        r = 8
        cr.set_source_rgb(*FG_FAINT)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgb(*SEP)
        cr.set_line_width(1.0)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        # Center dot
        cr.set_source_rgb(*FG)
        cr.arc(cx, cy, 2.0, 0, 2 * math.pi)
        cr.fill()

    def _draw_pwm_arc(self, cr: Any, cx: float, cy: float, r: float) -> None:
        """Small arc gauge around the fan showing PWM duty cycle."""
        if self._mode == "OFF":
            return
        arc_r = r + 6
        # Arc from -135° to +135° (270° sweep)
        start = math.radians(-135)
        end = math.radians(135)
        sweep = end - start
        fill_end = start + sweep * (self._pwm / self._pwm_max)

        # Background arc
        cr.set_source_rgba(*SEP, 0.3)
        cr.set_line_width(3.0)
        cr.arc(cx, cy, arc_r, start, end)
        cr.stroke()

        # Filled portion
        if self._pwm > 0:
            color = self._blade_color()
            cr.set_source_rgba(color[0], color[1], color[2], 0.7)
            cr.set_line_width(3.0)
            cr.arc(cx, cy, arc_r, start, fill_end)
            cr.stroke()

    def _draw_text(self, widget: Any, cr: Any, cx: float, cy: float, r: float) -> None:
        """Draw RPM value and mode badge below the fan."""
        text_y = cy + r + 20

        # RPM value
        rpm_text = f"{int(self._display_rpm)}"
        cr.select_font_face("monospace", 0, 1)  # bold
        cr.set_font_size(20)
        ext = cr.text_extents(rpm_text)
        cr.set_source_rgb(*FG)
        cr.move_to(cx - ext.width / 2, text_y)
        cr.show_text(rpm_text)

        # "RPM" label
        cr.set_font_size(10)
        cr.set_source_rgb(*FG_MUTED)
        rpm_ext = cr.text_extents("RPM")
        cr.move_to(cx + ext.width / 2 + 4, text_y - 4)
        cr.show_text("RPM")

        # Mode badge
        mode_y = text_y + 18
        mode_colors = {
            "AUTO": SUCCESS,
            "MANUAL": BRAND_B,
            "OFF": DANGER,
        }
        mode_color = mode_colors.get(self._mode, FG_FAINT)
        cr.select_font_face("monospace", 0, 1)
        cr.set_font_size(10)
        mode_ext = cr.text_extents(self._mode)
        cr.set_source_rgb(*mode_color)
        cr.move_to(cx - mode_ext.width / 2, mode_y)
        cr.show_text(self._mode)

    def destroy(self) -> None:
        """Clean up timer on widget destroy."""
        self.stop()
