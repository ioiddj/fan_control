"""Global animation engine — one shared, self-stopping timer drives all widgets."""

from __future__ import annotations

import math
import weakref
from typing import Protocol


class Animatable(Protocol):
    """Any widget that needs animation ticks."""

    def on_animation_tick(self, frame: int, dt: float) -> None: ...


class AnimationEngine:
    """Single timer shared by all widgets. Avoids per-widget GLib timers.

    CPU budget: this timer drives decorative artwork only, so it must never
    run while nothing is visible or nothing is changing. A spinning fan is
    redrawn at ``FPS`` frames/second while its tab is mapped; the timer stops
    itself as soon as every widget reports ``needs_animation() == False`` and
    is restarted by a widget's ``update()``/``attach()`` when it becomes
    visible again. Twelve frames per second is enough for a ~200px decorative
    fan: 40% fewer redraws than the previous 20fps cap and 60% fewer than the
    original 30fps loop.
    """

    FPS = 12
    TICK_MS = 1000 // FPS  # 83ms

    def __init__(self) -> None:
        self._widgets: list[weakref.ref[Animatable]] = []
        self._tid: int = 0
        self._frame: int = 0
        self._alive: bool = False

    def register(self, widget: Animatable) -> None:
        self._widgets.append(weakref.ref(widget))
        self.ensure_running()

    def unregister(self, widget: Animatable) -> None:
        self._widgets = [w for w in self._widgets if w() is not None and w() is not widget]

    def ensure_running(self) -> None:
        if self._alive:
            return
        if not self._widgets:
            return
        from gi.repository import GLib
        self._tid = GLib.timeout_add(self.TICK_MS, self._tick)
        self._alive = True

    def _widget_needs_animation(self, widget: Animatable) -> bool:
        fn = getattr(widget, "needs_animation", None)
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return True
        return True

    def _tick(self) -> bool:
        # Self-stopping tail: a widget that becomes hidden (unmapped) is only
        # discovered here, when the already-scheduled GLib callback fires. That
        # one wakeup is inherent to a self-stopping timer — GLib sources cannot
        # be cancelled retroactively, and the widget's `unmap` signal is not a
        # reliable hook here (it does not fire for a Gtk.Stack page change).
        # The wakeup is harmless: on_animation_tick() checks get_mapped() and
        # issues no queue_draw(), so there is no rendering cost, and the source
        # is removed at the end of this call. Do not "optimise" it away by
        # stopping other widgets' animation on unmap — that would couple the
        # shared engine to GTK navigation and break multi-widget cases.
        if not self._alive:
            self._tid = 0
            return False

        self._frame += 1
        dt = self.TICK_MS / 1000.0

        # Drive all registered widgets
        alive_refs: list[weakref.ref[Animatable]] = []
        needs_more = False
        for ref in self._widgets:
            widget = ref()
            if widget is not None:
                try:
                    widget.on_animation_tick(self._frame, dt)
                except Exception:
                    pass
                alive_refs.append(ref)
                if self._widget_needs_animation(widget):
                    needs_more = True
        self._widgets = alive_refs

        if not self._widgets or not needs_more:
            self._alive = False
            self._tid = 0
            return False

        return True

    def stop(self) -> None:
        self._alive = False
        if self._tid:
            from gi.repository import GLib
            GLib.source_remove(self._tid)
            self._tid = 0

    @property
    def frame(self) -> int:
        return self._frame

    @property
    def is_running(self) -> bool:
        return self._alive


# Easing functions for animations

def ease_in_out(t: float) -> float:
    """Smooth ease-in-out curve (0–1 → 0–1)."""
    return t * t * (3.0 - 2.0 * t)


def ease_out(t: float) -> float:
    return 1.0 - (1.0 - t) * (1.0 - t)


def ease_in(t: float) -> float:
    return t * t


def linear(t: float) -> float:
    return t


def oscillate(frame: int, period: float = 30.0) -> float:
    """Sinusoidal oscillation 0–1–0 over `period` frames."""
    return (math.sin(frame / period * 2.0 * math.pi) + 1.0) / 2.0


def sawtooth(frame: int, period: float = 30.0) -> float:
    """Sawtooth wave 0–1 repeating every `period` frames."""
    return (frame % period) / period
