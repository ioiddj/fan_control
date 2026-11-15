"""Keyboard shortcut definitions and help overlay widget."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# ── shortcut registry ────────────────────────────────────────────────────

# (key, modifiers, label, description)
# modifiers: 0 = none, Gdk.ModifierType.CONTROL_MASK, etc.
SHORTCUTS: list[tuple[str, int, str, str]] = [
    ("F1", 0, "F1", "Select fan 1"),
    ("F2", 0, "F2", "Select fan 2"),
    ("F5", 0, "F5", "Force refresh"),
    ("q", 0, "Q", "Selected fan OFF"),
    ("w", 0, "W", "Selected fan MAX"),
    ("e", 0, "E", "Selected fan AUTO"),
    ("r", 0, "R", "All fans AUTO (balanced)"),
    ("t", 0, "T", "Toggle turbo"),
    ("c", 0, "C", "CPU cool mode (50%, turbo off)"),
    ("f", 0, "F", "CPU full speed (100%, turbo on)"),
    ("Escape", 0, "Esc", "Dismiss overlay / restore auto"),
    ("F12", 0, "F12", "Toggle this help"),
]


def bind_accelerators(
    window: Any,
    callbacks: dict[str, Callable[[], None]],
    gi: Any,
    Gtk: Any,
) -> None:
    """Register all keyboard shortcuts on a window via Gtk.AccelGroup."""
    accel = Gtk.AccelGroup()
    window.add_accel_group(accel)

    def _bind(key_name: str, mod: int, action_name: str) -> None:
        cb = callbacks.get(action_name)
        if cb is None:
            return
        keyval, effective_mod = Gtk.accelerator_parse(key_name)
        if keyval == 0:
            return
        effective_mod |= mod
        accel.connect(keyval, effective_mod, Gtk.AccelFlags.VISIBLE, lambda *_: cb())

    _bind("q", 0, "fan_off")
    _bind("w", 0, "fan_max")
    _bind("e", 0, "fan_auto")
    _bind("r", 0, "all_auto")
    _bind("t", 0, "toggle_turbo")
    _bind("c", 0, "cpu_cool")
    _bind("f", 0, "cpu_full")
    _bind("F1", 0, "select_fan_1")
    _bind("F2", 0, "select_fan_2")
    _bind("F5", 0, "refresh")
    _bind("Escape", 0, "dismiss")
    _bind("F12", 0, "help")
    _bind("Escape", 0, "dismiss_help")
    _bind("F12", 0, "toggle_help")


class HelpOverlay:
    """Overlay widget showing keyboard shortcuts (GTK3)."""

    def __init__(self) -> None:
        self._widget: Any = None
        self._window: Any = None

    @property
    def is_visible(self) -> bool:
        return bool(self._widget is not None and self._widget.get_visible())

    def create(self, window: Any) -> Any:
        """Create and return the overlay widget for embedding in a Gtk.Overlay."""
        if self._widget is not None:
            return self._widget
        self._window = window
        from fan_control.gui.runtime import ensure_gtk3

        Gtk, _Gdk, _GLib, _Gio = ensure_gtk3()

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.set_halign(Gtk.Align.CENTER)
        outer.set_valign(Gtk.Align.CENTER)

        frame = Gtk.Frame()
        frame.get_style_context().add_class("help-overlay")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(20)
        box.set_margin_end(20)

        title = Gtk.Label(label="Keyboard Shortcuts")
        title.get_style_context().add_class("help-title")
        box.pack_start(title, False, False, 0)

        grid = Gtk.Grid(column_spacing=16, row_spacing=6)
        for i, (_key, _mod, label, desc) in enumerate(SHORTCUTS):
            key_lbl = Gtk.Label(label=label, xalign=1)
            key_lbl.get_style_context().add_class("help-key")
            desc_lbl = Gtk.Label(label=desc, xalign=0)
            desc_lbl.get_style_context().add_class("help-desc")
            grid.attach(key_lbl, 0, i, 1, 1)
            grid.attach(desc_lbl, 1, i, 1, 1)
        box.pack_start(grid, False, False, 0)

        hint = Gtk.Label(label="Press F12 or Esc to close")
        hint.get_style_context().add_class("dim-label")
        box.pack_start(hint, False, False, 4)

        frame.add(box)
        outer.pack_start(frame, False, False, 0)
        outer.show_all()
        self._widget = outer
        return outer

    def show(self) -> None:
        if self._widget is not None:
            self._widget.show_all()

    def hide(self) -> None:
        if self._widget is not None:
            self._widget.hide()

    def toggle(self, _window: Any = None) -> None:
        if self._widget is None and (_window or self._window) is not None:
            self.create(_window or self._window)
        if self.is_visible:
            self.hide()
        else:
            self.show()
