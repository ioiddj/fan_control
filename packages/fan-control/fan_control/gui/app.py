"""Fan Control GTK3 GUI — Charmtone Pantera dashboard."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from fan_control import config, hardware, intent
from fan_control import __version__ as FC_VERSION
from fan_control.gui import GuiUnavailableError, require_gtk
from fan_control.gui.css import apply_magi_css
from fan_control.gui.async_util import run_async
from fan_control.gui.keys import HelpOverlay, bind_accelerators
from fan_control.gui.pages import PAGE_IDS, PAGE_TITLES, page_choices, resolve_page_id
from fan_control.gui.pages.dashboard import (
    build_dashboard_page,
    create_fan_card,
    update_chart,
    update_fan_card,
)
from fan_control.gui.pages.cpugpu import build_cpugpu_page, update_cpugpu_page
from fan_control.gui.pages.temps import build_temps_page, update_temps_page
from fan_control.gui.pages.profiles import build_profiles_page, refresh_profiles

APPLICATION_ID = "org.fan_control.gui"


class FanControlGui:
    """GTK3 application wrapping the fan control dashboard."""

    def __init__(self, initial_page: str = "dashboard") -> None:
        gi, Gtk = require_gtk()
        from fan_control.gui.runtime import ensure_gtk3

        _Gtk, _Gdk, GLib, Gio = ensure_gtk3()
        self._gi = gi
        self._Gtk = Gtk
        self._GLib = GLib
        self._Gio = Gio
        self.initial_page = resolve_page_id(initial_page)
        self.window: Any = None
        self.stack: Any = None
        self._fan_vizs: list[Any] = []
        self._fan_cards: list[Any] = []
        self._fan_indices: list[int] = []
        self._selected_fan_idx: int = 0
        self._dashboard: Any = None
        self._help_overlay = HelpOverlay()
        self._tick_tid: int = 0
        self._enforcer_tid: int = 0
        self._hwmon_path: str | None = None
        self._tray_icon: Any = None
        self._gpu_state_cache: tuple[float, Any] | None = None
        self._gpu_state_ttl = 10.0

        self.app = Gtk.Application(
            application_id=APPLICATION_ID,
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self.app.connect("activate", self._on_activate)
        self.app.connect("shutdown", self._on_shutdown)

    def _on_activate(self, app: Any) -> None:
        Gtk = self._Gtk
        if self.window is not None:
            self.window.present()
            return

        apply_magi_css()

        window = Gtk.ApplicationWindow(application=app)
        window.set_title(f"Fan Control {FC_VERSION}")
        window.set_default_size(1100, 750)
        window.set_icon_name("fan-control")

        # ── headerbar ────────────────────────────────────────────────────
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title("FAN CTRL")
        header.set_subtitle(f"Charmtone Pantera v{FC_VERSION}")

        btn_emergency = Gtk.Button(label="EMERGENCY")
        btn_emergency.get_style_context().add_class("btn-emergency")
        btn_emergency.connect("clicked", lambda *_: self._on_action("emergency", 0))
        header.pack_start(btn_emergency)

        btn_auto = Gtk.Button(label="AUTO ALL")
        btn_auto.get_style_context().add_class("suggested-action")
        btn_auto.connect("clicked", lambda *_: self._on_action("all_auto", 0))
        header.pack_start(btn_auto)

        window.set_titlebar(header)

        # ── stack + sidebar ──────────────────────────────────────────────
        stack = Gtk.Stack()
        stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        stack.set_transition_duration(100)

        self._dashboard = build_dashboard_page(on_fan_action=self._on_action)
        cpugpu = build_cpugpu_page(on_action=self._on_action)
        temps = build_temps_page()
        profiles = build_profiles_page(on_action=self._on_action_on_profile)

        pages = {
            "dashboard": self._dashboard,
            "cpugpu": cpugpu,
            "temps": temps,
            "profiles": profiles,
        }
        for page_id in PAGE_IDS:
            page = pages[page_id]
            stack.add_titled(page, page_id, PAGE_TITLES[page_id])

        sidebar = Gtk.StackSidebar()
        sidebar.set_stack(stack)

        paned = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        paned.pack_start(sidebar, False, False, 0)
        paned.pack_start(stack, True, True, 0)

        # ── footer ───────────────────────────────────────────────────────
        footer = Gtk.Label(
            label=f"Fan Control {FC_VERSION} · no telemetry · AGPL-3.0",
            xalign=0,
        )
        footer.set_margin_start(8)
        footer.set_margin_end(8)
        footer.set_margin_bottom(4)
        footer.get_style_context().add_class("dim-label")

        # ── help overlay ─────────────────────────────────────────────────
        help_overlay_widget = self._help_overlay.create(window)

        # ── shell ────────────────────────────────────────────────────────
        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        shell.pack_start(paned, True, True, 0)
        shell.pack_start(footer, False, False, 0)

        # Overlay container
        overlay = Gtk.Overlay()
        overlay.add(shell)
        overlay.add_overlay(help_overlay_widget)
        window.add(overlay)

        # ── keyboard shortcuts ───────────────────────────────────────────
        accel_callbacks = {
            "fan_off": lambda: self._on_action("off", self._selected_fan()),
            "fan_max": lambda: self._on_action("max", self._selected_fan()),
            "fan_auto": lambda: self._on_action("auto", self._selected_fan()),
            "all_auto": lambda: self._on_action("all_auto", 0),
            "toggle_turbo": lambda: self._on_action("toggle_turbo", 0),
            "cpu_cool": lambda: self._on_action("cpu_cool", 0),
            "cpu_full": lambda: self._on_action("cpu_full", 0),
            "select_fan_1": lambda: self._select_fan(0),
            "select_fan_2": lambda: self._select_fan(1),
            "refresh": lambda: self._refresh(),
            "toggle_help": lambda: self._help_overlay.toggle(),
            "dismiss_help": lambda: self._help_overlay.hide(),
        }
        bind_accelerators(window, accel_callbacks, self._gi, Gtk)

        # Connect key-press-event for help overlay (fallback for any key)
        window.connect("key-press-event", self._on_key_press)

        window.show_all()

        # Hide help overlay initially
        self._help_overlay.hide()

        self.window = window
        self.stack = stack

        # ── unified tray icon (no separate process) ──────────────────────
        self._build_tray_icon()

        # ── initial data load + refresh loop ─────────────────────────────
        self._refresh()
        self._tick_tid = self._GLib.timeout_add(2000, self._tick)

        # ── merged enforcer: hold desired state in-process every 1.5s ────
        self._enforcer_tid = self._GLib.timeout_add(1500, self._enforce_tick)

    def _enforce_tick(self) -> bool:
        try:
            from fan_control import enforce

            hwmon = self._hwmon_path
            if hwmon is None:
                hw = hardware.discover()
                self._hwmon_path = hw.hwmon_path or None
                hwmon = self._hwmon_path
            if hwmon:
                p = Path(hwmon)
                if not p.exists():
                    self._hwmon_path = None
                    return True
                fans = enforce.discover_fans(p)
                desired = enforce.load_desired()
                enforce.apply_once(p, fans, desired)
        except Exception:
            # Never let the GUI timer die; enforcer pass errors are non-fatal.
            pass
        return True

    def _on_shutdown(self, _app: Any) -> None:
        if self._tick_tid:
            self._GLib.source_remove(self._tick_tid)
            self._tick_tid = 0
        if self._enforcer_tid:
            self._GLib.source_remove(self._enforcer_tid)
            self._enforcer_tid = 0
        self._tray_icon = None
        self.window = None
        self.stack = None
        self._dashboard = None

    def _build_tray_icon(self) -> None:
        from fan_control.gui.runtime import tray_backend
        from fan_control.gui.tray_icon import TrayIcon

        if tray_backend() == "none":
            return
        Gtk = self._Gtk

        try:
            icon = TrayIcon(
                icon_name="fan-control",
                icon_id="org.fan_control.gui",
                on_activate=lambda: self.window.present() if self.window else None,
            )
        except Exception:
            return
        icon.set_tooltip("Fan Control")

        menu = Gtk.Menu()

        open_item = Gtk.MenuItem.new_with_label("Open Fan Control…")
        open_item.connect(
            "activate", lambda *_: self.window.present() if self.window else None
        )
        menu.append(open_item)
        menu.append(Gtk.SeparatorMenuItem())

        for label, action in (
            ("GPU Fan OFF (hold)", ("all_off", 0)),
            ("All Fans MAX", ("all_max", 0)),
            ("All Fans AUTO", ("all_auto", 0)),
        ):
            item = Gtk.MenuItem.new_with_label(label)
            item.connect("activate", lambda _i, a=action: self._on_action(*a))
            menu.append(item)

        menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem.new_with_label("Quit")
        quit_item.connect("activate", lambda *_: self.app.quit())
        menu.append(quit_item)

        menu.show_all()
        icon.set_menu(menu)
        self._tray_icon = icon

    # ── fan selection ────────────────────────────────────────────────────

    def _selected_fan(self) -> int:
        if self._fan_indices:
            idx = self._selected_fan_idx % len(self._fan_indices)
            return self._fan_indices[idx]
        return 1

    def _select_fan(self, idx: int) -> None:
        if self._fan_indices:
            self._selected_fan_idx = idx % len(self._fan_indices)
            # Highlight selected card
            for i, card in enumerate(self._fan_cards):
                ctx = card.get_style_context()
                if i == self._selected_fan_idx:
                    ctx.add_class("fan-active-glow")
                else:
                    ctx.remove_class("fan-active-glow")

    # ── actions ──────────────────────────────────────────────────────────

    def _commit_fans(self, fans: dict[int, int]) -> tuple[dict[int, int], str | None]:
        try:
            stored = intent.commit(fans)
        except intent.IntentRefused as exc:
            return {}, str(exc)
        applied = intent.to_map(stored)
        hw = hardware.discover()
        if hw.hwmon_path:
            hardware.apply_fans(hw.hwmon_path, applied)
        return applied, None

    def _fan_map_from_intent(self) -> dict[int, int]:
        current = intent.load()
        return intent.to_map(current) if current else {}

    def _on_action(self, action: str, fan_index: int, extra: Any = None) -> None:
        """Execute a fan/CPU action and refresh."""
        def _work() -> str:
            hw = hardware.discover()
            if not hw.hwmon_path and action not in {
                "toggle_turbo", "cpu_cool", "cpu_full",
            }:
                return "no hwmon — is dell_smm_hwmon loaded?"

            fan_actions = {"off", "max", "auto", "level", "all_off", "all_max", "all_auto", "emergency"}
            if action in fan_actions:
                if hw.hwmon_path:
                    self._hwmon_path = hw.hwmon_path
                current = self._fan_map_from_intent() or {f.index: -1 for f in hw.fans}
                if action == "off":
                    current[fan_index] = 0
                    msg = f"fan{fan_index} off"
                elif action == "max":
                    current[fan_index] = 255
                    msg = f"fan{fan_index} max"
                elif action == "auto":
                    current[fan_index] = -1
                    msg = f"fan{fan_index} auto"
                elif action == "level":
                    level = int(extra) if extra is not None else 0
                    level = max(0, min(2, level))
                    duty = {0: 0, 1: 128, 2: 255}[level]
                    current[fan_index] = duty
                    msg = f"fan{fan_index} level={level}"
                elif action == "all_off":
                    for f in hw.fans:
                        current[f.index] = 0
                    msg = "all off"
                elif action == "all_max":
                    for f in hw.fans:
                        current[f.index] = 255
                    msg = "all max"
                elif action == "all_auto":
                    for f in hw.fans:
                        current[f.index] = -1
                    msg = "all auto"
                elif action == "emergency":
                    for f in hw.fans:
                        current[f.index] = 0
                    msg = "EMERGENCY OFF"
                else:
                    msg = f"unknown fan action: {action}"

                _applied, refusal = self._commit_fans(current)
                if refusal is not None:
                    return refusal
                if action == "emergency":
                    config.append_log("*** GUI EMERGENCY OFF ***")
                else:
                    config.append_log(f"gui: {msg}")
                return msg

            if action == "toggle_turbo":
                cpu = hardware.get_cpu_state()
                new_state = cpu.no_turbo == 0
                hardware.set_cpu_no_turbo(new_state)
                config.append_log(f"gui: turbo {'off' if new_state else 'on'}")
                return f"turbo {'off' if new_state else 'on'}"
            if action == "cpu_cool":
                hardware.set_cpu_no_turbo(True)
                hardware.set_cpu_max_perf_pct(50)
                config.append_log("gui: cpu cool mode")
                return "cool mode"
            if action == "cpu_full":
                hardware.set_cpu_no_turbo(False)
                hardware.set_cpu_max_perf_pct(100)
                config.append_log("gui: cpu full speed")
                return "full speed"
            return f"unknown action: {action}"

        run_async(_work, lambda _: self._refresh())

    def _on_action_on_profile(self, action: str, _fan_index: int, name: str) -> None:
        if action in ("load_profile", "apply_profile"):
            self._load_profile(name)
        elif action in ("delete_profile", "remove_profile"):
            config.delete_profile(name)
            self._refresh_profiles()
        elif action in ("save_profile", "create_profile"):
            self._save_profile(name)
        elif action in ("duplicate_profile", "clone_profile"):
            self._duplicate_profile(name)
        elif action == "rename_profile":
            self._rename_profile(name)

    def _duplicate_profile(self, name: str) -> None:
        base = f"{name} copy"
        target = base
        i = 2
        existing = {p.name for p in config.list_profiles()}
        while target in existing:
            target = f"{base} {i}"
            i += 1
        if config.duplicate_profile(name, target) is not None:
            config.append_log(f"gui: duplicated profile {name} -> {target}")
        self._refresh_profiles()

    def _rename_profile(self, name: str) -> None:
        Gtk = self._Gtk
        dialog = Gtk.Dialog(
            title="Rename Profile",
            transient_for=self.window,
            modal=True,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OK, Gtk.ResponseType.OK,
        )
        box = dialog.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)
        box.pack_start(Gtk.Label(label=f"Rename '{name}' to:", xalign=0), False, False, 0)
        entry = Gtk.Entry()
        entry.set_text(name)
        entry.set_activates_default(True)
        box.pack_start(entry, False, False, 0)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.show_all()
        resp = dialog.run()
        new_name = entry.get_text().strip()
        dialog.destroy()
        if resp != Gtk.ResponseType.OK or not new_name or new_name == name:
            return
        if config.rename_profile(name, new_name) is None:
            config.append_log(f"gui: rename failed {name} -> {new_name}")
        else:
            config.append_log(f"gui: renamed profile {name} -> {new_name}")
        self._refresh_profiles()

    def _load_profile(self, name: str) -> None:
        def _work() -> str:
            profile = config.load_profile(name)
            if not profile:
                return f"profile not found: {name}"
            hw = hardware.discover()
            if not hw.hwmon_path:
                return "no hwmon"
            self._hwmon_path = hw.hwmon_path
            try:
                stored = intent.commit(profile.fans)
            except intent.IntentRefused as exc:
                return str(exc)
            fans, notes, refusal = config.check_profile_safety(intent.to_map(stored))
            if refusal:
                return refusal
            if not hardware.apply_fans(hw.hwmon_path, fans):
                return "failed to apply fan profile"
            extra_msgs = list(notes)
            if profile.cpu_no_turbo is not None:
                hardware.set_cpu_no_turbo(profile.cpu_no_turbo)
                extra_msgs.append(f"turbo {'off' if profile.cpu_no_turbo else 'on'}")
            if profile.cpu_max_perf_pct is not None:
                hardware.set_cpu_max_perf_pct(profile.cpu_max_perf_pct)
                extra_msgs.append(f"cpu {profile.cpu_max_perf_pct}%")
            config.append_log(f"gui: loaded profile {name}")
            return f"loaded {name}" + (f" + {', '.join(extra_msgs)}" if extra_msgs else "")

        run_async(_work, lambda _: self._refresh())

    def add_profile(self, *a, **k):
        return self.create_profile(*a, **k)

    def create_profile(self, name: str) -> None:
        self._save_profile(name)

    def edit_profile(self, name: str) -> None:
        self._save_profile(name)

    def update_profile(self, name: str) -> None:
        self._save_profile(name)

    def remove_profile(self, name: str) -> None:
        config.delete_profile(name)
        self._refresh_profiles()

    def rename_profile(self, old: str, new: str) -> None:
        if config.rename_profile(old, new) is None:
            return
        self._refresh_profiles()

    def duplicate_profile(self, source: str, target: str) -> None:
        if config.duplicate_profile(source, target) is not None:
            self._refresh_profiles()

    def apply_profile(self, name: str) -> None:
        self._load_profile(name)

    def _save_profile(self, name: str) -> None:
        def _work() -> str:
            from fan_control import intent

            intents = intent.load()
            fans = intent.to_map(intents) if intents else {1: 255, 3: 0}
            adjusted, _notes, refusal = config.check_profile_safety(fans)
            if refusal is not None:
                return refusal
            fans = adjusted
            path = config.save_profile(name, fans, description="saved from current state")
            config.append_log(f"gui: saved profile {name}")
            return f"saved {name} -> {path}"

        run_async(_work, lambda _: self._refresh_profiles())

    def _refresh_profiles(self) -> None:
        if self.stack is not None:
            page = self.stack.get_child_by_name("profiles")
            if page is not None:
                refresh_profiles(page)

    # ── refresh loop ─────────────────────────────────────────────────────

    def _tick(self) -> bool:
        self._refresh()
        return True

    def _refresh(self) -> None:
        def _work() -> tuple:
            import time as _time
            hw = hardware.discover()
            cpu = hardware.get_cpu_state()
            now = _time.monotonic()
            if self._gpu_state_cache is None or (now - self._gpu_state_cache[0]) >= self._gpu_state_ttl:
                gpu = hardware.get_nvidia_state()
                self._gpu_state_cache = (now, gpu)
            else:
                gpu = self._gpu_state_cache[1]
            return hw, cpu, gpu

        run_async(_work, self._apply_state)

    def _apply_state(self, result: tuple) -> None:
        hw, cpu, gpu = result

        # Rebuild fan cards if fan count changed
        existing = {fi: i for i, fi in enumerate(self._fan_indices)}
        current_indices = [f.index for f in hw.fans]

        if current_indices != self._fan_indices:
            self._rebuild_fan_cards(hw.fans)

        # Update fan cards
        for fan in hw.fans:
            idx = fan.index
            if idx in existing:
                card_i = existing[idx]
                if card_i < len(self._fan_cards):
                    update_fan_card(
                        self._fan_cards[card_i],
                        rpm=fan.rpm,
                        pwm=fan.pwm,
                        pwm_enable=fan.pwm_enable,
                        pwm_max=fan.pwm_max,
                    )

        # Update chart
        import time as _time
        ts = _time.time()
        chart = self._dashboard._fc_chart
        update_chart(chart, hw.fans, ts)

        # Update temps page
        temps_page = self.stack.get_child_by_name("temps")
        if temps_page is not None:
            update_temps_page(temps_page, hw.temperatures)

        # Update CPU/GPU page
        cpugpu_page = self.stack.get_child_by_name("cpugpu")
        if cpugpu_page is not None:
            update_cpugpu_page(cpugpu_page, cpu, gpu)

    def _rebuild_fan_cards(self, fans: list) -> None:
        container = self._dashboard._fc_card_box
        self._Gtk

        # Clear old cards
        for child in container.get_children():
            container.remove(child)
        self._fan_cards.clear()
        self._fan_vizs.clear()
        self._fan_indices.clear()

        for fan in fans:
            card, viz = create_fan_card(
                fan.index, fan.label, on_action=self._on_action
            )
            container.pack_start(card, False, False, 0)
            self._fan_cards.append(card)
            self._fan_vizs.append(viz)
            self._fan_indices.append(fan.index)

        container.show_all()
        if self._fan_indices:
            self._select_fan(0)

    # ── keyboard ─────────────────────────────────────────────────────────

    def _on_key_press(self, _widget: Any, event: Any) -> bool:
        event.keyval
        # Any key dismisses help overlay
        if self._help_overlay.is_visible:
            self._help_overlay.hide()
            return True
        return False

    def run(self, argv: list[str] | None = None) -> int:
        return int(self.app.run(argv if argv is not None else sys.argv))


def main(argv: list[str] | None = None) -> None:
    """Entry point for ``fan-control-gui``."""
    parser = argparse.ArgumentParser(
        prog="fan-control-gui",
        description="Fan Control GTK3 GUI — Charmtone Pantera dashboard",
    )
    parser.add_argument(
        "--page",
        choices=list(page_choices()),
        default="dashboard",
        help="Initial page to show",
    )
    args, remaining = parser.parse_known_args(argv[1:] if argv else None)
    try:
        gui = FanControlGui(initial_page=args.page)
    except GuiUnavailableError as exc:
        print(f"fan-control-gui: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    prog = [sys.argv[0] if argv is None else (argv[0] if argv else "fan-control-gui")]
    raise SystemExit(gui.run(prog + remaining))


if __name__ == "__main__":
    main()
