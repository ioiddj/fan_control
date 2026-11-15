"""Run blocking work off the GTK main thread."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def run_async(
    work: Callable[[], T],
    on_success: Callable[[T], None],
    on_error: Callable[[BaseException], None] | None = None,
) -> None:
    """Execute ``work`` in a daemon thread; deliver results via ``GLib.idle_add``."""
    from fan_control.gui.runtime import ensure_gtk3

    _Gtk, _Gdk, GLib, _Gio = ensure_gtk3()

    def worker() -> None:
        try:
            result = work()
        except BaseException as exc:  # noqa: BLE001 — surface to UI
            err = on_error
            error = exc

            def _fail() -> bool:
                if err is not None:
                    err(error)
                return False

            GLib.idle_add(_fail)
            return

        def _ok() -> bool:
            on_success(result)
            return False

        GLib.idle_add(_ok)

    threading.Thread(target=worker, daemon=True).start()
