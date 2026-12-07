"""Unified GTK3 tray/status icon abstraction.

Backends (preferred first): XApp.StatusIcon, AyatanaAppIndicator3.
Deprecated Gtk.StatusIcon is not used.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from fan_control.gui import GuiUnavailableError
from fan_control.gui.runtime import ensure_gtk3, has_ayatana_appindicator, has_xapp


class TrayIcon:
    """Backend-agnostic tray icon wrapper for GTK3 surfaces."""

    def __init__(
        self,
        *,
        icon_name: str = "fan-control",
        icon_id: str = "fan-control",
        on_activate: Callable[[], None] | None = None,
    ) -> None:
        self._Gtk, self._Gdk, self._GLib, self._Gio = ensure_gtk3()
        self._on_activate = on_activate or (lambda: None)
        self._menu: Any = None
        self.backend = "none"
        self._icon: Any = None

        if has_xapp():
            self._init_xapp(icon_name)
        elif has_ayatana_appindicator():
            self._init_ayatana(icon_name, icon_id)
        else:
            raise GuiUnavailableError(
                "No supported GTK3 tray backend found. Install "
                "gir1.2-xapp-1.0 python3-xapp or "
                "gir1.2-ayatanaappindicator3-0.1."
            )

    # ── backends ──────────────────────────────────────────────────────────

    def _init_xapp(self, icon_name: str) -> None:
        from gi.repository import XApp  # type: ignore[import-not-found]

        icon = XApp.StatusIcon()
        try:
            icon.set_icon_name(icon_name)
        except Exception:
            with contextlib.suppress(Exception):
                icon.set_icon_name("indicator-sensors-fan")
        for signal, handler in (
            ("activate", lambda *_a: self._on_activate()),
            ("button-press-event", self._on_xapp_button_press),
            ("popup-menu", self._on_xapp_popup),
        ):
            with contextlib.suppress(TypeError, Exception):
                icon.connect(signal, handler)
        self._icon = icon
        self.backend = "xapp"

    def _init_ayatana(self, icon_name: str, icon_id: str) -> None:
        from gi.repository import AyatanaAppIndicator3  # type: ignore[import-not-found]

        category = getattr(
            AyatanaAppIndicator3.IndicatorCategory,
            "APPLICATION_STATUS",
            0,
        )
        icon = AyatanaAppIndicator3.Indicator.new(icon_id, icon_name, category)
        active = getattr(AyatanaAppIndicator3.IndicatorStatus, "ACTIVE", 1)
        icon.set_status(active)
        with contextlib.suppress(Exception):
            icon.set_title("Fan Control")
        self._icon = icon
        self.backend = "ayatana"

    # ── XApp event handlers ───────────────────────────────────────────────

    def _on_xapp_button_press(self, _icon: Any, event: Any) -> bool:
        try:
            if getattr(event, "button", None) == 1:
                self._on_activate()
                return True
            if getattr(event, "button", None) == 3:
                return self._popup_menu(
                    getattr(event, "button", 3), getattr(event, "time", 0)
                )
        except Exception:
            return False
        return False

    def _on_xapp_popup(self, _icon: Any, button: int = 3, activate_time: int = 0) -> bool:
        return self._popup_menu(button, activate_time)

    def _popup_menu(self, button: int = 3, activate_time: int = 0) -> bool:
        menu = self._menu
        if menu is None:
            return False
        try:
            menu.popup(
                None,
                None,
                None,
                None,
                button,
                activate_time or self._Gtk.get_current_event_time(),
            )
            return True
        except Exception:
            with contextlib.suppress(Exception):
                menu.popup_at_pointer(None)
                return True
        return False

    # ── public API ────────────────────────────────────────────────────────

    def set_tooltip(self, text: str) -> None:
        if self._icon is None:
            return
        with contextlib.suppress(Exception):
            self._icon.set_tooltip_text(text)
        # Ayatana indicators don't have a universal tooltip API; title is close.
        if self.backend == "ayatana":
            with contextlib.suppress(Exception):
                self._icon.set_title(text or "Fan Control")

    def set_label(self, text: str) -> None:
        """Show text next to the tray icon (XApp). No-op where unsupported."""
        if self._icon is None:
            return
        if self.backend == "xapp":
            with contextlib.suppress(Exception):
                self._icon.set_label(text or "")
        elif self.backend == "ayatana":
            # AyatanaAppIndicator3 has set_label on newer versions; best effort.
            with contextlib.suppress(Exception):
                self._icon.set_label(text or "", "")

    def set_menu(self, menu: Any) -> None:
        self._menu = menu
        if self._icon is None:
            return
        if self.backend == "xapp":
            with contextlib.suppress(Exception):
                self._icon.set_secondary_menu(menu)
            # Do not set primary_menu: left click should activate/open GUI.
            with contextlib.suppress(Exception):
                # Some XApp builds still expect a menu property; harmless fallback.
                if hasattr(self._icon, "set_menu"):
                    self._icon.set_menu(menu)
        elif self.backend == "ayatana":
            with contextlib.suppress(Exception):
                menu.show_all()
            with contextlib.suppress(Exception):
                self._icon.set_menu(menu)
