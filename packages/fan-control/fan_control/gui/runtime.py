"""Centralized GTK3 runtime/bootstrap for fan-control GUIs.

All GUI modules should obtain GTK/GDK/GLib/GIO and tray backends from here so
gi.require_version() and backend detection happen in one place.
"""

from __future__ import annotations

from typing import Any

from fan_control.gui import GuiUnavailableError, require_gi

_GTK_READY = False
_GTK: Any = None
_GDK: Any = None
_GLIB: Any = None
_GIO: Any = None


def ensure_gtk3() -> tuple[Any, Any, Any, Any]:
    """Load Gtk/Gdk 3.0 and GLib/GIO; return (Gtk, Gdk, GLib, Gio)."""
    global _GTK_READY, _GTK, _GDK, _GLIB, _GIO
    if _GTK_READY:
        return _GTK, _GDK, _GLIB, _GIO
    gi = require_gi()
    try:
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gio, GLib, Gtk  # type: ignore[import-not-found]
    except (ValueError, ImportError) as exc:
        raise GuiUnavailableError(
            "GTK 3 bindings missing. Install python3-gi gir1.2-gtk-3.0."
        ) from exc
    _GTK, _GDK, _GLIB, _GIO = Gtk, Gdk, GLib, Gio
    _GTK_READY = True
    return _GTK, _GDK, _GLIB, _GIO


def has_ayatana_appindicator() -> bool:
    try:
        gi = require_gi()
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3  # type: ignore[import-not-found]  # noqa: F401

        return True
    except Exception:
        return False


def has_xapp() -> bool:
    try:
        gi = require_gi()
        gi.require_version("XApp", "1.0")
        from gi.repository import XApp  # type: ignore[import-not-found]  # noqa: F401

        return True
    except Exception:
        return False


def tray_backend() -> str:
    """Return preferred tray backend name: xapp, ayatana, or none.

    XApp is preferred when available because it preserves distinct left-click
    (open window) and right-click (menu) behavior on target Cinnamon/Mint
    panels. AyatanaAppIndicator3 is the standard GTK3 StatusNotifier backend.
    Deprecated Gtk.StatusIcon is not used.
    """
    if has_xapp():
        return "xapp"
    if has_ayatana_appindicator():
        return "ayatana"
    return "none"
