"""Fan Control GTK3 GUI — Charmtone Pantera dashboard."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from fan_control import config, hardware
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
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gio, GLib

        self._gi = gi
        self._Gtk = Gtk
        self._GLib = GLib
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

        self.app = Gtk.Application(
            application_id=APPLICATION_ID,
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self.app.connect("activate", self._on_activate)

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

        # ── initial data load + refresh loop ─────────────────────────────
        self._refresh()
        self._tick_tid = self._GLib.timeout_add(2000, self._tick)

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

    def _on_action(self, action: str, fan_index: int, extra: Any = None) -> None:
        """Execute a fan/CPU action and refresh."""
        def _work() -> str:
            hw = hardware.discover()
            if not hw.hwmon_path:
                return "no hwmon — is dell_smm_hwmon loaded?"

            if action == "off":
                hardware.set_fan_off(hw.hwmon_path, fan_index)
                config.append_log(f"gui: fan{fan_index} off")
                return f"fan{fan_index} off"
            elif action == "max":
                hardware.set_fan_max(hw.hwmon_path, fan_index)
                config.append_log(f"gui: fan{fan_index} max")
                return f"fan{fan_index} max"
            elif action == "auto":
                hardware.set_auto(hw.hwmon_path, fan_index)
                config.append_log(f"gui: fan{fan_index} auto")
                return f"fan{fan_index} auto"
            elif action == "level":
                level = int(extra) if extra is not None else 0
                hardware.set_fan_level(hw.hwmon_path, fan_index, level)
                config.append_log(f"gui: fan{fan_index} level={level}")
                return f"fan{fan_index} level={level}"
            elif action == "all_off":
                for f in hw.fans:
                    hardware.set_fan_off(hw.hwmon_path, f.index)
                config.append_log("gui: ALL off")
                return "all off"
            elif action == "all_max":
                for f in hw.fans:
                    hardware.set_fan_max(hw.hwmon_path, f.index)
                config.append_log("gui: ALL max")
                return "all max"
            elif action == "all_auto":
                for f in hw.fans:
                    hardware.set_auto(hw.hwmon_path, f.index)
                config.append_log("gui: all auto")
                return "all auto"
            elif action == "emergency":
                for f in hw.fans:
                    hardware.set_fan_off(hw.hwmon_path, f.index)
                config.append_log("*** GUI EMERGENCY OFF ***")
                return "EMERGENCY OFF"
            elif action == "toggle_turbo":
                cpu = hardware.get_cpu_state()
                new_state = cpu.no_turbo == 0
                hardware.set_cpu_no_turbo(new_state)
                config.append_log(f"gui: turbo {'off' if new_state else 'on'}")
                return f"turbo {'off' if new_state else 'on'}"
            elif action == "cpu_cool":
                hardware.set_cpu_no_turbo(True)
                hardware.set_cpu_max_perf_pct(50)
                config.append_log("gui: cpu cool mode")
                return "cool mode"
            elif action == "cpu_full":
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
        elif action in ("duplicate_profile", "clone_profile") and hasattr(self, "_duplicate_profile"):
            self._duplicate_profile(name)
        elif action in ("rename_profile",) and hasattr(self, "_rename_profile"):
            self._rename_profile(name)

    def _load_profile(self, name: str) -> None:
        def _work() -> str:
            profile = config.load_profile(name)
            if not profile:
                return f"profile not found: {name}"
            hw = hardware.discover()
            if not hw.hwmon_path:
                return "no hwmon"
            fans, notes, refusal = config.check_profile_safety(profile.fans)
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
        import contextlib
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
            hw = hardware.discover()
            cpu = hardware.get_cpu_state()
            gpu = hardware.get_nvidia_state()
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
