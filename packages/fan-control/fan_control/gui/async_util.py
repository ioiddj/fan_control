"""Run blocking work off the GTK main thread."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from typing import Any, TypeVar

T = TypeVar("T")

_LOG = logging.getLogger(__name__)


class DaemonExecutor:
    """One serial daemon worker with non-blocking, idempotent shutdown."""

    def __init__(self, thread_name: str = "fan-gui-bg") -> None:
        self._queue: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._lock = threading.Lock()
        self._closed = False
        self._started = False
        self._thread = threading.Thread(
            target=self._worker,
            name=thread_name,
            daemon=True,
        )

    def _worker(self) -> None:
        while True:
            work = self._queue.get()
            if work is None:
                return
            try:
                work()
            except Exception:
                _LOG.exception("background GUI job failed")
            finally:
                self._queue.task_done()

    def submit(self, work: Callable[[], None]) -> bool:
        with self._lock:
            if self._closed:
                return False
            if not self._started:
                self._thread.start()
                self._started = True
            self._queue.put(work)
            return True

    def is_closed(self) -> bool:
        with self._lock:
            return self._closed

    def shutdown(self, wait: bool = False, cancel_futures: bool = True) -> None:
        """Stop accepting work; a blocked running job cannot hold process exit."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if cancel_futures:
                while True:
                    try:
                        self._queue.get_nowait()
                    except queue.Empty:
                        break
                    else:
                        self._queue.task_done()
            self._queue.put(None)
        if wait and self._started:
            self._thread.join()


_POOL: DaemonExecutor | None = None
_POOL_LOCK = threading.Lock()


def _pool() -> DaemonExecutor:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = DaemonExecutor()
        return _POOL


def shutdown_async() -> None:
    """Stop the shared GUI worker without blocking the GTK thread."""
    global _POOL
    with _POOL_LOCK:
        pool = _POOL
        _POOL = None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


def run_idle_once(callback: Callable[..., Any], *args: Any) -> int:
    """Schedule a GTK idle callback that is guaranteed to run at most once.

    ``GLib.idle_add`` repeats while its callback returns a truthy value. A
    one-shot wrapper must therefore discard the callback's return value rather
    than forwarding it; this prevents a recurring timer callback accidentally
    becoming a free-running idle loop.
    """
    from fan_control.gui.runtime import ensure_gtk3

    _Gtk, _Gdk, GLib, _Gio = ensure_gtk3()

    def once() -> bool:
        callback(*args)
        return False

    return int(GLib.idle_add(once))


def run_async(
    work: Callable[[], T],
    on_success: Callable[[T], None],
    on_error: Callable[[BaseException], None] | None = None,
) -> None:
    """Execute ``work`` on one daemon worker; deliver via one-shot idle callbacks."""
    # Initialize GI/GTK on the caller's thread before the worker uses GLib.
    from fan_control.gui.runtime import ensure_gtk3

    ensure_gtk3()
    pool = _pool()

    def worker() -> None:
        try:
            result = work()
        except BaseException as exc:  # noqa: BLE001 — surface to UI
            if pool.is_closed():
                return
            err = on_error
            error = exc

            def _fail() -> bool:
                if pool.is_closed():
                    return False
                if err is not None:
                    err(error)
                return False

            run_idle_once(_fail)
            return

        if pool.is_closed():
            return

        def _ok() -> bool:
            if pool.is_closed():
                return False
            on_success(result)
            return False

        run_idle_once(_ok)

    pool.submit(worker)
