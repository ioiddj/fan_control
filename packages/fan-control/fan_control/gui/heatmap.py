"""Temperature heatmap — horizontal bars color-coded by temperature."""

from __future__ import annotations

from typing import Any

from fan_control.gui.colors import FG, FG_FAINT, FG_MUTED, SEP, temp_to_rgb


class TempHeatmap:
    """Cairo-drawn temperature heatmap with grouped sensor rows.

    Each sensor is a horizontal bar whose fill color maps from
    blue (cold) → green → yellow → orange → red (hot) via
    :func:`fan_control.gui.colors.temp_to_rgb`.
    """

    ROW_HEIGHT = 18
    ROW_GAP = 2
    GROUP_PAD = 8
    BAR_MIN_WIDTH = 4  # px, visible even at 0°C
    MAX_TEMP = 100.0

    def __init__(self) -> None:
        self._sensors: list[tuple[str, str, float]] = []  # (group, label, temp_c)
        self._widget: Any = None

    def attach(self, widget: Any) -> None:
        self._widget = widget
        widget.connect("draw", self._on_draw)
        widget.set_app_paintable(True)

    def update(self, temperatures: dict[str, float]) -> None:
        """Update from hardware.discover().temperatures dict."""
        grouped: dict[str, list[tuple[str, float]]] = {}
        for key, temp in sorted(temperatures.items()):
            parts = key.split("/", 1)
            group = parts[0] if len(parts) > 1 else "other"
            label = parts[1] if len(parts) > 1 else key
            grouped.setdefault(group, []).append((label, temp))

        sensors: list[tuple[str, str, float]] = []
        for group in sorted(grouped):
            for label, temp in sorted(grouped[group], key=lambda x: -x[1]):
                sensors.append((group, label, temp))

        if sensors == self._sensors:
            return
        self._sensors = sensors
        if self._widget is not None:
            self._widget.queue_draw()

    def _grouped_rows(self) -> list[tuple[str | None, str, float]]:
        """Return (group_header_or_None, label, temp) for rendering."""
        rows: list[tuple[str | None, str, float]] = []
        last_group = None
        for group, label, temp in self._sensors:
            if group != last_group:
                rows.append((group, "", 0.0))
                last_group = group
            rows.append((None, label, temp))
        return rows

    def _total_height(self) -> int:
        rows = self._grouped_rows()
        h = 0
        for group, label, _ in rows:
            if group is not None:
                h += self.ROW_HEIGHT + self.GROUP_PAD
            else:
                h += self.ROW_HEIGHT + self.ROW_GAP
        return h + 4

    def _on_draw(self, widget: Any, cr: Any) -> bool:
        alloc = widget.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        if w < 20 or h < 10:
            return False

        # Background
        cr.set_source_rgb(0.04, 0.04, 0.04)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        rows = self._grouped_rows()
        if not rows:
            return False

        label_width = min(180, w * 0.3)
        bar_x = label_width + 8
        bar_width = w - bar_x - 55  # room for value text
        value_x = w - 50

        y = 4.0
        cr.select_font_face("monospace", 0, 0)
        cr.set_font_size(10)

        for group, label, temp in rows:
            if group is not None:
                # Group header
                y += self.GROUP_PAD
                cr.set_source_rgb(*FG_FAINT)
                cr.set_font_size(10)
                cr.move_to(4, y + self.ROW_HEIGHT - 4)
                cr.show_text(group.upper())
                # Separator line
                cr.set_source_rgba(*SEP, 0.4)
                cr.set_line_width(0.5)
                cr.move_to(4, y + self.ROW_HEIGHT)
                cr.line_to(w - 4, y + self.ROW_HEIGHT)
                cr.stroke()
                y += self.ROW_HEIGHT
                continue

            # Sensor row
            y += self.ROW_GAP

            # Label
            cr.set_source_rgb(*FG_MUTED)
            cr.set_font_size(10)
            cr.move_to(8, y + self.ROW_HEIGHT - 5)
            cr.show_text(label[:28])

            # Bar background
            cr.set_source_rgba(*SEP, 0.3)
            cr.rectangle(bar_x, y + 3, bar_width, self.ROW_HEIGHT - 6)
            cr.fill()

            # Bar fill
            if temp > 0:
                fill_w = max(self.BAR_MIN_WIDTH, (temp / self.MAX_TEMP) * bar_width)
                fill_w = min(fill_w, bar_width)
                r, g, b = temp_to_rgb(temp)
                cr.set_source_rgb(r, g, b)
                cr.rectangle(bar_x, y + 3, fill_w, self.ROW_HEIGHT - 6)
                cr.fill()

                # Bright edge on the fill end
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.2)
                cr.rectangle(bar_x + fill_w - 1, y + 3, 1, self.ROW_HEIGHT - 6)
                cr.fill()

            # Value text
            cr.set_source_rgb(*FG)
            cr.set_font_size(10)
            val_text = f"{temp:.0f}°C" if temp > 0 else "—"
            ext = cr.text_extents(val_text)
            cr.move_to(value_x - ext.width / 2, y + self.ROW_HEIGHT - 5)
            cr.show_text(val_text)

            # Critical flash
            if temp >= 90:
                cr.set_source_rgba(1.0, 0.341, 0.490, 0.15)
                cr.rectangle(0, y, w, self.ROW_HEIGHT)
                cr.fill()

            y += self.ROW_HEIGHT

        return False
