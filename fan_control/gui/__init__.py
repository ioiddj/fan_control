"""Native GTK3 + XApp GUI for Fan Control (Mint/Cinnamon).

Requires system packages (not pip):
  python3-gi gir1.2-gtk-3.0 gir1.2-xapp-1.0 python3-xapp

Editable GUI dev: recreate the venv with ``--system-site-packages`` so
``import gi`` works, or run entry points with ``/usr/bin/python3`` and
``PYTHONPATH=src``.
"""

from __future__ import annotations

from typing import Any


class GuiUnavailableError(RuntimeError):
    """Raised when PyGObject / GTK / XApp cannot be loaded."""


def require_gi() -> Any:
    """Import and initialize ``gi``; raise :class:`GuiUnavailableError` if missing."""
    try:
        import gi
    except ImportError as exc:
        raise GuiUnavailableError(
            "PyGObject (gi) not available. Install python3-gi and use "
            "system Python or a venv created with --system-site-packages."
        ) from exc
    return gi


def has_xapp() -> bool:
    """Return True if XApp.StatusIcon can be imported."""
    try:
        gi = require_gi()
        gi.require_version("XApp", "1.0")
        from gi.repository import XApp  # noqa: F401

        return True
    except Exception:
        return False


def require_gtk() -> tuple[Any, Any]:
    """Load Gtk 3.0; return ``(gi, Gtk)``."""
    gi = require_gi()
    try:
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
    except (ValueError, ImportError) as exc:
        raise GuiUnavailableError("GTK 3 bindings missing. Install gir1.2-gtk-3.0.") from exc
    return gi, Gtk
