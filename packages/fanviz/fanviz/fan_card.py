"""FanCard — composed component: fan widget + metrics + info text."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from fanviz.fan_widget import FanWidget, FanProps
from fanviz.metrics import MetricBadge, MetricPosition
from fanviz.info_text import InfoText, InfoPosition
from fanviz.sizes import get_diameter, get_spacing
from fanviz.selection import SelectionMode


@dataclass
class FanCardConfig:
    """Configuration for a complete fan card."""
    fan: FanProps = field(default_factory=FanProps)
    metrics: list[MetricBadge] = field(default_factory=list)
    info_texts: list[InfoText] = field(default_factory=list)
    show_controls: bool = False
    on_click: Callable[[int], None] | None = None
    on_hover: Callable[[int, bool], None] | None = None


class FanCard:
    """Composed fan card: visualization + metrics + info text.

    Creates and manages a Gtk.Box containing:
    - FanWidget (center, takes most space)
    - MetricBadge at configured positions (drawn on same Cairo surface)
    - InfoText at cardinal positions (drawn on same Cairo surface)
    """

    def __init__(self, config: FanCardConfig | None = None) -> None:
        self.config = config or FanCardConfig()
        self._fan_widget: FanWidget | None = None
        self._gtk_widget: Any = None

    def build(self) -> Any:
        """Build the GTK widget tree."""
        from fanviz.gtk import require_gtk
        gi, Gtk = require_gtk()

        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        container.get_style_context().add_class("fanviz-card")

        # Fan drawing area
        diameter = get_diameter(self.config.fan.size)
        fan_area = Gtk.DrawingArea()
        fan_area.set_size_request(diameter + 40, diameter + 40)
        fan_area.connect("draw", self._on_draw)

        self._fan_widget = FanWidget(self.config.fan)
        self._fan_widget.attach(fan_area)

        container.pack_start(fan_area, True, True, 0)

        # Optional control buttons
        if self.config.show_controls:
            btn_row = self._build_controls(Gtk)
            container.pack_start(btn_row, False, False, 0)

        self._gtk_widget = container
        return container

    def _build_controls(self, Gtk: Any) -> Any:
        spacing = get_spacing(self.config.fan.size)
        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing // 2)
        btn_row.set_halign(Gtk.Align.CENTER)

        for label, action in [("Off", "off"), ("Max", "max"), ("Auto", "auto")]:
            btn = Gtk.Button(label=label)
            btn.set_size_request(55, -1)
            if action == "auto":
                btn.get_style_context().add_class("suggested-action")
            if self.config.on_click is not None:
                btn.connect("clicked", lambda _b, a=action: self._on_control(a))
            btn_row.pack_start(btn, False, False, 0)

        return btn_row

    def _on_control(self, action: str) -> None:
        if self.config.on_click is not None:
            self.config.on_click(0)  # fan_index passed externally

    def _on_draw(self, widget: Any, cr: Any) -> bool:
        alloc = widget.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        cx, cy = w / 2.0, h / 2.0
        fan_r = get_diameter(self.config.fan.size) / 2.0

        # Draw info texts (behind fan)
        for info in self.config.info_texts:
            info.size = self.config.fan.size
            info.render(cr, cx, cy, fan_r)

        # Draw metrics (on top of fan)
        for metric in self.config.metrics:
            metric.size = self.config.fan.size
            metric.render(cr, cx, cy, fan_r)

        return False

    def update(self, **kwargs: object) -> None:
        """Update fan props. Delegates to FanWidget."""
        if self._fan_widget:
            self._fan_widget.update(**kwargs)

    def set_selected(self, selected: bool, mode: SelectionMode | None = None) -> None:
        if self._fan_widget:
            self._fan_widget.props.selected = selected
            if mode is not None:
                self._fan_widget.props.selection = mode

    def set_metric(self, position: MetricPosition, value: float, label: str = "") -> None:
        """Update or add a metric at a given position."""
        for m in self.config.metrics:
            if m.position == position:
                m.value = value
                if label:
                    m.label = label
                return
        self.config.metrics.append(MetricBadge(
            value=value, label=label, position=position,
            size=self.config.fan.size,
        ))

    def set_info(self, position: InfoPosition, text: str) -> None:
        """Update or add info text at a given position."""
        for i in self.config.info_texts:
            if i.position == position:
                i.text = text
                return
        self.config.info_texts.append(InfoText(
            text=text, position=position, size=self.config.fan.size,
        ))

    def destroy(self) -> None:
        if self._fan_widget:
            self._fan_widget.destroy()
