"""GTK loading for fanviz.

fanviz draws onto a Cairo context it is handed, so it needs GTK3 bindings
but nothing else from the host application. Keeping the loader here rather
than importing one from an application package is what lets fanviz be
installed and used on its own.

The GTK stack is an APT package (python3-gi, gir1.2-gtk-3.0), not a pip
install. See the ``gui`` extra in pyproject.toml.
"""

from __future__ import annotations

from typing import Any


class GuiUnavailableError(RuntimeError):
    """Raised when PyGObject / GTK cannot be loaded."""


def require_gtk() -> tuple[Any, Any]:
    """Load Gtk 3.0; return ``(gi, Gtk)``."""
    try:
        import gi
    except ImportError as exc:
        raise GuiUnavailableError(
            "PyGObject (gi) not available. Install python3-gi and use "
            "system Python or a venv created with --system-site-packages."
        ) from exc
    try:
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
    except (ValueError, ImportError) as exc:
        raise GuiUnavailableError("GTK 3 bindings missing. Install gir1.2-gtk-3.0.") from exc
    return gi, Gtk
