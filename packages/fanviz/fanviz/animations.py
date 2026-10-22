"""Global animation engine — single 30fps timer drives all widgets."""

from __future__ import annotations

import math
import weakref
from typing import Protocol


class Animatable(Protocol):
    """Any widget that needs animation ticks."""

    def on_animation_tick(self, frame: int, dt: float) -> None: ...


class AnimationEngine:
    """Single timer shared by all widgets. Avoids per-widget GLib timers."""

    FPS = 30
    TICK_MS = 1000 // FPS  # 33ms

    def __init__(self) -> None:
        self._widgets: list[weakref.ref[Animatable]] = []
        self._tid: int = 0
        self._frame: int = 0
        self._alive: bool = False

    def register(self, widget: Animatable) -> None:
        self._widgets.append(weakref.ref(widget))
        self._start()

    def unregister(self, widget: Animatable) -> None:
        self._widgets = [w for w in self._widgets if w() is not None and w() is not widget]

    def _start(self) -> None:
        if self._alive:
            return
        from gi.repository import GLib
        self._tid = GLib.timeout_add(self.TICK_MS, self._tick)
        self._alive = True

    def _tick(self) -> bool:
        if not self._alive:
            self._tid = 0
            return False

        self._frame += 1
        dt = self.TICK_MS / 1000.0

        # Drive all registered widgets
        alive_refs: list[weakref.ref[Animatable]] = []
        for ref in self._widgets:
            widget = ref()
            if widget is not None:
                widget.on_animation_tick(self._frame, dt)
                alive_refs.append(ref)
        self._widgets = alive_refs

        if not self._widgets:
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
