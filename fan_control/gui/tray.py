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
        from fan_control import hardware

        def _work() -> None:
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

        import threading
        threading.Thread(target=_work, daemon=True).start()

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
        return int(self.app.run(argv if argv is not None else sys.argv))


def main(argv: list[str] | None = None) -> None:
    """Entry point for ``fan-control-tray``."""
    try:
        tray = FanControlTray()
    except GuiUnavailableError as exc:
        print(f"fan-control-tray: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    raise SystemExit(tray.run(argv))


if __name__ == "__main__":
    main()
