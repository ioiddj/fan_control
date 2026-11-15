"""Native GTK3 GUI support for Fan Control.

Central GTK3 bootstrap and tray backend helpers live in ``gui.runtime`` and
``gui.tray_icon``. The target baseline is GTK 3.x with Gdk/GLib/GIO via
PyGObject; tray backends are XApp or AyatanaAppIndicator3 (no deprecated
Gtk.StatusIcon).

Requires system packages (not pip), e.g.:
  python3-gi gir1.2-gtk-3.0
  gir1.2-xapp-1.0 python3-xapp  (optional, Cinnamon/Mint tray UX)
  gir1.2-ayatanaappindicator3-0.1  (optional, StatusNotifier tray backend)
"""

from __future__ import annotations

from typing import Any


class GuiUnavailableError(RuntimeError):
    """Raised when PyGObject / GTK bindings or a required backend are missing."""


def require_gi() -> Any:
    """Import and return ``gi``."""
    try:
        import gi  # type: ignore[import-not-found]
    except ImportError as exc:
        raise GuiUnavailableError(
            "PyGObject (gi) not available. Install python3-gi and use "
            "system Python or a venv created with --system-site-packages."
        ) from exc
    return gi


def has_xapp() -> bool:
    from fan_control.gui.runtime import has_xapp as _has_xapp

    return _has_xapp()


def has_ayatana_appindicator() -> bool:
    from fan_control.gui.runtime import has_ayatana_appindicator as _has

    return _has()


def require_gtk() -> tuple[Any, Any]:
    """Load Gtk 3.0; return ``(gi, Gtk)`` for compatibility."""
    gi = require_gi()
    from fan_control.gui.runtime import ensure_gtk3

    Gtk, _Gdk, _GLib, _Gio = ensure_gtk3()
    return gi, Gtk
