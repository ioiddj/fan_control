"""Standalone demo showing all fanviz variants, sizes, and selections."""

from __future__ import annotations

import sys
from pathlib import Path

# Add parent dir so we can import fanviz without install
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# E402: the imports below must follow the sys.path insert above.
from fanviz.sizes import FanSize  # noqa: E402
from fanviz.colors import WARN  # noqa: E402
from fanviz.fan_widget import FanWidget, FanProps, ColorVariant  # noqa: E402
from fanviz.selection import SelectionMode  # noqa: E402
from fanviz.metrics import MetricBadge, MetricPosition, MetricFormat  # noqa: E402
from fanviz.info_text import InfoText, InfoPosition  # noqa: E402
from fanviz.theme import Theme  # noqa: E402


def main() -> None:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib

    win = Gtk.Window(title="FanViz Demo")
    win.set_default_size(1200, 800)
    win.connect("destroy", Gtk.main_quit)

    from fanviz import theme as _t
    _t._current_theme = Theme.default()

    vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    vbox.set_border_width(12)
    win.add(vbox)

    # Title
    title = Gtk.Label()
    title.set_markup(
        '<span size="xx-large" weight="bold" foreground="#6B50FF">'
        'FanViz Component Library Demo</span>'
    )
    vbox.pack_start(title, False, False, 0)

    # ── Row 1: Size scale ──
    size_label = Gtk.Label(label="Size Scale: xs → 2xl")
    size_label.set_markup('<span weight="bold" foreground="#858392">Size Scale: xs → 2xl</span>')
    vbox.pack_start(size_label, False, False, 0)

    size_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
    size_row.set_halign(Gtk.Align.CENTER)
    vbox.pack_start(size_row, False, False, 0)

    fans_by_size: list[tuple[FanSize, FanWidget]] = []
    for size in [FanSize.XS, FanSize.SM, FanSize.MD, FanSize.LG, FanSize.XL, FanSize.XXL]:
        from fanviz.sizes import get_diameter
        d = get_diameter(size)
        area = Gtk.DrawingArea()
        area.set_size_request(d + 40, d + 40)
        props = FanProps(size=size, rpm=3200, mode="AUTO", pwm=180)
        viz = FanWidget(props)
        viz.attach(area)

        lbl = Gtk.Label(label=size.value)
        lbl.set_markup(f'<span size="small" foreground="#858392">{size.value}</span>')
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col.pack_start(area, False, False, 0)
        col.pack_start(lbl, False, False, 0)
        size_row.pack_start(col, False, False, 0)
        fans_by_size.append((size, viz))

    # ── Row 2: Color variants ──
    var_label = Gtk.Label()
    var_label.set_markup('<span weight="bold" foreground="#858392">Color Variants</span>')
    vbox.pack_start(var_label, False, False, 0)

    var_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
    var_row.set_halign(Gtk.Align.CENTER)
    vbox.pack_start(var_row, False, False, 0)

    fans_by_variant: list[tuple[ColorVariant, FanWidget]] = []
    for variant in [ColorVariant.SOLID, ColorVariant.OUTLINE, ColorVariant.GHOST, ColorVariant.ANIMATED]:
        area = Gtk.DrawingArea()
        area.set_size_request(168, 168)
        props = FanProps(size=FanSize.MD, rpm=4200, mode="MANUAL", pwm=200, color_variant=variant)
        viz = FanWidget(props)
        viz.attach(area)

        lbl = Gtk.Label()
        lbl.set_markup(f'<span size="small" foreground="#858392">{variant.value}</span>')
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col.pack_start(area, False, False, 0)
        col.pack_start(lbl, False, False, 0)
        var_row.pack_start(col, False, False, 0)
        fans_by_variant.append((variant, viz))

    # ── Row 3: Selection states ──
    sel_label = Gtk.Label()
    sel_label.set_markup('<span weight="bold" foreground="#858392">Selection States</span>')
    vbox.pack_start(sel_label, False, False, 0)

    sel_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    sel_row.set_halign(Gtk.Align.CENTER)
    vbox.pack_start(sel_row, False, False, 0)

    fans_by_selection: list[tuple[SelectionMode, FanWidget]] = []
    for sel_mode in SelectionMode:
        area = Gtk.DrawingArea()
        area.set_size_request(152, 152)
        props = FanProps(
            size=FanSize.SM, rpm=2800, mode="AUTO", pwm=150,
            selected=sel_mode != SelectionMode.NONE,
            selection=sel_mode,
        )
        viz = FanWidget(props)
        viz.attach(area)

        lbl = Gtk.Label()
        lbl.set_markup(f'<span size="x-small" foreground="#858392">{sel_mode.value}</span>')
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col.pack_start(area, False, False, 0)
        col.pack_start(lbl, False, False, 0)
        sel_row.pack_start(col, False, False, 0)
        fans_by_selection.append((sel_mode, viz))

    # ── Row 4: With metrics and info text ──
    info_label = Gtk.Label()
    info_label.set_markup('<span weight="bold" foreground="#858392">With Metrics + Info Text</span>')
    vbox.pack_start(info_label, False, False, 0)

    info_area = Gtk.DrawingArea()
    info_area.set_size_request(300, 300)
    info_viz = FanWidget(FanProps(size=FanSize.LG, rpm=5600, mode="AUTO", pwm=220))
    info_viz.attach(info_area)

    # We'll draw metrics/info in the same draw callback
    def _on_info_draw(widget, cr):
        alloc = widget.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        cx, cy = w / 2.0, h / 2.0
        from fanviz.sizes import get_diameter
        r = get_diameter(FanSize.LG) / 2.0

        # Metrics
        m_rpm = MetricBadge(value=5600, label="RPM", position=MetricPosition.TOP,
                            format=MetricFormat.RPM, size=FanSize.LG)
        m_pwm = MetricBadge(value=86, label="PWM", position=MetricPosition.RIGHT,
                            format=MetricFormat.PERCENT, size=FanSize.LG)
        m_temp = MetricBadge(value=72, label="CPU", position=MetricPosition.LEFT,
                             format=MetricFormat.RPM, size=FanSize.LG, color=WARN)
        m_power = MetricBadge(value=45, label="PWR", position=MetricPosition.BOTTOM,
                              format=MetricFormat.WATTS, size=FanSize.LG)

        m_rpm.render(cr, cx, cy, r)
        m_pwm.render(cr, cx, cy, r)
        m_temp.render(cr, cx, cy, r)
        m_power.render(cr, cx, cy, r)

        # Info texts
        i_top = InfoText(text="CPU Heatsink", position=InfoPosition.TOP, size=FanSize.LG)
        i_left = InfoText(text="fan1", position=InfoPosition.LEFT, size=FanSize.LG)
        i_right = InfoText(text="LEFT", position=InfoPosition.RIGHT, size=FanSize.LG)
        i_bl = InfoText(text="3200 rpm idle", position=InfoPosition.BOTTOM_LEFT,
                        size=FanSize.LG, show_leader_line=True)

        i_top.render(cr, cx, cy, r)
        i_left.render(cr, cx, cy, r)
        i_right.render(cr, cx, cy, r)
        i_bl.render(cr, cx, cy, r)

        return False

    info_area.connect("draw", _on_info_draw)
    vbox.pack_start(info_area, True, True, 0)

    # ── Animate RPM values ──
    import random

    def _animate():
        for size, viz in fans_by_size:
            base = {FanSize.XS: 2000, FanSize.SM: 3000, FanSize.MD: 4000,
                    FanSize.LG: 5000, FanSize.XL: 6000, FanSize.XXL: 7000}
            rpm = base.get(size, 4000) + random.randint(-200, 200)
            viz.update(rpm=rpm)

        for variant, viz in fans_by_variant:
            rpm = 4200 + random.randint(-300, 300)
            viz.update(rpm=rpm)

        for sel_mode, viz in fans_by_selection:
            rpm = 2800 + random.randint(-150, 150)
            viz.update(rpm=rpm)

        info_viz.update(rpm=5600 + random.randint(-400, 400))
        return True

    GLib.timeout_add(100, _animate)

    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
