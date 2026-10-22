"""XApp tray icon for Fan Control (long-lived, never holds root)."""

from __future__ import annotations

import shutil
import sys
from typing import Any

from fan_control import __version__ as FC_VERSION
from fan_control.gui import GuiUnavailableError, has_xapp, require_gtk

APPLICATION_ID = "org.fan_control.tray"


def _find_gui_bin() -> list[str]:
    """Return argv prefix to launch fan-control-gui."""
    found = shutil.which("fan-control-gui")
    if found:
        return [found]
    return [sys.executable, "-m", "fan_control.gui.app"]


def _spawn_gui(page: str = "dashboard") -> None:
    from gi.repository import GLib

    argv = _find_gui_bin() + ["--page", page]
    try:
        GLib.spawn_async(
            argv,
            flags=GLib.SpawnFlags.SEARCH_PATH | GLib.SpawnFlags.DO_NOT_REAP_CHILD,
        )
    except GLib.Error as exc:
        print(f"fan-control-tray: failed to launch GUI: {exc}", file=sys.stderr)


class FanControlTray:
    """Tray process: XApp.StatusIcon + menu; primary click opens Dashboard."""

    def __init__(self) -> None:
        gi, Gtk = require_gtk()
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, Gio, GLib

        if not has_xapp():
            raise GuiUnavailableError(
                "XApp.StatusIcon unavailable. Install gir1.2-xapp-1.0 python3-xapp."
            )
        gi.require_version("XApp", "1.0")
        from gi.repository import XApp

        self._Gtk = Gtk
        self._Gdk = Gdk
        self._GLib = GLib
        self._XApp = XApp
        self.last_page = "dashboard"
        self.app = Gtk.Application(
            application_id=APPLICATION_ID,
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self.app.connect("activate", self._on_activate)
        self.status_icon: Any = None
        self.menu: Any = None

    def _build_menu(self) -> Any:
        Gtk = self._Gtk
        menu = Gtk.Menu()

        open_item = Gtk.MenuItem.new_with_label("Open Fan Control…")
        open_item.connect("activate", lambda *_: self._open_page(self.last_page))
        menu.append(open_item)
        menu.append(Gtk.SeparatorMenuItem())

        # Grinding GPU fan: one click = CPU max + GPU held off (enforcer keeps it off)
        gpu_off = Gtk.MenuItem.new_with_label("GPU Fan OFF (hold)")
        gpu_off.connect("activate", lambda *_: self._quick_action("gpu_off_hold"))
        menu.append(gpu_off)

        gpu_on = Gtk.MenuItem.new_with_label("GPU Fan ON (max)")
        gpu_on.connect("activate", lambda *_: self._quick_action("gpu_on"))
        menu.append(gpu_on)

        menu.append(Gtk.SeparatorMenuItem())

        # Quick actions
        all_max = Gtk.MenuItem.new_with_label("All Max")
        all_max.connect("activate", lambda *_: self._quick_action("all_max"))
        menu.append(all_max)

        all_off = Gtk.MenuItem.new_with_label("All Off")
        all_off.connect("activate", lambda *_: self._quick_action("all_off"))
        menu.append(all_off)

        auto = Gtk.MenuItem.new_with_label("Auto / Balanced")
        auto.connect("activate", lambda *_: self._quick_action("all_auto"))
        menu.append(auto)

        menu.append(Gtk.SeparatorMenuItem())

        quit_item = Gtk.MenuItem.new_with_label("Quit")
        quit_item.connect("activate", lambda *_: self.app.quit())
        menu.append(quit_item)
        menu.show_all()
        return menu

    def _open_page(self, page_id: str) -> None:
        self.last_page = page_id
        _spawn_gui(self.last_page)

    def _quick_action(self, action: str) -> None:
        """Execute a fan action directly (no GUI needed)."""
        import threading

        def _work() -> None:
            try:
                if action == "gpu_off_hold":
                    self._gpu_fan_hold_off()
                elif action == "gpu_on":
                    self._gpu_fan_on()
                else:
                    from fan_control import hardware

                    hw = hardware.discover()
                    if not hw.hwmon_path:
                        return
                    if action == "all_max":
                        for f in hw.fans:
                            hardware.set_fan_max(hw.hwmon_path, f.index)
                    elif action == "all_off":
                        for f in hw.fans:
                            hardware.set_fan_off(hw.hwmon_path, f.index)
                    elif action == "all_auto":
                        for f in hw.fans:
                            hardware.set_auto(hw.hwmon_path, f.index)
            except Exception as exc:  # noqa: BLE001 — tray must not die
                print(f"fan-control-tray: {action} failed: {exc}", file=sys.stderr)

        threading.Thread(target=_work, daemon=True).start()

    @staticmethod
    def _write_user_desired(gpu_off: bool) -> None:
        """Persist intent under ~/.config so the root enforcer can load it."""
        import json
        from pathlib import Path

        cfg = Path.home() / ".config" / "fan_control"
        cfg.mkdir(parents=True, exist_ok=True)
        state = {
            "fans": {
                "1": {"pwm": 255, "off": False, "auto": False},
                "3": (
                    {"pwm": 0, "off": True, "auto": False}
                    if gpu_off
                    else {"pwm": 255, "off": False, "auto": False}
                ),
            }
        }
        path = cfg / "desired.json"
        path.write_text(json.dumps(state, indent=2) + "\n")
        try:
            path.chmod(0o644)
        except OSError:
            pass

    def _gpu_fan_hold_off(self) -> None:
        """CPU max + GPU off, held by fan-enforcer (runs a helper with sudo)."""
        import shutil
        import subprocess

        from fan_control import hardware

        self._write_user_desired(gpu_off=True)
        # Immediate hardware apply (on first, then off) — needs root for sysfs.
        helper = shutil.which("fan-gpu-off")
        if helper:
            subprocess.run([helper], check=False, timeout=15)
        else:
            # Fallback: profile apply via fanctl if present
            fanctl = shutil.which("fanctl")
            if fanctl:
                subprocess.run(
                    [fanctl, "apply", "--profile", "Broken GPU Fan", "--execute"],
                    check=False,
                    timeout=15,
                )
        # Ensure enforcer is up so the off sticks against EC reverts.
        subprocess.run(
            ["systemctl", "--no-pager", "is-active", "fan-enforcer.service"],
            check=False,
            capture_output=True,
            timeout=5,
        )
        active = subprocess.run(
            ["systemctl", "is-active", "fan-enforcer.service"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if active.returncode != 0:
            subprocess.run(
                ["systemctl", "start", "fan-enforcer.service"],
                check=False,
                timeout=15,
            )
        _ = hardware  # keep import for symmetry / future status toast

    def _gpu_fan_on(self) -> None:
        """Release GPU-off hold: both fans max, desired updated."""
        import shutil
        import subprocess

        from fan_control import hardware

        self._write_user_desired(gpu_off=False)
        helper = shutil.which("fan-gpu-on")
        if helper:
            subprocess.run([helper], check=False, timeout=15)
        else:
            hw = hardware.discover()
            if hw.hwmon_path:
                for f in hw.fans:
                    hardware.set_fan_max(hw.hwmon_path, f.index)

    def _on_activate_icon(self, _icon: Any, button: int, _time: int) -> None:
        Gdk = self._Gdk
        if button == Gdk.BUTTON_PRIMARY:
            self._open_page(self.last_page)

    def _on_activate(self, app: Any) -> None:
        app.hold()
        if self.status_icon is not None:
            return

        XApp = self._XApp
        self.menu = self._build_menu()
        icon = XApp.StatusIcon()
        icon.set_name("fan-control")
        # XApp.StatusIcon only has set_icon_name (themed lookup).
        # Nordzy lacks indicator-sensors-fan — ship fan-control into hicolor.
        icon.set_icon_name("fan-control")
        icon.set_tooltip_text(f"Fan Control {FC_VERSION}")
        icon.set_secondary_menu(self.menu)
        icon.connect("activate", self._on_activate_icon)
        icon.set_visible(True)
        self.status_icon = icon

        # Periodic tooltip update
        self._GLib.timeout_add(5000, self._update_tooltip)

    def _update_tooltip(self) -> bool:
        """Update tray tooltip with live fan data."""
        from fan_control import hardware

        try:
            hw = hardware.discover()
            if hw.fans:
                parts = [f"fan{f.index}: {f.rpm}rpm" for f in hw.fans]
                max_temp = max(hw.temperatures.values()) if hw.temperatures else 0
                tooltip = f"Fan Control · {', '.join(parts)} · {max_temp:.0f}°C"
            else:
                tooltip = f"Fan Control {FC_VERSION} · no fans"
            self.status_icon.set_tooltip_text(tooltip)
        except Exception:
            pass
        return True

    def run(self, argv: list[str] | None = None) -> int:
        """Run the tray application main loop."""
        # Hold before run: if activate is delayed/re-entrant we still stay up.
        try:
            self.app.hold()
        except Exception:  # noqa: BLE001 — hold is best-effort
            pass
        return int(self.app.run(argv if argv is not None else sys.argv))


def main(argv: list[str] | None = None) -> None:
    """Entry point for ``fan-control-tray``."""
    from fan_control.gui.single import ensure_single
    if not ensure_single("tray"):
        print("fan-control-tray: already running, exiting", file=sys.stderr)
        raise SystemExit(0)
    try:
        tray = FanControlTray()
    except GuiUnavailableError as exc:
        print(f"fan-control-tray: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    raise SystemExit(tray.run(argv))


if __name__ == "__main__":
    main()
