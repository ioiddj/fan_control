"""Temperatures page — full heatmap + sensor list."""

from __future__ import annotations

from typing import Any

from fan_control.gui.heatmap import TempHeatmap


def build_temps_page() -> Any:
    gi, Gtk = _require_gtk()

    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    page.set_border_width(8)

    # Header
    header = Gtk.Label(xalign=0)
    header.set_markup(
        '<span font="monospace 12" foreground="#605F6B"> Temperature Sensors </span>'
    )
    page.pack_start(header, False, False, 0)

    # Heatmap
    heatmap = TempHeatmap()
    heatmap_area = Gtk.DrawingArea()
    heatmap_area.set_size_request(-1, 400)
    heatmap.attach(heatmap_area)

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.add(heatmap_area)
    page.pack_start(scroll, True, True, 0)

    page._fc_heatmap = heatmap
    return page


def update_temps_page(page: Any, temperatures: dict[str, float]) -> None:
    page._fc_heatmap.update(temperatures)


def _require_gtk() -> tuple[Any, Any]:
    from fan_control.gui import require_gtk
    return require_gtk()
