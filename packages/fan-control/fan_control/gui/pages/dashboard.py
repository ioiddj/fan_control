"""Dashboard page — fan cards with animated viz + RPM history chart."""

from __future__ import annotations

from typing import Any, Callable

from fan_control.gui.charts import TimeSeriesChart

# The fan visualisation lives in the fanviz member, which this package
# depends on. There used to be a second, near-identical implementation here
# (fan_control/gui/fan_viz.py) behind an ImportError fallback; that is what
# this import replaces.
from fanviz.fan_widget import FanWidget as FanViz  # type: ignore[import-not-found]


def build_dashboard_page(
    on_fan_action: Callable[..., None] | None = None,
) -> Any:
    """Build the main dashboard page with fan visualizations and RPM chart."""
    gi, Gtk = _require_gtk()

    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    page.set_border_width(8)

    # ── fan cards row ────────────────────────────────────────────────────
    fan_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    fan_row.set_halign(Gtk.Align.CENTER)
    page.pack_start(fan_row, False, False, 0)

    # Placeholder cards — will be populated by update_fans()
    card_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    card_box.set_halign(Gtk.Align.CENTER)
    page.pack_start(card_box, False, False, 0)

    # ── RPM chart ────────────────────────────────────────────────────────
    chart = TimeSeriesChart(num_series=4)
    chart_area = Gtk.DrawingArea()
    chart_area.set_size_request(-1, 180)
    chart_area.get_style_context().add_class("chart-area")
    chart.attach(chart_area)
    page.pack_start(chart_area, True, True, 0)

    # ── action bar ───────────────────────────────────────────────────────
    action_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    action_bar.set_halign(Gtk.Align.CENTER)
    page.pack_start(action_bar, False, False, 0)

    btn_auto = Gtk.Button(label="All Auto")
    btn_auto.get_style_context().add_class("suggested-action")
    btn_max = Gtk.Button(label="All Max")
    btn_off = Gtk.Button(label="All Off")
    btn_emergency = Gtk.Button(label="EMERGENCY OFF")
    btn_emergency.get_style_context().add_class("btn-emergency")

    action_bar.pack_start(btn_auto, False, False, 0)
    action_bar.pack_start(btn_max, False, False, 0)
    action_bar.pack_start(btn_off, False, False, 0)
    action_bar.pack_start(Gtk.Label(), True, True, 0)  # spacer
    action_bar.pack_start(btn_emergency, False, False, 0)

    # Store references for external access
    page._fc_card_box = card_box
    page._fc_chart = chart
    page._fc_fan_vizs = []
    page._fc_fan_cards = []
    page._fc_fan_indices = []
    page._fc_selected_idx = 0

    def _on_auto(*_a: Any) -> None:
        if on_fan_action:
            on_fan_action("all_auto", 0)

    def _on_max(*_a: Any) -> None:
        if on_fan_action:
            on_fan_action("all_max", 0)

    def _on_off(*_a: Any) -> None:
        if on_fan_action:
            on_fan_action("all_off", 0)

    def _on_emergency(*_a: Any) -> None:
        if on_fan_action:
            on_fan_action("emergency", 0)

    btn_auto.connect("clicked", _on_auto)
    btn_max.connect("clicked", _on_max)
    btn_off.connect("clicked", _on_off)
    btn_emergency.connect("clicked", _on_emergency)

    return page


def create_fan_card(
    fan_index: int,
    label: str,
    on_action: Callable[..., None] | None = None,
) -> tuple[Any, FanViz]:
    """Create a single fan card widget with embedded FanViz."""
    gi, Gtk = _require_gtk()

    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    card.get_style_context().add_class("fan-card")
    card.set_size_request(220, -1)

    # Fan visualization
    fan_area = Gtk.DrawingArea()
    fan_area.set_size_request(200, 200)
    viz = FanViz()
    viz.attach(fan_area)
    card.pack_start(fan_area, False, False, 0)

    # Label
    lbl = Gtk.Label(label=label)
    lbl.get_style_context().add_class("fan-label")
    card.pack_start(lbl, False, False, 0)

    # Control buttons
    btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    btn_row.set_halign(Gtk.Align.CENTER)

    btn_off = Gtk.Button(label="Off")
    btn_off.set_size_request(55, -1)
    btn_max = Gtk.Button(label="Max")
    btn_max.set_size_request(55, -1)
    btn_auto = Gtk.Button(label="Auto")
    btn_auto.set_size_request(55, -1)
    btn_auto.get_style_context().add_class("suggested-action")

    btn_row.pack_start(btn_off, False, False, 0)
    btn_row.pack_start(btn_max, False, False, 0)
    btn_row.pack_start(btn_auto, False, False, 0)
    card.pack_start(btn_row, False, False, 0)

    # Level buttons (discrete EC levels)
    lvl_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    lvl_row.set_halign(Gtk.Align.CENTER)
    for lvl in range(3):
        lvl_names = {0: "L0", 1: "L1", 2: "L2"}
        btn = Gtk.Button(label=lvl_names[lvl])
        btn.set_size_request(35, -1)
        btn.set_name(f"fan{fan_index}_level_{lvl}")
        if on_action:
            btn.connect("clicked", lambda _b, lv=lvl, fi=fan_index: on_action("level", fi, lv))
        lvl_row.pack_start(btn, False, False, 0)
    card.pack_start(lvl_row, False, False, 0)

    # Wire button callbacks
    if on_action:
        btn_off.connect("clicked", lambda _b, fi=fan_index: on_action("off", fi))
        btn_max.connect("clicked", lambda _b, fi=fan_index: on_action("max", fi))
        btn_auto.connect("clicked", lambda _b, fi=fan_index: on_action("auto", fi))

    card._fc_viz = viz
    card._fc_label_widget = lbl
    card._fc_fan_index = fan_index
    return card, viz


def update_fan_card(card: Any, rpm: int, pwm: int, pwm_enable: int, pwm_max: int = 255) -> None:
    """Update a fan card's display state."""
    viz = card._fc_viz
    mode_map = {0: "OFF", 1: "MANUAL", 2: "AUTO"}
    mode = mode_map.get(pwm_enable, "AUTO")
    viz.update(rpm=rpm, mode=mode, pwm=pwm, pwm_max=pwm_max)

    # Update card CSS class only when state changes to avoid style churn.
    state_key = (pwm_enable, rpm == 0 and pwm == 0)
    if getattr(card, "_fc_state_key", None) == state_key:
        return
    card._fc_state_key = state_key

    ctx = card.get_style_context()
    ctx.remove_class("fan-card-active")
    ctx.remove_class("fan-card-off")
    ctx.remove_class("fan-card-manual")
    if pwm_enable == 0 or rpm == 0 and pwm == 0:
        ctx.add_class("fan-card-off")
    elif pwm_enable == 2:
        ctx.add_class("fan-card-active")
    elif pwm_enable == 1:
        ctx.add_class("fan-card-manual")


def update_chart(chart: TimeSeriesChart, fans: list[Any], timestamp: float | None = None) -> None:
    """Feed fan RPM data into the chart."""
    chart.add_points([(i, float(fan.rpm)) for i, fan in enumerate(fans)], timestamp=timestamp)


def _require_gtk() -> tuple[Any, Any]:
    from fan_control.gui import require_gtk
    return require_gtk()
