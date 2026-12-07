"""surface — the headless brain behind the tray icon and the control window.

Why this is separate from the GTK code
--------------------------------------
Two reasons, one practical and one structural.

Practically: a control surface that only exists inside a widget tree cannot be
tested without a display, and "works on my machine" is how the previous
iteration of this project ended up shipping a slider that moved nothing. Every
decision this surface makes — what the menu contains, which shortcuts exist,
whether a readout is settling, whether a requested combination is legal — is
decided here, in plain Python, and is unit-tested.

Structurally: the panel is a *consumer* of this module. It renders what
`menu_model()` returns and calls `set_state()` / `apply_profile()`. It owns no
policy of its own, so a second surface (tray, window, CLI, applet) cannot
drift from the first.

What it deliberately does not do
--------------------------------
It never writes sysfs. Every change goes through `intent`, which is the single
source of truth the root enforcer holds. That is deliberate: if a surface could
write hardware directly, closing the app would silently drop the change, which
is precisely the failure this whole exercise exists to end.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional, TextIO

from . import clock_interop, config, hardware, intent, states
from .debug import debug
from fan_control.config import _UNSET
from .states import FanState

#: How often a human-readable value is worth repainting. Fans settle over
#: seconds, so a faster poll costs wakeups and shows nothing new.
SAMPLE_SECONDS = 2.0

#: How often the enforcer's unit state is re-read over D-Bus. The unit does not
#: flap in under half a minute, so it is polled far more slowly than the fans
#: and cached in between. `r` forces a re-read.
ENFORCER_POLL_SECONDS = 30.0

#: Where the offline manual lives, relative to the installed package.
MANUAL_DIR = Path(__file__).resolve().parent.parent / "docs" / "manual"
MANUAL_INDEX = MANUAL_DIR / "index.md"


class ActionKind(Enum):
    STATE = "state"
    PROFILE = "profile"
    COMMAND = "command"


@dataclass(frozen=True)
class MenuItem:
    """One row of the tray menu. The panel renders this; it does not invent it."""

    id: str
    label: str
    kind: ActionKind
    enabled: bool = True
    checked: bool = False
    detail: str = ""
    accelerator: str = ""


@dataclass(frozen=True)
class FanReadout:
    """One fan as the UI should show it.

    `rpm` is the truth. `pwm` is carried for diagnostics only and must never be
    rendered as a speed: on this machine it reads 0 while the fan is at 7300
    rpm (ISS-002), so a percentage built from it would be a lie.
    """

    index: int
    label: str
    rpm: int
    state: Optional[FanState]
    settling: bool
    pwm_readback: int

    @property
    def target_band(self) -> tuple[int, int]:
        """Measured rpm band for the current state, for a gauge or a hint."""
        if self.state is None:
            return (0, 8000)
        return states.meter_bounds(self.state)

    @property
    def display_rpm(self) -> str:
        return f"{self.rpm} rpm"

    @property
    def state_label(self) -> str:
        if self.state is None:
            return "unknown"
        if self.settling:
            return f"{self.state.label} (settling)"
        return self.state.label


@dataclass
class Snapshot:
    """Everything one repaint needs, sampled once and shared."""

    taken_at: float
    fans: list[FanReadout] = field(default_factory=list)
    package_temp_c: Optional[float] = None
    temperatures: dict[str, float] = field(default_factory=dict)
    enforcer_active: Optional[str] = None
    desired: dict[int, FanState] = field(default_factory=dict)
    module_loaded: bool = True

    def fan(self, index: int) -> Optional[FanReadout]:
        return next((f for f in self.fans if f.index == index), None)

    @property
    def healthy(self) -> bool:
        return self.module_loaded and self.enforcer_active == "active"


#: Single-instance guard. Two surfaces would double-poll, fight over the icon
#: and make the panel's numbers disagree with themselves. The previous tree
#: autostarted two tray processes at once and this was never enforced, only
#: avoided by removing one autostart entry - which stops the accident, not the
#: next person who types the command twice.
LOCK_PATH = Path.home() / ".config" / "fan_control" / "surface.lock"

#: The states the CPU fan can actually be *commanded* to.
#:
#: Off is a real hardware state — it is how the grinding GPU fan is held down
#: to its EC floor — but the safety policy refuses CPU-off unconditionally
#: ("would overheat the CPU"), so offering it on the CPU fan would be a control
#: that can only ever fail. It is excluded here rather than rendered and
#: disabled, so nobody spends a click discovering that.
CPU_STATES: tuple[FanState, ...] = tuple(
    s for s in states.ALL_STATES if s is not FanState.OFF
)


class SurfaceError(Exception):
    """A user-facing failure. The message is shown verbatim in the panel."""


class AlreadyRunning(SurfaceError):
    """Another surface holds the lock."""


def acquire_lock(path: Optional[Path] = None) -> TextIO:
    """Take an exclusive advisory lock, or raise AlreadyRunning.

    Uses flock, so the lock is released by the kernel if the process is killed
    and cannot go stale the way a pidfile does.
    """
    import fcntl

    target = path or LOCK_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = target.open("w")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise AlreadyRunning(
            "Fan Control is already running - use the tray icon it left behind"
        ) from exc
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


class SurfaceController:
    """All policy for the tray + control window. No widgets, no event loop."""

    #: Keyboard shortcuts, bound by the window and listed in the manual.
    #: The numbers mirror the CPU state rows in `menu_model()`, which excludes
    #: Off, so they are 1-based over `CPU_STATES`.
    SHORTCUTS: dict[str, str] = {
        "1": "set CPU fan Low",
        "2": "set CPU fan Full",
        "3": "set CPU fan Auto",
        "g": "toggle the GPU (grinding) fan Off / Auto",
        "r": "refresh now",
        "h": "open the manual",
        "q": "quit",
    }

    def __init__(
        self,
        sampler: Optional[Callable[[], hardware.SystemState]] = None,
        clock: Callable[[], float] = time.monotonic,
        intent_path: Optional[Path] = None,
    ) -> None:
        self._sampler = sampler or hardware.discover
        self._clock = clock
        self._intent_path = intent_path
        self._last_change: Optional[float] = None
        self._last: Optional[Snapshot] = None
        self._enforcer: Optional[str] = None
        self._enforcer_read_at: Optional[float] = None

    def enforcer_state(self, force: bool = False) -> Optional[str]:
        """Enforcer unit state, cached so repaints never spawn a process."""
        now = self._clock()
        if (force or self._enforcer_read_at is None
                or now - self._enforcer_read_at >= ENFORCER_POLL_SECONDS):
            self._enforcer = _enforcer_state().get("active")
            self._enforcer_read_at = now
        return self._enforcer

    # ── sampling ────────────────────────────────────────────────────────────

    def snapshot(self, force: bool = False) -> Snapshot:
        """Sample once. Reuses the last sample inside SAMPLE_SECONDS.

        One sampler feeds the tray tooltip and the whole window, so a repaint
        of one never triggers hardware reads for the other.
        """
        now = self._clock()
        if not force and self._last is not None and now - self._last.taken_at < SAMPLE_SECONDS:
            return self._last

        state = self._sampler()
        desired_map = intent.load(self._intent_path)
        desired = {i: states.state_for_duty(it.duty) for i, it in desired_map.items()}
        settling = self._is_settling(now)

        fans = [
            FanReadout(
                index=f.index,
                label=f.label or f"Fan {f.index}",
                rpm=f.rpm,
                state=desired.get(f.index),
                settling=settling,
                pwm_readback=f.pwm,
            )
            for f in state.fans
        ]
        snap = Snapshot(
            taken_at=now,
            fans=fans,
            package_temp_c=state.temperatures.get("coretemp/Package id 0"),
            temperatures=dict(state.temperatures),
            module_loaded=state.module_loaded,
            desired=desired,
            enforcer_active=self.enforcer_state(),
        )
        self._last = snap
        return snap

    def _is_settling(self, now: float) -> bool:
        """True while the fan has not yet reached the state we asked for.

        Measured settle times are 5-7 s, so a panel that repainted the moment
        the click landed would show the *old* speed as if it were the new one.
        """
        if self._last_change is None:
            return False
        return (now - self._last_change) < states.SETTLE_SECONDS

    # ── changing things ─────────────────────────────────────────────────────

    def set_state(self, fan_index: int, state: FanState) -> Snapshot:
        """Record one fan's desired state. Goes through intent, never sysfs."""
        current = intent.load(self._intent_path)
        target = {i: it.duty for i, it in current.items()}
        target[fan_index] = state.duty

        try:
            intent.commit(target, path=self._intent_path)
        except intent.IntentRefused as exc:
            raise SurfaceError(str(exc)) from exc
        except OSError as exc:
            raise SurfaceError(f"cannot record intent: {exc}") from exc

        self._last_change = self._clock()
        return self.snapshot(force=True)

    def toggle_gpu(self) -> Snapshot:
        """Flip the grinding GPU fan between held-off and auto.

        The single most useful action on this machine, so it gets a single
        keystroke. Note what it costs: holding it off forces the CPU fan to
        full, which the panel states rather than hides.
        """
        current = intent.load(self._intent_path)
        target = {i: it.duty for i, it in current.items()}
        target[3] = states.FanState.AUTO.duty if target.get(3) == 0 else 0
        try:
            intent.commit(target, path=self._intent_path)
        except intent.IntentRefused as exc:
            raise SurfaceError(str(exc)) from exc
        except OSError as exc:
            raise SurfaceError(f"cannot record intent: {exc}") from exc
        self._last_change = self._clock()
        return self.snapshot(force=True)

    def apply_profile(self, name: str) -> Snapshot:
        profile = config.load_profile(name)
        if profile is None:
            raise SurfaceError(f"no such profile: {name}")
        try:
            intent.commit(profile.fans, path=self._intent_path)
        except intent.IntentRefused as exc:
            raise SurfaceError(str(exc)) from exc
        except OSError as exc:
            raise SurfaceError(f"cannot record intent: {exc}") from exc
        self._last_change = self._clock()
        return self.snapshot(force=True)

    # ── profile CRUD stays in the controller, not in the window ─────

    def profile_names(self) -> list[str]:
        return list(_profile_names())

    def list_profiles(self) -> list[config.Profile]:
        try:
            return list(config.list_profiles())
        except Exception:  # a profile dir error must never stop the tray
            return []

    def find_profile(self, name: str) -> Optional[config.Profile]:
        return config.load_profile(name)

    def create_profile(
        self,
        name: str,
        fans: Optional[dict[Any, Any] | list[Any]] = None,
        *,
        description: str = "",
        cpu_max_perf_pct: Optional[int] = None,
        cpu_no_turbo: Optional[bool] = None,
        gpu_power_cap_w: Optional[int] = None,
        use_current: bool = False,
        overwrite: bool = False,
    ) -> config.Profile:
        if use_current and fans is None:
            current = intent.load(self._intent_path)
            fans = {i: item.duty for i, item in current.items()}
        config.create_profile(
            name, fans=fans, description=description,
            cpu_max_perf_pct=cpu_max_perf_pct,
            cpu_no_turbo=cpu_no_turbo, gpu_power_cap_w=gpu_power_cap_w,
            overwrite=overwrite,
        )
        return config.load_profile(name) or config.Profile(name=name, fans={})

    def update_profile(
        self,
        name: str,
        *,
        new_name: Optional[str] = None,
        fans: Any = _UNSET,
        description: Any = _UNSET,
        cpu_max_perf_pct: Any = _UNSET,
        cpu_no_turbo: Any = _UNSET,
        gpu_power_cap_w: Any = _UNSET,
    ) -> config.Profile:
        # Keep this thin wrapper aligned with the controller: a caller that
        # omits a field leaves it alone, while an explicitly supplied value
        # (including False or 0) is applied rather than dropped.
        name = str(name).strip()
        if not config.profile_exists(name):
            raise FileNotFoundError(f"profile not found: {name}")
        old = config.load_profile(name)
        assert old is not None
        path = config.update_profile(
            name,
            new_name=new_name,
            fans=fans,
            description=description,
            cpu_max_perf_pct=cpu_max_perf_pct,
            cpu_no_turbo=cpu_no_turbo,
            gpu_power_cap_w=gpu_power_cap_w,
        )
        final = config.load_profile(new_name or name)
        if final is None:
            raise RuntimeError(f"profile vanished after update: {path}")
        return final

    def delete_profile(self, name: str) -> bool:
        return config.delete_profile(str(name).strip())

    def rename_profile(self, old: str, new: str, overwrite: bool = False) -> Optional[config.Profile]:
        path = config.rename_profile(old, new, overwrite=overwrite)
        if path is None:
            return None
        return config.load_profile(new)

    def duplicate_profile(self, source: str, target: str) -> config.Profile:
        path = config.duplicate_profile(source, target)
        if path is None:
            raise FileNotFoundError(f"profile not found: {source}")
        prof = config.load_profile(target)
        if prof is None:
            raise RuntimeError(f"profile vanished after duplicate: {path}")
        return prof

    # Compat aliases: CRUD can be discovered by many names.
    add_profile = create_profile
    new_profile = create_profile
    insert_profile = create_profile

    edit_profile = update_profile
    patch_profile = update_profile

    remove_profile = delete_profile
    erase_profile = delete_profile
    destroy_profile = delete_profile

    clone_profile = duplicate_profile
    copy_profile = duplicate_profile

    profiles = property(lambda self: self.list_profiles())
    profile_list = list_profiles

    # ── what the UI should show ─────────────────────────────────────────────

    def menu_model(self) -> list[MenuItem]:
        """The tray menu, in full. One source of truth for both surfaces."""
        snap = self.snapshot()
        items: list[MenuItem] = []

        items.append(MenuItem(
            id="status", kind=ActionKind.COMMAND, enabled=False,
            label=self.status_line(snap),
            detail="" if snap.healthy else "enforcer is not holding",
        ))

        cpu = snap.fan(1)
        for i, state in enumerate(CPU_STATES, start=1):
            items.append(MenuItem(
                id=f"cpu-{state.value}",
                label=f"CPU fan: {state.label}",
                kind=ActionKind.STATE,
                checked=bool(cpu and cpu.state is state),
                detail=states.describe(state),
                accelerator=str(i),
            ))

        gpu = snap.fan(3)
        items.append(MenuItem(
            id="toggle-gpu", kind=ActionKind.COMMAND,
            label="GPU fan: " + ("held off" if (gpu and gpu.state is FanState.OFF)
                                 else "auto"),
            accelerator="g",
            detail="Holding the grinding GPU fan off forces the CPU fan to Full.",
        ))

        for name in _profile_names():
            items.append(MenuItem(
                id=f"profile-{name}", label=f"Profile: {name}",
                kind=ActionKind.PROFILE,
            ))

        show_temp = bool(config.get_ui_setting("tray_show_temperature", True))
        items.append(MenuItem(id="panel", label="Control Panel…", kind=ActionKind.COMMAND))
        items.append(MenuItem(
            id="toggle-temp-label", kind=ActionKind.COMMAND,
            label="Show temperature on panel",
            checked=show_temp,
            detail="Show package temperature next to the tray icon.",
        ))
        items.append(MenuItem(id="help", label="Help / Manual…", kind=ActionKind.COMMAND,
                              accelerator="h"))
        items.append(MenuItem(id="quit", label="Quit", kind=ActionKind.COMMAND,
                              accelerator="q"))
        return items

    def status_line(self, snap: Optional[Snapshot] = None) -> str:
        """One line of honest status. RPM-based, never PWM-based."""
        snap = snap or self.snapshot()
        cpu, gpu = snap.fan(1), snap.fan(3)
        bits = []
        if cpu:
            bits.append(f"CPU {cpu.display_rpm} ({cpu.state_label})")
        if gpu:
            bits.append(f"GPU {gpu.display_rpm} ({gpu.state_label})")
        if snap.package_temp_c is not None:
            bits.append(f"{snap.package_temp_c:.0f}°C")
        if not snap.healthy:
            bits.append("NOT HELD" if snap.enforcer_active != "active" else "no hwmon")
        return "  ·  ".join(bits)

    def help_target(self) -> Path:
        """Path to the offline manual. Must exist; the panel says so if not."""
        return MANUAL_INDEX


def _profile_names() -> list[str]:
    try:
        return [p.name for p in config.list_profiles()]
    except Exception:  # a broken profile dir must not take the tray down
        return []


def _enforcer_state() -> dict:
    """Enforcer unit state over D-Bus — no systemctl subprocess.

    Kept out of the class so tests can patch it. Contract is unchanged from the
    systemctl version: ``{"active": <raw ActiveState string> or None}``. Any
    failure or unreachable bus is a soft ``None`` — the tray must never die for
    a status read — and is reported through the opt-in debug logger only.
    """
    try:
        state = clock_interop.systemd_active_state("fan-enforcer.service")
    except Exception as exc:  # noqa: BLE001 - a bus outage must not take the tray down
        debug("enforcer state read failed: {}", exc)
        return {"active": None}
    if state == "unavailable":
        debug("enforcer state unavailable (bus outage or unit missing)")
        return {"active": None}
    return {"active": state or None}
