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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from fan_control import states, surface  # noqa: E402
from fan_control.gui import GuiUnavailableError
from fan_control.gui.runtime import ensure_gtk3
from fan_control.gui.tray_icon import TrayIcon
from fan_control.states import FanState  # noqa: E402

Gtk, Gdk, GLib, _Gio = ensure_gtk3()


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
THERMAL_STATE_PATH = Path("/tmp/thermal_guard_state.json")  # noqa: S108 - shared daemon state path (thermal_guard.STATE_PATH)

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
        self._window: Any = None
        self._tray: TrayIcon | None = None
        self._timer: Optional[int] = None
        self._status_labels: dict[str, Any] = {}
        self._state_buttons: dict[tuple[int, Any], Any] = {}
        self._profile_box: Any = None
        self._profile_grid: Any = None
        self._profile_rows: dict[str, Any] = {}
        self._sensor_rows: dict[str, tuple[Any, Any]] = {}
        self._fan_sliders: dict[int, tuple[Any, Any, tuple[FanState, ...]]] = {}
        self._sliders_updating: bool = False
        self._thermal_cache = ""
        self._thermal_at = 0.0
        self._lock: Any = None
        self._busy = threading.Lock()
        self._pending = False
        self._built = False
        self._pool_shutdown = False

    # ── tray ────────────────────────────────────────────────────────────────

    def _build_menu(self) -> Any:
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
        if self._tray is None:
            return
        self._tray.set_menu(self._build_menu())

    def _set_tooltip(self, text: str) -> None:
        if self._tray is None:
            return
        self._tray.set_tooltip(text)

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
        nb.append_page(self._profiles_page(), Gtk.Label(label="Profiles"))
        nb.append_page(self._thermal_page(), Gtk.Label(label="Thermal"))
        nb.append_page(self._sensors_page(), Gtk.Label(label="Sensors"))
        nb.append_page(self._help_page(), Gtk.Label(label="Help"))

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.pack_start(nb, True, True, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        footer.set_border_width(8)
        close_btn = Gtk.Button(label="Close")
        close_btn.connect("clicked", lambda *_: win.destroy())
        save_btn = Gtk.Button(label="Save")
        save_btn.connect("clicked", lambda *_: self._save_current_profile_dialog())
        # Pulled to the right.
        footer.pack_end(close_btn, False, False, 0)
        footer.pack_end(save_btn, False, False, 0)
        root.pack_start(footer, False, False, 0)

        win.add(root)
        win.show_all()
        self._window = win

    def _on_fan_slider(self, _scale: Any, index: int) -> None:
        if self._sliders_updating:
            return
        try:
            scale, adjustment, choices = self._fan_sliders[index]
            selected = int(round(adjustment.get_value()))
            selected = max(0, min(len(choices) - 1, selected))
            state = choices[selected]
        except Exception:
            return
        self._run_action(lambda: self.ctl.set_state(index, state))

    def _refresh_profiles(self, force: bool = False) -> None:
        if self._profile_grid is None:
            return
        try:
            self._refresh_profile_grid()
        except Exception as exc:
            self._notify(f"profile update failed: {exc}")

    def _update_fan_sliders(self, snap: Any) -> None:

        self._sliders_updating = True
        try:
            for index, item in self._fan_sliders.items():
                _scale, adjustment, choices = item
                state = getattr(snap, "desired", {}).get(index)
                if state in choices:
                    adjustment.set_value(float(choices.index(state)))
        finally:
            self._sliders_updating = False

    def _create_profile_dialog(self, name: str | None = None) -> None:
        self._profile_editor(profile_name=name, current=False)

    def _save_current_profile_dialog(self) -> None:
        self._profile_editor(current=True)

    def _profile_editor(self, profile_name: str | None = None,
                        current: bool = False) -> None:
        from fan_control.gui import require_gtk
        gi, Gtk = require_gtk()
        import fan_control.config as config
        profile = (config.load_profile(profile_name)
                   if profile_name is not None else None)
        desired = self.ctl.snapshot().desired
        default_fans: dict[int, int] = {idx: item.duty for idx, item in desired.items()}
        if current and (profile is None or profile.name == profile_name):
            _ = default_fans if desired else default_fans

        dialog = Gtk.Dialog(title=("Edit Profile" if profile_name else "New Profile"),
                            modal=True)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                           Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
        content = dialog.get_content_area()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.set_border_width(12)
        content.add(outer)

        def row(label, widget):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            box.pack_start(Gtk.Label(label=label, xalign=0), False, False, 0)
            box.pack_start(widget, True, True, 0)
            outer.pack_start(box, False, False, 0)

        name_entry = Gtk.Entry()
        initial_name = (profile.name if profile is not None
                        else ("Current" if current else "Custom"))
        name_entry.set_text(initial_name)
        row("Name", name_entry)

        desc_entry = Gtk.Entry()
        if profile is not None:
            desc_entry.set_text(profile.description or "")
        row("Description", desc_entry)

        CPU_STATES = surface.CPU_STATES
        fan_choices = {
            1: CPU_STATES,
            3: states.ALL_STATES,
        }
        fan_state = {
            idx: (states.state_for_duty(profile.fans.get(idx, -1))
                  if profile is not None else desired.get(idx))
            for idx in (1, 3)
        }
        fan_scales: dict[int, Any] = {}
        for idx in (1, 3):
            adj = Gtk.Adjustment(value=0, lower=0,
                                 upper=max(1, len(fan_choices[idx]) - 1),
                                 step_increment=1, page_increment=1, page_size=0)
            scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL,
                              adjustment=adj)
            scale.set_digits(0)
            for i, state in enumerate(fan_choices[idx]):
                scale.add_mark(i, Gtk.PositionType.BOTTOM, state.label)
            initial = fan_choices[idx]
            if fan_state.get(idx) in initial:
                adj.set_value(float(initial.index(fan_state.get(idx, surface.FanState.AUTO))))
            else:
                adj.set_value(float(len(initial) - 1))
            fan_scales[idx] = scale
            row(f"Fan {idx}", scale)

        cpu_cap_adj = Gtk.Adjustment(value=100, lower=0, upper=100,
                                     step_increment=1, page_increment=10, page_size=0)
        cpu_spin = Gtk.SpinButton(adjustment=cpu_cap_adj, climb_rate=1,
                                  digits=0)
        use_cpu = Gtk.CheckButton(label="Manage CPU max perf %")
        use_cpu.set_active(profile is not None
                           and profile.cpu_max_perf_pct is not None)
        if profile is not None and profile.cpu_max_perf_pct is not None:
            cpu_cap_adj.set_value(float(profile.cpu_max_perf_pct))
        # The above expression is deliberately simple to the UI layer: pack CPU
        # cap as a plain spin button plus a check button.
        cpu_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        cpu_box.pack_start(use_cpu, False, False, 0)
        cpu_box.pack_start(cpu_spin, False, False, 0)
        row("CPU max perf %", cpu_box)

        turbo_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        turbo_check = Gtk.CheckButton(label="Disable turbo")
        turbo_check.set_active(bool(profile is not None and profile.cpu_no_turbo))
        turbo_box.pack_start(turbo_check, False, False, 0)
        row("Turbo", turbo_box)

        gpu_power_adj = Gtk.Adjustment(value=0, lower=0, upper=360,
                                       step_increment=1, page_increment=10,
                                       page_size=0)
        gpu_spin = Gtk.SpinButton(adjustment=gpu_power_adj, climb_rate=1,
                                  digits=0)
        use_gpu = Gtk.CheckButton(label="GPU power cap")
        use_gpu.set_active(profile is not None and profile.gpu_power_cap_w is not None)
        if profile is not None and profile.gpu_power_cap_w is not None:
            gpu_power_adj.set_value(float(profile.gpu_power_cap_w))
        gpu_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        gpu_box.pack_start(use_gpu, False, False, 0)
        gpu_box.pack_start(gpu_spin, False, False, 0)
        row("GPU power", gpu_box)

        content.show_all()
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            name = name_entry.get_text().strip()
            if name:
                fans = {}
                for idx, scale in fan_scales.items():
                    state = fan_choices[idx][int(round(scale.get_value()))]
                    fans[idx] = states.FanState(state).duty
                admin = (int(cpu_spin.get_value()) if use_cpu.get_active() else None)
                governor = (bool(turbo_check.get_active())
                            if turbo_check.get_active() else None)
                gpu_cap = (int(gpu_spin.get_value()) if use_gpu.get_active()
                           else None)
                if gpu_cap == 0:
                    gpu_cap = None
                try:
                    if profile is None:
                        self.ctl.create_profile(
                            name, fans=fans, description=desc_entry.get_text().strip(),
                            cpu_max_perf_pct=admin, cpu_no_turbo=governor,
                            gpu_power_cap_w=gpu_cap)
                    else:
                        self.ctl.update_profile(
                            name if name == profile.name else profile.name,
                            new_name=None if name == profile.name else name,
                            fans=fans, description=desc_entry.get_text().strip(),
                            cpu_max_perf_pct=admin,
                            cpu_no_turbo=governor, gpu_power_cap_w=gpu_cap)
                    self._refresh_profiles()
                except Exception as exc:
                    self._notify(str(exc))
        dialog.destroy()

    def _rename_profile_dialog(self, name: str) -> None:
        from fan_control.gui import require_gtk
        gi, Gtk = require_gtk()
        dialog = Gtk.Dialog(title="Rename Profile", modal=True)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                           Gtk.STOCK_OK, Gtk.ResponseType.OK)
        entry = Gtk.Entry()
        entry.set_text(name)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)
        box.pack_start(Gtk.Label(label="New name", xalign=0), False, False, 0)
        box.pack_start(entry, False, False, 0)
        dialog.get_content_area().add(box)
        dialog.get_content_area().show_all()
        resp = dialog.run()
        new_name = entry.get_text().strip()
        dialog.destroy()
        if resp == Gtk.ResponseType.OK and new_name and new_name != name:
            try:
                self.ctl.rename_profile(name, new_name)
                self._refresh_profiles()
            except Exception as exc:
                self._notify(str(exc))

    def _delete_profile_name(self, name: str) -> None:
        from fan_control.gui import require_gtk
        gi, Gtk = require_gtk()
        dialog = Gtk.MessageDialog(
            transient_for=self._window, modal=True,
            message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.OK_CANCEL,
            text=f"Delete profile {name!r}?")
        ok = dialog.run() == Gtk.ResponseType.OK
        dialog.destroy()
        if not ok:
            return
        ok = self.ctl.delete_profile(name)
        if not ok:
            self._notify("Profile could not be deleted")
        self._refresh_profiles()

    def _on_window_closed(self) -> None:
        """Closing the window stops the UI, not the cooling.

        Intent stays on disk and the root daemon keeps holding it, which is the
        only safe meaning of 'close' here: a closed panel must never mean
        stopped fans.
        """
        self._window = None
        # Widgets are destroyed with the window; drop stale references so a
        # reopened window rebuilds its sensor rows cleanly.
        self._sensors_list = None
        self._sensor_rows.clear()

    def _fans_page(self) -> Any:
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

            slider_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            slider_box.pack_start(
                Gtk.Label(label="Slider", xalign=0), False, False, 0)
            adjustment = Gtk.Adjustment(
                value=0, lower=0, upper=max(1, len(choices) - 1),
                step_increment=1, page_increment=1, page_size=0)
            scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL,
                              adjustment=adjustment)
            scale.set_digits(0)
            scale.set_draw_value(True)
            scale.set_size_request(220, -1)
            scale.set_can_focus(True)
            for i, state in enumerate(choices):
                scale.add_mark(i, Gtk.PositionType.BOTTOM, state.label)
            self._fan_sliders[index] = (scale, adjustment, choices)
            scale.connect("value-changed", self._on_fan_slider, index)
            slider_box.pack_start(scale, True, True, 0)
            inner.pack_start(slider_box, False, False, 0)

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

        box.pack_start(self._shortcut_hint(), False, False, 0)
        return box

    def _profiles_page(self) -> Any:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_border_width(12)
        outer.pack_start(self._profiles_box(), True, True, 0)
        scroll.add(outer)
        return scroll

    def _profiles_box(self) -> Any:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._profile_box = box

        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        label = Gtk.Label(label="Fan profiles")
        label.set_xalign(0)
        title_row.pack_start(label, True, True, 0)

        self._profile_search = Gtk.SearchEntry()
        self._profile_search.set_size_request(180, -1)
        self._profile_search.connect("search-changed",
                                     lambda _e: self._refresh_profiles())
        title_row.pack_start(self._profile_search, False, False, 0)

        create_btn = Gtk.Button(label="Create")
        create_btn.connect("clicked", lambda _b: self._create_profile_dialog())
        title_row.pack_start(create_btn, False, False, 0)

        save_btn = Gtk.Button(label="Save Current")
        save_btn.connect("clicked", lambda _b: self._save_current_profile_dialog())
        title_row.pack_start(save_btn, False, False, 0)

        refresh_btn = Gtk.Button(label="Refresh")
        refresh_btn.connect("clicked",
                            lambda _b: self._refresh_profiles(force=True))
        title_row.pack_start(refresh_btn, False, False, 0)
        box.pack_start(title_row, False, False, 0)

        self._profile_grid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                     spacing=4)
        box.pack_start(self._profile_grid, True, True, 0)
        self._refresh_profile_grid()
        box.show_all()
        return box

    def _refresh_profile_grid(self, profiles: list[Any] | None = None) -> None:
        if self._profile_grid is None:
            return
        for child in self._profile_grid.get_children():
            self._profile_grid.remove(child)
        self._profile_rows.clear()

        needle = ""
        if getattr(self, "_profile_search", None) is not None:
            needle = self._profile_search.get_text().strip().lower()
        try:
            if profiles is None:
                profiles = _profiles()
        except Exception:
            profiles = []
        for profile in sorted(profiles, key=lambda p: (p.builtin, p.name)):
            if needle and needle not in profile.name.lower():
                continue
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            row.set_border_width(4)
            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            name_lbl = Gtk.Label(label=profile.name, xalign=0)
            name_lbl.set_markup(
                f'<span weight="bold">{profile.name.replace("&", "&amp;")}</span>')
            info.pack_start(name_lbl, False, False, 0)
            if profile.description:
                desc = Gtk.Label(label=profile.description, xalign=0)
                desc.get_style_context().add_class("dim-label")
                info.pack_start(desc, False, False, 0)
            fan_text = " · ".join(
                f"{value if value < 0 else (value * 100 // 255)}% "
                f"{'(auto)' if value < 0 else ''}".strip()
                for idx, value in sorted(profile.fans.items())
            )
            fan_lbl = Gtk.Label(label=fan_text, xalign=0)
            fan_lbl.get_style_context().add_class("dim-label")
            info.pack_start(fan_lbl, False, False, 0)
            row.pack_start(info, True, True, 0)

            apply_btn = Gtk.Button(label="Apply")
            apply_btn.connect("clicked", self._on_profile_clicked, profile.name)
            row.pack_start(apply_btn, False, False, 0)

            edit_btn = Gtk.Button(label="Edit")
            edit_btn.connect(
                "clicked", lambda _b, n=profile.name: self._create_profile_dialog(n))
            row.pack_start(edit_btn, False, False, 0)

            dup_btn = Gtk.Button(label="Rename...")
            dup_btn.connect("clicked", lambda _b, n=profile.name:
                            self._rename_profile_dialog(n))
            row.pack_start(dup_btn, False, False, 0)

            del_btn = Gtk.Button(label="Delete")
            if profile.builtin:
                del_btn.set_sensitive(False)
            del_btn.connect("clicked",
                            lambda _b, n=profile.name: self._delete_profile_name(n))
            row.pack_start(del_btn, False, False, 0)

            self._profile_rows[profile.name] = row
            self._profiles_box_attach_to_actual_list_row = None
            self._profile_grid.pack_start(row, False, False, 0)
        if not self._profile_grid.get_children():
            empty = Gtk.Label(label="No profiles")
            empty.get_style_context().add_class("dim-label")
            self._profile_grid.pack_start(empty, False, False, 0)
        self._profile_grid.show_all()

    def _shortcut_hint(self) -> Any:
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

    def _thermal_page(self) -> Any:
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
            if not THERMAL_STATE_PATH.exists():
                return "thermal guard not running"
            data = json.loads(THERMAL_STATE_PATH.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            return f"thermal guard status unavailable: {exc}"
        level = data.get("level", "?")
        actions = data.get("actions") or {}
        return (
            f"Level {level}   package {data.get('pkg_c')}°C   gpu {data.get('gpu_c')}°C\n"
            f"CPU max_perf {actions.get('max_perf')}%   turbo off: "
            f"{bool(actions.get('no_turbo'))}   applied ok: {data.get('apply_ok')}"
        )

    # ── sensors ─────────────────────────────────────────────────────────────

    def _sensors_page(self) -> Any:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_border_width(12)
        self._sensor_rows.clear()
        self._sensors_view = Gtk.ScrolledWindow()
        self._sensors_view.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._sensors_list = Gtk.ListBox()
        self._sensors_view.add(self._sensors_list)
        box.pack_start(self._sensors_view, True, True, 0)
        return box

    # ── help ────────────────────────────────────────────────────────────────

    def _help_page(self) -> Any:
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
        uri = target.resolve().as_uri()
        try:
            Gtk.show_uri_on_window(self._window, uri, Gdk.CURRENT_TIME)
        except Exception as exc:
            self._notify(f"Could not open manual: {exc}")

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
        self._update_fan_sliders(snap)
        self._update_profile_sliders_from_snapshot = self._update_fan_sliders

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
        sensors_list = getattr(self, "_sensors_list", None)
        if sensors_list is None:
            return
        temps = snap.temperatures
        seen = set()
        for name, value in sorted(temps.items()):
            seen.add(name)
            text = f"{name:<28} {value:.1f} °C"
            existing = self._sensor_rows.get(name)
            if existing is not None:
                _row, label = existing
                label.set_text(text)
                continue
            row = Gtk.ListBoxRow()
            label = Gtk.Label(label=text)
            row.add(label)
            sensors_list.add(row)
            self._sensor_rows[name] = (row, label)
        for name in list(self._sensor_rows):
            if name in seen:
                continue
            row, _label = self._sensor_rows.pop(name)
            sensors_list.remove(row)
        sensors_list.show_all()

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
        self.shutdown()
        Gtk.main_quit()

    def build(self, show_panel: bool = False) -> bool:
        """Construct the tray, menu and timer. Does not enter the main loop.

        Split out from run() so the widget tree can be built and asserted on in
        a test without Gtk.main() blocking. Returns False if GTK or the display
        is unavailable, or another surface holds the lock.
        """
        if self._built:
            if show_panel:
                GLib.idle_add(self._show_window)
            return True
        if Gtk is None:
            print("fan-control: GTK 3 is unavailable; install python3-gi gir1.2-gtk-3.0",
                  file=sys.stderr)
            return False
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

        try:
            self._tray = TrayIcon(on_activate=self._show_window)
        except GuiUnavailableError as exc:
            print(f"fan-control: {exc}", file=sys.stderr)
            return False
        self._refresh_menu()

        # One timer drives the tooltip, the window and the menu. Two samplers
        # is how the previous tree ended up with two competing tray processes.
        self._timer = GLib.timeout_add(
            int(surface.SAMPLE_SECONDS * 1000), self._tick
        )
        GLib.idle_add(self._tick)
        self._built = True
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
        """Stop sampling, background work, and release the lock. Safe to call twice."""
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        if not self._pool_shutdown:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool_shutdown = True
        if self._lock is not None:
            self._lock.close()
            self._lock = None
        self._built = False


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
