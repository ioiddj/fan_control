"""GTK shell for the fan control surface: tray icon + control window.

This file is deliberately thin. It renders what `fan_control.surface` returns
and forwards clicks back to it. It holds no policy of its own — no fan maths,
no safety rules, no state list — because the last time a tray owned its own
logic it grew a slider that moved nothing and nobody could tell why.

Threading rule: every hardware read happens on a worker thread. The GTK main
loop only ever receives finished values. A synchronous sysfs or subprocess read
in a tick handler is what makes a panel feel like it is stuttering.

Run:
    python3 -m fan_control.gui.surface
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from fan_control import states, surface  # noqa: E402
from fan_control.states import FanState  # noqa: E402


def _root() -> str:
    return str(Path(__file__).resolve().parent.parent.parent)


#: Fixed argv for the privileged status read. Deliberately not a shell string:
#: nothing here is ever interpolated into a command line.
THERMAL_STATUS_CMD = [
    "sudo", "-n", "env", f"PYTHONPATH={_root()}",
    "/usr/bin/python3", "-m", "fan_control.thermal_guard", "--status",
]
#: The thermal guard status is a privileged subprocess reading slowly-changing
#: values. Polling it on the fan cadence would spawn sudo every two seconds, so
#: it has its own much slower clock and is cached in between.
THERMAL_POLL_SECONDS = 15.0

THERMAL_RESTORE_CMD = [
    "sudo", "-n", "env", f"PYTHONPATH={_root()}",
    "/usr/bin/python3", "-m", "fan_control.thermal_guard", "--restore",
]


def _have_display() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))


class SurfaceApp:
    """Tray icon plus control window, driven by one shared sampler."""

    def __init__(
        self,
        controller: Optional[surface.SurfaceController] = None,
        lock_path: Optional[Path] = None,
    ) -> None:
        self.ctl = controller or surface.SurfaceController()
        # Injectable so a test can take the single-instance lock in a temp dir
        # instead of fighting the running surface for the real one.
        self._lock_path = lock_path
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fan-sample")
        self._window: Optional[Gtk.Window] = None
        self._icon: Any = None
        self._icon_kind = "gtk"
        self._timer: Optional[int] = None
        self._status_labels: dict[str, Gtk.Label] = {}
        self._state_buttons: dict[tuple[int, FanState], Any] = {}
        self._thermal_cache = ""
        self._thermal_at = 0.0
        self._lock: Any = None
        self._busy = threading.Lock()
        self._pending = False

    # ── tray ────────────────────────────────────────────────────────────────

    def _build_icon(self) -> tuple[Any, str]:
        """Return (icon, kind). XApp where available, Gtk.StatusIcon otherwise.

        The two have genuinely different APIs and neither is a superset, so the
        kind is returned and the callers branch on it rather than probing for
        attributes and silently doing nothing when a name is missing.
        """
        try:
            gi.require_version("XApp", "1.0")
            from gi.repository import XApp
            icon = XApp.StatusIcon()
            icon.set_icon_name("fan-control")
            return icon, "xapp"
        except (ImportError, ValueError):
            icon = Gtk.StatusIcon()
            icon.set_from_icon_name("indicator-sensors-fan")
            return icon, "gtk"

    def _set_menu(self, icon: Any, kind: str, menu: Gtk.Menu) -> None:
        if kind == "xapp":
            icon.set_primary_menu(menu)
        else:
            icon.set_menu(menu)

    def _build_menu(self) -> Gtk.Menu:
        menu = Gtk.Menu()
        for item in self.ctl.menu_model():
            if item.kind is surface.ActionKind.PROFILE and not item.enabled:
                continue
            if item.kind is surface.ActionKind.COMMAND and not item.enabled:
                row = Gtk.MenuItem(label=item.label)
                row.set_sensitive(False)
            else:
                label = item.label
                if item.checked:
                    label = "✓ " + label
                row = Gtk.MenuItem(label=label)
            if item.accelerator:
                row.set_tooltip_text(f"{item.label}  ({item.accelerator})")
            row.connect("activate", self._on_activate, item.id)
            menu.append(row)
        menu.show_all()
        return menu

    def _refresh_menu(self) -> None:
        if self._icon is None:
            return
        self._set_menu(self._icon, self._icon_kind, self._build_menu())

    def _set_tooltip(self, text: str) -> None:
        if self._icon is None:
            return
        try:
            self._icon.set_tooltip_text(text)
        except Exception:
            pass

    def _on_activate(self, _widget: Any, item_id: str) -> None:
        try:
            if item_id.startswith("cpu-"):
                self.ctl.set_state(1, FanState(item_id.split("-", 1)[1]))
            elif item_id.startswith("profile-"):
                self.ctl.apply_profile(item_id.split("-", 1)[1])
            elif item_id == "toggle-gpu":
                self.ctl.toggle_gpu()
            elif item_id == "panel":
                self._show_window()
            elif item_id == "help":
                self._open_manual()
            elif item_id == "quit":
                self._quit()
        except surface.SurfaceError as exc:
            self._notify(str(exc))
        self._refresh_menu()

    # ── window ──────────────────────────────────────────────────────────────

    def _show_window(self) -> None:
        if self._window is not None:
            self._window.present()
            return
        win = Gtk.Window(title="Fan Control")
        win.set_default_size(560, 520)
        win.connect("destroy", lambda _w: self._on_window_closed())
        win.connect("key-press-event", self._on_key)
        nb = Gtk.Notebook()
        nb.append_page(self._fans_page(), Gtk.Label(label="Fans"))
        nb.append_page(self._thermal_page(), Gtk.Label(label="Thermal"))
        nb.append_page(self._sensors_page(), Gtk.Label(label="Sensors"))
        nb.append_page(self._help_page(), Gtk.Label(label="Help"))
        win.add(nb)
        win.show_all()
        self._window = win

    def _on_window_closed(self) -> None:
        """Closing the window stops the UI, not the cooling.

        Intent stays on disk and the root daemon keeps holding it, which is the
        only safe meaning of 'close' here: a closed panel must never mean
        stopped fans.
        """
        self._window = None

    def _fans_page(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)

        for index, title in ((1, "Processor Fan (CPU)"), (3, "Video Fan (GPU)")):
            frame = Gtk.Frame(label=title)
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            inner.set_border_width(8)
            readout = Gtk.Label(label="—")
            readout.set_xalign(0)
            inner.pack_start(readout, False, False, 0)
            self._status_labels[f"fan{index}"] = readout

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            # CPU cannot be commanded off (policy refuses it), so it is not
            # offered; the GPU fan is what gets held down.
            choices = surface.CPU_STATES if index == 1 else states.ALL_STATES
            for state in choices:
                btn = Gtk.Button(label=state.label)
                btn.connect("clicked", self._on_state_clicked, index, state)
                self._state_buttons[(index, state)] = btn
                row.pack_start(btn, True, True, 0)
            inner.pack_start(row, False, False, 0)

            if index == 3:
                note = Gtk.Label(
                    label="Off holds this fan at the EC floor (~500-700 rpm). "
                          "It also forces the CPU fan to Full."
                )
                note.set_xalign(0)
                note.set_line_wrap(True)
                inner.pack_start(note, False, False, 0)

            frame.add(inner)
            box.pack_start(frame, False, False, 0)

        box.pack_start(self._profiles_box(), False, False, 0)
        box.pack_start(self._shortcut_hint(), False, False, 0)
        return box

    def _profiles_box(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        label = Gtk.Label(label="Profiles")
        label.set_xalign(0)
        box.pack_start(label, False, False, 0)
        grid = Gtk.Grid(column_spacing=6, row_spacing=4)
        for i, name in enumerate([p.name for p in _profiles()]):
            btn = Gtk.Button(label=name)
            btn.connect("clicked", self._on_profile_clicked, name)
            grid.attach(btn, i % 2, i // 2, 1, 1)
        box.pack_start(grid, False, False, 0)
        return box

    def _shortcut_hint(self) -> Gtk.Label:
        parts = "   ".join(f"{k} = {v}" for k, v in surface.SurfaceController.SHORTCUTS.items())
        lbl = Gtk.Label(label=parts)
        lbl.set_xalign(0)
        lbl.set_line_wrap(True)
        lbl.get_style_context().add_class("dim-label")
        return lbl

    def _on_state_clicked(self, _b: Any, index: int, state: FanState) -> None:
        self._run_action(lambda: self.ctl.set_state(index, state))

    def _on_profile_clicked(self, _b: Any, name: str) -> None:
        self._run_action(lambda: self.ctl.apply_profile(name))

    def _run_action(self, action) -> None:
        def work() -> None:
            try:
                action()
            except surface.SurfaceError as exc:
                GLib.idle_add(self._notify, str(exc))
            GLib.idle_add(self._refresh_menu)
            GLib.idle_add(self._apply_snapshot, self.ctl.snapshot(force=True))
        self._pool.submit(work)

    # ── thermal ─────────────────────────────────────────────────────────────

    def _thermal_page(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)
        readout = Gtk.Label(label="Reading thermal guard…")
        readout.set_xalign(0)
        readout.set_line_wrap(True)
        self._status_labels["thermal"] = readout
        box.pack_start(readout, False, False, 0)

        btn = Gtk.Button(label="Restore full clocks now")
        btn.connect("clicked", self._on_restore_clocks)
        box.pack_start(btn, False, False, 0)

        note = Gtk.Label(
            label="The guard throttles clocks as temperature rises. It runs as "
                  "a separate service and keeps working when this window is closed."
        )
        note.set_xalign(0)
        note.set_line_wrap(True)
        note.get_style_context().add_class("dim-label")
        box.pack_start(note, False, False, 0)
        return box

    def _on_restore_clocks(self, _b: Any) -> None:
        def work() -> None:
            proc = subprocess.run(THERMAL_RESTORE_CMD, capture_output=True,
                                  text=True, timeout=15)
            GLib.idle_add(self._notify,
                          "Clocks restored" if proc.returncode == 0
                          else f"restore failed: {proc.stderr.strip()[:120]}")
        self._pool.submit(work)

    def _thermal_status(self, force: bool = False) -> str:
        """Privileged status read, cached on its own slow clock."""
        if not force and self._thermal_cache and \
                (time.monotonic() - self._thermal_at) < THERMAL_POLL_SECONDS:
            return self._thermal_cache
        self._thermal_at = time.monotonic()
        self._thermal_cache = self._read_thermal_status()
        return self._thermal_cache

    def _read_thermal_status(self) -> str:
        try:
            proc = subprocess.run(THERMAL_STATUS_CMD, capture_output=True,
                                  text=True, timeout=15)
            if proc.returncode != 0:
                return f"thermal guard not reachable (exit {proc.returncode})"
            data = json.loads(proc.stdout)
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            return f"thermal guard status unavailable: {exc}"
        level = data.get("level", "?")
        actions = data.get("actions") or {}
        return (
            f"Level {level}   package {data.get('pkg_c')}°C   gpu {data.get('gpu_c')}°C\n"
            f"CPU max_perf {actions.get('max_perf')}%   turbo off: "
            f"{bool(actions.get('no_turbo'))}   applied ok: {data.get('apply_ok')}"
        )

    # ── sensors ─────────────────────────────────────────────────────────────

    def _sensors_page(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_border_width(12)
        self._sensors_view = Gtk.ScrolledWindow()
        self._sensors_view.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._sensors_list = Gtk.ListBox()
        self._sensors_view.add(self._sensors_list)
        box.pack_start(self._sensors_view, True, True, 0)
        return box

    # ── help ────────────────────────────────────────────────────────────────

    def _help_page(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)
        target = self.ctl.help_target()
        lbl = Gtk.Label(label=f"Offline manual:\n{target}")
        lbl.set_xalign(0)
        lbl.set_line_wrap(True)
        box.pack_start(lbl, False, False, 0)
        btn = Gtk.Button(label="Open the manual")
        btn.connect("clicked", lambda _b: self._open_manual())
        box.pack_start(btn, False, False, 0)
        if not target.exists():
            warn = Gtk.Label(label="The manual has not been installed yet.")
            warn.set_xalign(0)
            warn.get_style_context().add_class("warning")
            box.pack_start(warn, False, False, 0)
        return box

    def _open_manual(self) -> None:
        target = self.ctl.help_target()
        if not target.exists():
            self._notify(f"Manual not installed at {target}")
            return
        webbrowser.open(target.resolve().as_uri())

    # ── the one sampler ─────────────────────────────────────────────────────

    def _tick(self) -> bool:
        if self._pending:
            return True
        self._pending = True

        def work() -> None:
            snap = self.ctl.snapshot(force=True)
            thermal = (self._thermal_status()
                       if self._window is not None else "")
            GLib.idle_add(self._apply_snapshot, snap, thermal)

        self._pool.submit(work)
        return True

    def _apply_snapshot(self, snap: surface.Snapshot, thermal: str = "") -> None:
        self._pending = False
        self._set_tooltip(self.ctl.status_line(snap))
        for index in (1, 3):
            lbl = self._status_labels.get(f"fan{index}")
            fan = snap.fan(index)
            if lbl is not None and fan is not None:
                lo, hi = fan.target_band
                lbl.set_text(
                    f"{fan.display_rpm}   ·   {fan.state_label}\n"
                    f"expected for this state: {lo}-{hi} rpm"
                )
        if thermal and "thermal" in self._status_labels:
            self._status_labels["thermal"].set_text(thermal)
        self._mark_active_states(snap)
        self._fill_sensors(snap)

    def _mark_active_states(self, snap: surface.Snapshot) -> None:
        """Show which state each fan is actually in.

        The tray menu marks this with a tick; the window has to as well, or the
        buttons read as a row of equal options and the operator has to read the
        rpm line to work out what they already chose.
        """
        for (index, state), btn in self._state_buttons.items():
            ctx = btn.get_style_context()
            active = snap.desired.get(index) is state
            if active:
                ctx.add_class("suggested-action")
            else:
                ctx.remove_class("suggested-action")

    def _fill_sensors(self, snap: surface.Snapshot) -> None:
        if not hasattr(self, "_sensors_list"):
            return
        for child in self._sensors_list.get_children():
            self._sensors_list.remove(child)
        for name, value in sorted(snap.temperatures.items()):
            row = Gtk.ListBoxRow()
            row.add(Gtk.Label(label=f"{name:<28} {value:.1f} °C"))
            self._sensors_list.add(row)
        self._sensors_list.show_all()

    # ── lifecycle ───────────────────────────────────────────────────────────

    def _notify(self, message: str) -> bool:
        dialog = Gtk.MessageDialog(
            transient_for=self._window, modal=False,
            message_type=Gtk.MessageType.INFO, buttons=Gtk.ButtonsType.OK,
            text=message,
        )
        dialog.run()
        dialog.destroy()
        return False

    def _on_key(self, _w: Any, event: Any) -> bool:
        key = event.keyval
        name = Gdk.keyval_name(key) if Gdk.keyval_name(key) else ""
        ch = (name or "").lower()
        if ch in "123":
            idx = int(ch) - 1
            choices = surface.CPU_STATES
            if idx < len(choices):
                self._run_action(lambda: self.ctl.set_state(1, choices[idx]))
                return True
        elif ch == "g":
            self._run_action(self.ctl.toggle_gpu)
            return True
        elif ch == "r":
            self._tick()
            return True
        elif ch == "h":
            self._open_manual()
            return True
        elif ch == "q":
            self._quit()
            return True
        return False

    def _quit(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
        self.shutdown()
        Gtk.main_quit()

    def build(self, show_panel: bool = False) -> bool:
        """Construct the tray, menu and timer. Does not enter the main loop.

        Split out from run() so the widget tree can be built and asserted on in
        a test without Gtk.main() blocking. Returns False if GTK or the display
        is unavailable, or another surface holds the lock.
        """
        if not _have_display():
            print("fan-control: no display available; use `fanctl` instead",
                  file=sys.stderr)
            return False
        if not Gtk.init_check(None)[0]:
            print("fan-control: GTK could not open a display", file=sys.stderr)
            return False

        try:
            self._lock = surface.acquire_lock(self._lock_path)
        except surface.AlreadyRunning as exc:
            print(f"fan-control: {exc}", file=sys.stderr)
            return False

        self._icon, self._icon_kind = self._build_icon()
        # Signal support differs between the two backends and neither is
        # guaranteed, so each is attempted independently and a backend that
        # lacks one simply keeps its menu-driven behaviour.
        for signal, handler in (("activate", lambda *_a: self._show_window()),
                                ("popup-menu", lambda *_a: self._show_window())):
            try:
                self._icon.connect(signal, handler)
            except TypeError:
                pass
        self._refresh_menu()

        # One timer drives the tooltip, the window and the menu. Two samplers
        # is how the previous tree ended up with two competing tray processes.
        self._timer = GLib.timeout_add(
            int(surface.SAMPLE_SECONDS * 1000), self._tick
        )
        GLib.idle_add(self._tick)
        if show_panel:
            GLib.idle_add(self._show_window)
        return True

    def run(self, show_panel: bool = False) -> int:
        """Build, then hand control to GTK until Quit."""
        if not self.build(show_panel=show_panel):
            return 1
        Gtk.main()
        return 0

    def shutdown(self) -> None:
        """Stop sampling and release the lock. Safe to call twice."""
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        if self._lock is not None:
            self._lock.close()
            self._lock = None


def _profiles():
    from fan_control import config
    try:
        return config.list_profiles()
    except Exception:
        return []


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        prog="fan-control",
        description="Fan control tray icon and control window.",
    )
    parser.add_argument("--panel", action="store_true",
                        help="open the control window immediately on start")
    args = parser.parse_args(argv)
    return SurfaceApp().run(show_panel=args.panel)


if __name__ == "__main__":
    raise SystemExit(main())
