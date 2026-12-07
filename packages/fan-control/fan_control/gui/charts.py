"""Cairo-native real-time time-series chart widget."""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Any

from fan_control.gui.colors import BRAND_A, BRAND_B, FG_MUTED, SEP


class TimeSeriesChart:
    """Cairo-drawn time-series chart with gradient fills and Bézier smoothing.

    Attach to a Gtk.DrawingArea via :meth:`attach`.  Feed data via
    :meth:`add_point` and the chart redraws automatically.
    """

    MAX_POINTS = 180  # 3 minutes at 1 pt/sec
    GRID_COLOR = SEP
    AXIS_COLOR = FG_MUTED

    def __init__(self, num_series: int = 2) -> None:
        self._series: list[deque[tuple[float, float]]] = [
            deque(maxlen=self.MAX_POINTS) for _ in range(num_series)
        ]
        self._series_colors = [BRAND_A, BRAND_B, (1.0, 0.6, 0.2), (0.4, 0.8, 0.4)]
        self._series_labels = [f"fan{i+1}" for i in range(num_series)]
        self._y_min = 0.0
        self._y_max = 5000.0
        self._widget: Any = None

    def attach(self, widget: Any) -> None:
        self._widget = widget
        widget.connect("draw", self._on_draw)
        widget.set_app_paintable(True)

    def set_labels(self, labels: list[str]) -> None:
        self._series_labels = labels[: len(self._series)]

    def add_point(
        self, series_idx: int, value: float, timestamp: float | None = None,
        *, redraw: bool = True,
    ) -> None:
        if series_idx >= len(self._series):
            return
        ts = timestamp or time.time()
        self._series[series_idx].append((ts, value))
        if redraw:
            self._auto_scale()
            if self._widget is not None:
                self._widget.queue_draw()

    def add_points(self, values: list[tuple[int, float]], timestamp: float | None = None) -> None:
        ts = timestamp or time.time()
        changed = False
        for series_idx, value in values:
            if series_idx >= len(self._series):
                continue
            self._series[series_idx].append((ts, value))
            changed = True
        if not changed or self._widget is None:
            return
        last_values = tuple(v for _, v in values)
        last_draw = getattr(self, "_last_draw_state", None)
        now_mono = time.monotonic()
        if last_draw is not None:
            prev_values, prev_ts = last_draw
            # Redraw when values change, or periodically to advance the time axis.
            if prev_values == last_values and (now_mono - prev_ts) < 4.0:
                self._auto_scale()
                return
        self._last_draw_state = (last_values, now_mono)
        self._auto_scale()
        self._widget.queue_draw()

    def clear(self) -> None:
        for s in self._series:
            s.clear()
        self._y_max = 5000.0
        self._y_min = 0.0

    def _auto_scale(self) -> None:
        vals = [v for s in self._series for _, v in s]
        if not vals:
            return
        data_max = max(vals)
        self._y_max = max(500.0, math.ceil(data_max / 500.0) * 500.0 + 500.0)
        self._y_min = 0.0

    # ── drawing ──────────────────────────────────────────────────────────

    def _on_draw(self, widget: Any, cr: Any) -> bool:
        alloc = widget.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        if w <= 20 or h <= 20:
            return False

        # Background
        cr.set_source_rgb(0.04, 0.04, 0.04)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        pad_left, pad_right, pad_top, pad_bottom = 50, 12, 12, 24
        chart_x = pad_left
        chart_y = pad_top
        chart_w = w - pad_left - pad_right
        chart_h = h - pad_top - pad_bottom

        if chart_w < 10 or chart_h < 10:
            return False

        self._draw_grid(cr, chart_x, chart_y, chart_w, chart_h)
        self._draw_axes(cr, chart_x, chart_y, chart_w, chart_h)
        for i, series in enumerate(self._series):
            if series:
                color = self._series_colors[i % len(self._series_colors)]
                self._draw_series(cr, list(series), color, chart_x, chart_y, chart_w, chart_h)
        self._draw_legend(cr, w, pad_top)
        return False

    def _draw_grid(self, cr: Any, x: float, y: float, w: float, h: float) -> None:
        cr.set_source_rgba(*self.GRID_COLOR, 0.3)
        cr.set_line_width(0.5)

        # Horizontal grid lines at round RPM values
        step = self._grid_step()
        val = 0.0
        while val <= self._y_max:
            py = y + h - (val - self._y_min) / (self._y_max - self._y_min) * h
            cr.move_to(x, py)
            cr.line_to(x + w, py)
            val += step
        cr.stroke()

    def _grid_step(self) -> float:
        span = self._y_max - self._y_min
        if span <= 1000:
            return 200.0
        if span <= 3000:
            return 500.0
        return 1000.0

    def _draw_axes(self, cr: Any, x: float, y: float, w: float, h: float) -> None:
        cr.set_source_rgb(*self.AXIS_COLOR)
        cr.set_line_width(1.0)
        # Y-axis
        cr.move_to(x, y)
        cr.line_to(x, y + h)
        cr.stroke()
        # X-axis
        cr.move_to(x, y + h)
        cr.line_to(x + w, y + h)
        cr.stroke()

        # Y-axis labels
        cr.select_font_face("monospace", 0, 0)
        cr.set_font_size(9)
        step = self._grid_step()
        val = 0.0
        while val <= self._y_max:
            py = y + h - (val - self._y_min) / (self._y_max - self._y_min) * h
            label = f"{int(val)}"
            ext = cr.text_extents(label)
            cr.move_to(x - ext.width - 4, py + 3)
            cr.show_text(label)
            val += step

        # X-axis: time labels (last N seconds)
        if not hasattr(self, "_series") or not self._series:
            return
        all_ts = [ts for s in self._series for ts, _ in s]
        if not all_ts:
            return
        t_max = max(all_ts)
        t_min = t_max - 120  # 2 minutes
        cr.set_font_size(8)
        for t_label in range(int(t_min) + 30, int(t_max) + 1, 30):
            px = x + (t_label - t_min) / (t_max - t_min) * w
            secs_ago = int(t_max - t_label)
            label = f"-{secs_ago}s" if secs_ago > 0 else "now"
            ext = cr.text_extents(label)
            cr.move_to(px - ext.width / 2, y + h + 14)
            cr.show_text(label)

    def _draw_series(
        self,
        cr: Any,
        points: list[tuple[float, float]],
        color: tuple[float, float, float],
        x: float,
        y: float,
        w: float,
        h: float,
    ) -> None:
        if len(points) < 2:
            return

        t_min = points[0][0]
        t_max = points[-1][0]
        t_span = max(t_max - t_min, 0.001)

        # Build pixel points
        px_points = []
        for ts, val in points:
            px = x + (ts - t_min) / t_span * w
            py = y + h - (val - self._y_min) / (self._y_max - self._y_min) * h
            py = max(y, min(y + h, py))
            px_points.append((px, py))

        # Gradient fill under curve
        cr.move_to(px_points[0][0], y + h)
        cr.line_to(px_points[0][0], px_points[0][1])
        for i in range(1, len(px_points)):
            prev = px_points[i - 1]
            curr = px_points[i]
            cp_x = (prev[0] + curr[0]) / 2.0
            cr.curve_to(cp_x, prev[1], cp_x, curr[1], curr[0], curr[1])
        cr.line_to(px_points[-1][0], y + h)
        cr.close_path()

        pat = cairo.LinearGradient(0, y, 0, y + h)
        pat.add_color_stop_rgba(0.0, color[0], color[1], color[2], 0.25)
        pat.add_color_stop_rgba(1.0, color[0], color[1], color[2], 0.02)
        cr.set_source(pat)
        cr.fill()

        # Line stroke
        cr.set_source_rgb(*color)
        cr.set_line_width(1.5)
        cr.move_to(px_points[0][0], px_points[0][1])
        for i in range(1, len(px_points)):
            prev = px_points[i - 1]
            curr = px_points[i]
            cp_x = (prev[0] + curr[0]) / 2.0
            cr.curve_to(cp_x, prev[1], cp_x, curr[1], curr[0], curr[1])
        cr.stroke()

    def _draw_legend(self, cr: Any, w: float, pad_top: float) -> None:
        cr.set_font_size(9)
        x = w - 10
        for i in range(len(self._series) - 1, -1, -1):
            if not self._series[i]:
                continue
            color = self._series_colors[i % len(self._series_colors)]
            label = self._series_labels[i] if i < len(self._series_labels) else f"s{i}"
            ext = cr.text_extents(label)
            x -= ext.width + 4
            cr.set_source_rgb(*color)
            cr.move_to(x, pad_top + 10)
            cr.show_text(label)
            # Dot
            cr.arc(x - 6, pad_top + 7, 3, 0, 2 * math.pi)
            cr.fill()
            x -= 16


# Needed for gradient fills
import cairo  # noqa: E402  # type: ignore[import-not-found]
