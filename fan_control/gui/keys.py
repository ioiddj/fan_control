"""Keyboard shortcut definitions and help overlay widget."""

from __future__ import annotations

from typing import Any, Callable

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
    """Register all keyboard shortcuts on a window via Gtk.AccelGroup.

    ``callbacks`` maps action names (e.g. "fan1_off", "quit") to callables.
    """
    accel = Gtk.AccelGroup()
    window.add_accel_group(accel)
    Gdk = gi.require_version("Gdk", "3.0") or __import__("gi.repository", fromlist=["Gdk"]).Gdk
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk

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
    _bind("F12", 0, "toggle_help")
    _bind("Escape", 0, "dismiss_help")


# ── help overlay ─────────────────────────────────────────────────────────

class HelpOverlay:
    """Semi-transparent full-window overlay showing keyboard shortcuts."""

    def __init__(self) -> None:
        self._visible = False
        self._overlay: Any = None
        self._window: Any = None

    def create(self, window: Any) -> Any:
        """Build the overlay widget (hidden by default)."""
        from fan_control.gui.colors import HEX
        self._window = window

        gi, Gtk = _require_gtk()
        gi.require_version("Gdk", "3.0")

        overlay = Gtk.EventBox()
        overlay.get_style_context().add_class("help-overlay")
        overlay.connect("key-press-event", self._on_key)
        overlay.set_can_focus(True)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        vbox.set_halign(Gtk.Align.CENTER)
        vbox.set_valign(Gtk.Align.CENTER)

        # Title
        title = Gtk.Label()
        title.set_markup(
            '<span font="monospace 18" weight="bold" foreground="#00ffff">'
            "FAN CTRL — Keyboard Shortcuts</span>"
        )
        vbox.pack_start(title, False, False, 8)

        # Shortcut grid
        grid = Gtk.Grid()
        grid.set_column_spacing(20)
        grid.set_row_spacing(6)
        grid.set_halign(Gtk.Align.CENTER)

        for i, (key, _mod, label, desc) in enumerate(SHORTCUTS):
            key_label = Gtk.Label()
            key_label.set_halign(Gtk.Align.END)
            key_label.get_style_context().add_class("help-key")
            key_label.set_markup(
                f'<span font="monospace 13" weight="bold" foreground="#ff9900">'
                f"{label}</span>"
            )
            grid.attach(key_label, 0, i, 1, 1)

            desc_label = Gtk.Label(label=desc, xalign=0)
            desc_label.get_style_context().add_class("help-desc")
            desc_label.set_markup(
                f'<span font="sans 12" foreground="#e0e0e0">{desc}</span>'
            )
            grid.attach(desc_label, 1, i, 1, 1)

        vbox.pack_start(grid, False, False, 0)

        # Dismiss hint
        hint = Gtk.Label()
        hint.set_markup(
            '<span font="sans 11" foreground="#858392">'
            "Press Escape, F12, or any key to dismiss</span>"
        )
        vbox.pack_start(hint, False, False, 8)

        overlay.add(vbox)
        overlay.show_all()
        overlay.set_visible(False)
        self._overlay = overlay
        return overlay

    def toggle(self) -> None:
        if self._visible:
            self.hide()
        else:
            self.show()

    def show(self) -> None:
        if self._overlay is not None:
            self._visible = True
            self._overlay.set_visible(True)
            self._overlay.grab_focus()

    def hide(self) -> None:
        if self._overlay is not None:
            self._visible = False
            self._overlay.set_visible(False)

    def _on_key(self, _widget: Any, event: Any) -> bool:
        self.hide()
        return True

    @property
    def is_visible(self) -> bool:
        return self._visible


def _require_gtk() -> tuple[Any, Any]:
    from fan_control.gui import require_gtk
    return require_gtk()
