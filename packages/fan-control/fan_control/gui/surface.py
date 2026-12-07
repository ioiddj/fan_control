"""GTK shell for the fan control surface: tray icon + control window.

This file is deliberately thin. It renders what `fan_control.surface` returns
and forwards clicks back to it. It holds no policy of its own — no fan maths,
no safety rules, no state list — because the last time a tray owned its own
logic it grew a slider that moved nothing and nobody could tell why.

Threading rule: every hardware read happens on a worker thread. The GTK main
loop only ever receives finished values. A synchronous sysfs or D-Bus read in
a tick handler is what makes a panel feel like it is stuttering.

Run:
    python3 -m fan_control.gui.surface
"""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from fan_control import clock_client, config, states, surface  # noqa: E402
from fan_control.gui import GuiUnavailableError
from fan_control.gui import thermal_page
from fan_control.gui.async_util import DaemonExecutor, run_idle_once
from fan_control.gui.runtime import ensure_gtk3
from fan_control.gui.thermal_page import ThermalView
from fan_control.gui.tray_icon import TrayIcon
from fan_control.states import FanState  # noqa: E402

Gtk, Gdk, GLib, _Gio = ensure_gtk3()


#: Thermal state now comes from the privileged D-Bus service via clock_client,
#: not a sudo subprocess. The guard's own state file is read directly for detail
#: (a file read, no elevated process) on the fast clock; the D-Bus surface list,
#: history and the event-log tail ride the slow one.
THERMAL_POLL_SECONDS = 15.0
#: UI display settings change rarely; read them in the sampler, not every repaint.
UI_SETTINGS_POLL_SECONDS = 5.0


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
        self._pool = DaemonExecutor(thread_name="fan-sample")
        self._window: Any = None
        self._tray: TrayIcon | None = None
        self._menu: Any = None
        self._menu_rows: dict[str, Any] = {}
        self._menu_signature: tuple[str, ...] | None = None
        self._timer: Optional[int] = None
        self._status_labels: dict[str, Any] = {}
        self._state_buttons: dict[tuple[int, Any], Any] = {}
        self._profile_box: Any = None
        self._profile_grid: Any = None
        self._profile_rows: dict[str, Any] = {}
        self._sensor_rows: dict[str, tuple[Any, Any]] = {}
        self._fan_sliders: dict[int, tuple[Any, Any, tuple[FanState, ...]]] = {}
        self._sliders_updating: bool = False
        self._thermal_cache: ThermalView | None = None
        self._thermal_at = 0.0
        #: Set by a control action so the next sample re-reads the D-Bus
        #: surface list instead of showing the pre-click value for 15 s.
        self._thermal_refresh = False
        self._thermal_page_obj: thermal_page.ThermalPage | None = None
        self._ui_settings_cache: dict[str, Any] = {}
        self._ui_settings_at = 0.0
        self._lock: Any = None
        self._busy = threading.Lock()
        self._idle_sources: set[int] = set()
        self._pending = False
        self._sampling = False
        self._built = False
        self._pool_shutdown = False

    # ── tray ────────────────────────────────────────────────────────────────

    def _schedule_idle(self, callback: Any, *args: Any) -> int:
        """Track one-shot UI work so shutdown can cancel queued callbacks."""
        holder: dict[str, int] = {}

        def once() -> bool:
            with self._busy:
                source = holder.get("id")
                if source is not None:
                    self._idle_sources.discard(source)
                shutting_down = self._pool_shutdown
            if shutting_down:
                return False
            callback(*args)
            return False

        with self._busy:
            if self._pool_shutdown:
                return 0
            source = run_idle_once(once)
            holder["id"] = source
            self._idle_sources.add(source)
            return source

    @staticmethod
    def _menu_item_label(item: surface.MenuItem) -> str:
        return "✓ " + item.label if item.checked else item.label

    def _new_menu(self, model: list[surface.MenuItem]) -> Any:
        menu = Gtk.Menu()
        self._menu_rows = {}
        for item in model:
            if item.kind is surface.ActionKind.PROFILE and not item.enabled:
                continue
            row = Gtk.MenuItem(label=self._menu_item_label(item))
            row.set_sensitive(item.enabled)
            if item.accelerator:
                row.set_tooltip_text(f"{item.label}  ({item.accelerator})")
            row.connect("activate", self._on_activate, item.id)
            row._fc_menu_item = (
                item.label, item.enabled, item.checked, item.accelerator,
            )
            menu.append(row)
            self._menu_rows[item.id] = row
        menu.show_all()
        menu.connect("show", lambda *_: self._refresh_menu())
        self._menu_signature = tuple(self._menu_rows)
        return menu

    def _build_menu(self) -> Any:
        """Build once, then update row text/state in place.

        Replacing the Gtk.Menu after every fan action destroys every row and
        forces the panel backend to rebuild its menu proxy. RPM and checkmark
        changes are just label updates on the existing rows.
        """
        model = self.ctl.menu_model()
        visible_ids = tuple(
            item.id for item in model
            if not (item.kind is surface.ActionKind.PROFILE and not item.enabled)
        )
        if self._menu is None or visible_ids != self._menu_signature:
            self._menu = self._new_menu(model)
            return self._menu

        by_id = {item.id: item for item in model}
        for item_id, row in self._menu_rows.items():
            item = by_id[item_id]
            rendered = (item.label, item.enabled, item.checked, item.accelerator)
            if getattr(row, "_fc_menu_item", None) == rendered:
                continue
            row.get_child().set_label(self._menu_item_label(item))
            row.set_sensitive(item.enabled)
            tooltip = f"{item.label}  ({item.accelerator})" if item.accelerator else None
            row.set_tooltip_text(tooltip)
            row._fc_menu_item = rendered
        return self._menu

    def _refresh_menu(self) -> None:
        if self._tray is None or self._pool_shutdown:
            return
        menu = self._build_menu()
        if self._tray._menu is not menu:
            self._tray.set_menu(menu)

    def _set_tooltip(self, text: str) -> None:
        if self._tray is None:
            return
        if getattr(self, "_last_tooltip", None) == text:
            return
        self._tray.set_tooltip(text)
        self._last_tooltip = text

    def _read_ui_settings(self, force: bool = False) -> dict[str, Any]:
        """Cache display settings on a slow clock; never parse JSON per repaint."""
        now = time.monotonic()
        if (force or not self._ui_settings_cache
                or now - self._ui_settings_at >= UI_SETTINGS_POLL_SECONDS):
            self._ui_settings_cache = config.load_ui_settings()
            self._ui_settings_at = now
        return self._ui_settings_cache

    def _tray_temperature_label(self, snap: surface.Snapshot) -> str:
        from fan_control.label_format import format_tray_temperature

        settings = self._read_ui_settings()
        return format_tray_temperature(
            snap.package_temp_c,
            show=bool(settings.get("tray_show_temperature", True)),
            unit=str(settings.get("tray_temperature_unit", "c")),
        )

    def _apply_tray_label(self, snap: surface.Snapshot) -> None:
        if self._tray is None:
            return
        text = self._tray_temperature_label(snap)
        if getattr(self, "_last_tray_label", None) == text:
            return
        self._tray.set_label(text)
        self._last_tray_label = text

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
            elif item_id == "toggle-temp-label":
                current = bool(config.get_ui_setting("tray_show_temperature", True))
                config.set_ui_setting("tray_show_temperature", not current)
                self._read_ui_settings(force=True)
                self._apply_tray_label(self.ctl.snapshot())
            elif item_id == "help":
                self._open_manual()
            elif item_id == "quit":
                self._quit()
        except surface.SurfaceError as exc:
            self._notify(str(exc))
        if item_id not in {"panel", "help", "quit"}:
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
                    value = float(choices.index(state))
                    if abs(adjustment.get_value() - value) > 1e-6:
                        adjustment.set_value(value)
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
                self._schedule_idle(self._notify, str(exc))
            snap = self.ctl.snapshot(force=True)
            settings = self._read_ui_settings()
            thermal = self._thermal_view()
            self._schedule_idle(self._refresh_menu)
            self._schedule_idle(self._apply_snapshot, snap, thermal, settings)
        self._pool.submit(work)

    # ── thermal ─────────────────────────────────────────────────────────────

    def _thermal_page(self) -> Any:
        page = thermal_page.ThermalPage(
            on_guard_toggle=self._on_guard_toggle,
            on_restore_clocks=self._on_restore_clocks,
            on_undo=self._on_undo_clock,
            on_manual_set=self._on_manual_set,
        )
        self._thermal_page_obj = page
        return page.build()

    # ── thermal controls ────────────────────────────────────────────────────

    def _thermal_action(self, run: Any, describe: Any) -> None:
        """Run one privileged clock action and report it on the tab itself.

        The result lands in the tab's inline status line rather than a modal
        ``Gtk.MessageDialog``: ``dialog.run()`` blocks the main loop until
        someone clicks it, which is exactly wrong for a control surface that
        keeps receiving samples, and it cannot be asserted on in a test.

        ``describe`` turns the service's reply into ``(message, ok)``.
        """
        page = self._thermal_page_obj

        def work() -> None:
            error = False
            try:
                msg, ok = describe(run())
                error = not ok
            except clock_client.ClockServiceUnavailable as exc:
                msg, error = f"clock service unavailable: {exc}", True
            except (OSError, ValueError) as exc:
                msg, error = str(exc), True
            # Re-read on the next sample so the panel shows what was actually
            # written instead of the value it held before the click.
            self._thermal_refresh = True
            if page is not None:
                self._schedule_idle(page.set_feedback, str(msg)[:240], error)

        self._pool.submit(work)

    @staticmethod
    def _set_result(result: Any, success: str) -> tuple[str, bool]:
        """``(message, ok)`` for one reply from the clock service."""
        if isinstance(result, dict):
            if result.get("ok"):
                return success, True
            return str(result.get("error") or result) or success, False
        if isinstance(result, list):
            failed = [r for r in result if isinstance(r, dict) and not r.get("ok")]
            if not failed:
                return success, True
            return f"failed: {str(failed[0])[:160]}", False
        return success, True

    def _on_guard_toggle(self) -> None:
        page = self._thermal_page_obj
        # The button is a service switch: take its target from the service's
        # reported state, which is also what the button's label follows.
        enabled = (
            page.view.surface_value("guard.service") == "enabled"
            if page is not None else False
        )
        target = "disabled" if enabled else "enabled"
        verb = "stopped" if enabled else "started"

        self._thermal_action(
            lambda: clock_client.set_surface("guard.service", target),
            lambda result: self._set_result(
                result,
                f"thermal-guard.service {verb} — it will stay {target} across a reboot",
            ),
        )

    def _on_restore_clocks(self) -> None:
        self._thermal_action(
            clock_client.restore,
            lambda results: self._set_result(results, "Clocks restored to stock"),
        )

    def _on_undo_clock(self) -> None:
        def describe(result: Any) -> tuple[str, bool]:
            if isinstance(result, dict) and result.get("ok"):
                return (
                    f"Undid {result.get('key')}: "
                    f"{result.get('new')} → {result.get('old')}",
                    True,
                )
            return self._set_result(result, "nothing to undo")

        self._thermal_action(clock_client.undo, describe)

    def _on_manual_set(self, key: str, value: str) -> None:
        self._thermal_action(
            lambda: clock_client.set_surface(key, value),
            lambda result: self._set_result(result, f"{key} set to {value}"),
        )

    def _thermal_view(self) -> ThermalView | None:
        """Read the guard and clock surfaces on the worker thread.

        The state file is a two-line JSON rewrite every sample, so it rides
        the fast clock: level, temperatures and the hold countdown have to
        move while the operator watches. The D-Bus surface list, the history
        that powers Undo, and the log tail are expensive and change slowly,
        so they ride :data:`THERMAL_POLL_SECONDS` — unless a control action
        just ran, in which case the next sample re-reads them.
        """
        if self._window is None:
            return None
        now = time.monotonic()
        full = (
            self._thermal_cache is None
            or self._thermal_refresh
            or (now - self._thermal_at) >= THERMAL_POLL_SECONDS
        )
        if full:
            self._thermal_at = now
            self._thermal_refresh = False
            self._thermal_cache = thermal_page.read_view()
            return self._thermal_cache

        # Fast path: only the guard's own state file changes within 15 s.
        state, error = thermal_page.read_guard_state()
        self._thermal_cache = replace(self._thermal_cache, state=state, state_error=error)
        return self._thermal_cache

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
        if not self._built or self._pool_shutdown:
            return False
        if self._pending or self._sampling:
            return True
        self._sampling = True

        def work() -> None:
            try:
                snap = self.ctl.snapshot()
                thermal = self._thermal_view()
                settings = self._read_ui_settings()
                self._schedule_idle(self._apply_snapshot, snap, thermal, settings)
            except Exception:
                self._schedule_idle(self._sampling_failed)

        self._pool.submit(work)
        return True

    def _sampling_failed(self) -> None:
        self._sampling = False

    def _set_label_text(self, widget: Any, text: str) -> None:
        if getattr(widget, "_last_text", None) == text:
            return
        widget.set_text(text)
        widget._last_text = text

    def _apply_snapshot(
        self,
        snap: surface.Snapshot,
        thermal: ThermalView | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        if settings is not None:
            self._ui_settings_cache = settings
            self._ui_settings_at = time.monotonic()
        self._sampling = False
        self._set_tooltip(self.ctl.status_line(snap))
        self._apply_tray_label(snap)
        for index in (1, 3):
            lbl = self._status_labels.get(f"fan{index}")
            fan = snap.fan(index)
            if lbl is not None and fan is not None:
                lo, hi = fan.target_band
                self._set_label_text(
                    lbl,
                    f"{fan.display_rpm}   ·   {fan.state_label}\n"
                    f"expected for this state: {lo}-{hi} rpm",
                )
        if thermal is not None and self._thermal_page_obj is not None:
            self._thermal_page_obj.render(thermal)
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
            if getattr(btn, "_last_active", None) == active:
                continue
            if active:
                ctx.add_class("suggested-action")
            else:
                ctx.remove_class("suggested-action")
            btn._last_active = active

    def _fill_sensors(self, snap: surface.Snapshot) -> None:
        sensors_list = getattr(self, "_sensors_list", None)
        if sensors_list is None:
            return
        temps = snap.temperatures
        seen = set()
        changed = False
        for name, value in sorted(temps.items()):
            seen.add(name)
            text = f"{name:<28} {value:.1f} °C"
            existing = self._sensor_rows.get(name)
            if existing is not None:
                _row, label = existing
                if getattr(label, "_last_text", None) != text:
                    label.set_text(text)
                    label._last_text = text
                    changed = True
                continue
            row = Gtk.ListBoxRow()
            label = Gtk.Label(label=text)
            label._last_text = text
            row.add(label)
            sensors_list.add(row)
            self._sensor_rows[name] = (row, label)
            changed = True
        for name in list(self._sensor_rows):
            if name in seen:
                continue
            row, _label = self._sensor_rows.pop(name)
            sensors_list.remove(row)
            changed = True
        if changed:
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
                self._schedule_idle(self._show_window)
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
        # _tick returns True because it is also the recurring timeout callback.
        # The one-shot adapter must discard that value; passing _tick directly
        # to idle_add used to spin the GTK main loop at idle priority.
        self._schedule_idle(self._tick)
        self._built = True
        if show_panel:
            self._schedule_idle(self._show_window)
        return True

    def run(self, show_panel: bool = False) -> int:
        """Build, then hand control to GTK until Quit."""
        if not self.build(show_panel=show_panel):
            return 1
        Gtk.main()
        return 0

    def shutdown(self) -> None:
        """Stop sampling, background work, and release the lock. Safe to call twice."""
        with self._busy:
            self._pool_shutdown = True
            sources = list(self._idle_sources)
            self._idle_sources.clear()
        for source in sources:
            try:
                GLib.source_remove(source)
            except Exception:
                pass
        if self._timer is not None:
            try:
                GLib.source_remove(self._timer)
            except Exception:
                pass
            self._timer = None
        self._pool.shutdown(wait=False, cancel_futures=True)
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
