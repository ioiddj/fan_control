#!/usr/bin/env python3
"""fan-control-slider — tray icon with vertical fan sliders.

User-level fan control: pwm/pwm_enable files are user-owned on the
dell_smm_hwmon interface, so no root is needed. Desired state is
persisted to /etc/fan-control/desired.json which the root
fan-enforcer service reads every 1.5s as a safety net.

Usage:
    fan-control-slider              # run tray icon
    fan-control-slider --once       # apply current state then exit
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
from pathlib import Path
from typing import Any, cast

STATE_FILE = Path(os.environ.get("FAN_DESIRED_STATE", "/etc/fan-control/desired.json"))
APPLY_INTERVAL = 1.5
HWMON_GLOB = "/sys/class/hwmon/hwmon*"
COOLING_GLOB = "/sys/class/thermal/cooling_device*"

PRESETS = {
    "off":    (0,   0),
    "silent": (30,  30),
    "max":    (255, 255),
    "cpu":    (255, 0),
    "gpu":    (0,   255),
}

# Known-good default when no state file exists.
DEFAULT_STATE: dict[int, dict[str, Any]] = {
    1: {"pwm": 255, "auto": False},
    3: {"pwm": 0,   "auto": False},
}


# ── hardware ────────────────────────────────────────────────────────

def _rw(path: Path, value: str) -> bool:
    try:
        path.write_text(value)
        return True
    except (OSError, PermissionError):
        return False


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def find_hwmon() -> Path | None:
    for d in sorted(glob_glob(HWMON_GLOB)):
        name = _read_str(Path(d) / "name")
        if name and ("dell_smm" in name or "i8k" in name):
            return Path(d)
    return None


def _read_str(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def glob_glob(pattern: str) -> list[str]:
    import glob
    return sorted(glob.glob(pattern))


def discover() -> list[dict]:
    hwmon = find_hwmon()
    if hwmon is None:
        return []
    out = []
    for i in range(1, 9):
        if not (hwmon / f"fan{i}_input").exists():
            continue
        out.append({
            "index": i,
            "label": _read_str(hwmon / f"fan{i}_label") or f"Fan {i}",
            "rpm": _read_int(hwmon / f"fan{i}_input") or 0,
        })
    return out


def load_desired() -> dict[int, dict]:
    try:
        data = json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {k: dict(v) for k, v in DEFAULT_STATE.items()}
    if not isinstance(data, dict):
        return {k: dict(v) for k, v in DEFAULT_STATE.items()}
    result: dict[int, dict] = {}
    for key, spec in data.items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            continue
        if not isinstance(spec, dict):
            continue
        result[idx] = {
            "pwm": max(0, min(255, int(spec.get("pwm", 0) or 0))),
            "auto": bool(spec.get("auto", False)),
        }
    return result or {k: dict(v) for k, v in DEFAULT_STATE.items()}


def save_desired(state: dict[int, dict]) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state, indent=2))
    except OSError:
        pass


def apply_fan(idx: int, pwm: int, auto: bool = False) -> None:
    """Apply one fan's duty through the package's single EC write path.

    Off is now a real manual override: :func:`fan_control.ec.apply_plan`
    holds the off fan at per-fan PWM 0 with manual enable while on-fans keep
    their duty via the shared bus level. So dragging the GPU slider to 0
    stops the GPU fan while the CPU fan keeps running — no shared-register
    write can zero the CPU fan anymore (ISS-010 fixed at the plan layer).
    """
    from fan_control import ec

    hwmon = find_hwmon()
    if hwmon is None:
        return
    # The other fans' duties decide whether this one may be off, so the plan
    # needs all of them: take them from the persisted state the enforcer holds.
    state = load_desired()
    fans: dict[int, int] = {}
    for other, spec in state.items():
        if spec.get("auto"):
            fans[other] = -1
        else:
            fans[other] = max(0, min(255, int(spec.get("pwm", 0) or 0)))
    fans[idx] = -1 if auto else max(0, min(255, int(pwm)))
    plan = ec.plan(fans)
    ec.apply_plan(str(hwmon), plan)
    if plan.dropped:
        _log_dropped(plan.notes)


def _log_dropped(notes: list[str]) -> None:
    """Report a request the shared register cannot express."""
    for note in notes:
        try:
            sys.stderr.write(f"fan-control-slider: {note} (ISS-009)\n")
            sys.stderr.flush()
        except OSError:
            pass


def rpm_for(idx: int, pwm: int) -> str:
    hwmon = find_hwmon()
    if hwmon is None:
        return ""
    return str(_read_int(hwmon / f"fan{idx}_input") or 0)


# ── GTK UI ──────────────────────────────────────────────────────────

def require_xapp():
    import gi
    gi.require_version("XApp", "1.0")
    from gi.repository import XApp, GLib
    return XApp, GLib


def require_gtk():
    try:
        import gi
    except ImportError:
        raise SystemExit("PyGObject (gi) not installed")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, Gdk, Gio
    return gi, Gtk, Gdk, Gio


class FanSliderTray:
    def __init__(self) -> None:
        self._state = load_desired()
        self._slider_widgets: dict[int, Any] = {}
        self._auto_widgets: dict[int, Any] = {}
        self._win: Any = None
        self._status_icon: Any = None
        self._rpm_widgets: dict[int, Any] = {}
        self._GLib: Any = None
        self._tooltip_refreshing = False

        _, Gtk, Gdk, Gio = require_gtk()
        self._Gtk = Gtk
        self._Gdk = Gdk
        self._Gio = Gio

        signal.signal(signal.SIGTERM, self._exit)
        signal.signal(signal.SIGINT, self._exit)

    def _exit(self, *_a) -> None:
        sys.exit(0)

    def _icon_name(self) -> str:
        for name in (
            "indicator-sensors-fan",
            "utilities-power-management",
            "system-power",
            "preferences-desktop-screensaver",
        ):
            theme = self._Gtk.IconTheme.get_default()
            if theme.has_icon(name):
                return name
        return "utilities-power-management"

    def _build_popup(self) -> None:
        Gtk = self._Gtk
        win = Gtk.Window(type=Gtk.WindowType.POPUP)
        win.set_decorated(False)
        win.set_skip_taskbar_hint(True)
        win.set_keep_above(True)
        win.set_resizable(False)
        win.set_title("Fan Control")
        win.connect("destroy", self._exit)
        win.connect("key-press-event", self._on_key)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        box.set_border_width(16)

        for idx, (label, accent) in [(1, ("CPU", "FF6600")), (3, ("GPU", "00AAFF"))]:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            col.set_homogeneous(False)

            lab = Gtk.Label(label=label)
            lab.get_style_context().add_class("title")
            col.pack_start(lab, False, False, 0)

            adj = Gtk.Adjustment(
                value=float(self._state.get(idx, {}).get("pwm", 0)),
                lower=0, upper=255,
                step_increment=1, page_increment=10, page_size=0,
            )
            scale = Gtk.Scale(orientation=Gtk.Orientation.VERTICAL, adjustment=adj)
            scale.set_hexpand(True)
            scale.set_vexpand(True)
            scale.set_size_request(56, 220)
            scale.set_has_origin(True)
            scale.set_value_pos(Gtk.PositionType.BOTTOM)
            scale.add_mark(0, Gtk.PositionType.BOTTOM, "OFF")
            scale.add_mark(30, Gtk.PositionType.BOTTOM, "S")
            scale.add_mark(128, Gtk.PositionType.BOTTOM, "")
            scale.add_mark(255, Gtk.PositionType.BOTTOM, "MAX")
            scale.connect("value-changed", self._on_slider, idx)
            self._slider_widgets[idx] = (scale, adj)
            col.pack_start(scale, True, True, 0)

            auto_cb = Gtk.CheckButton(label="Auto")
            auto_cb.set_active(self._state.get(idx, {}).get("auto", False))
            auto_cb.connect("toggled", self._on_auto, idx)
            self._auto_widgets[idx] = auto_cb
            col.pack_start(auto_cb, False, False, 0)

            rpm_lab = Gtk.Label()
            rpm_lab.set_name("rpm-label")
            self._rpm_widgets[idx] = rpm_lab
            col.pack_start(rpm_lab, False, False, 0)

            hint = Gtk.Label()
            hint.get_style_context().add_class("dim-label")
            hint.set_label("(floor ~4800rpm)" if idx == 1 else "(floor ~1000rpm)")
            col.pack_start(hint, False, False, 0)

            box.pack_start(col, True, True, 0)

        self._rpm_update()
        win.add(box)
        win.show_all()
        self._win = win

    def _apply_all(self) -> None:
        for idx in sorted(self._state.keys(), reverse=True):
            s = self._state[idx]
            apply_fan(idx, s["pwm"], s["auto"])

    def _on_slider(self, scale: Any, adj: Any, idx: int) -> None:
        pwm = int(adj.get_value())
        auto = self._auto_widgets[idx].get_active()
        self._state[idx] = {"pwm": pwm, "auto": auto}
        save_desired(self._state)
        self._apply_all()
        self._rpm_update()

    def _on_auto(self, cb: Any, idx: int) -> None:
        auto = cb.get_active()
        pwm = int(self._slider_widgets[idx][1].get_value())
        self._state[idx] = {"pwm": pwm, "auto": auto}
        save_desired(self._state)
        self._apply_all()
        self._slider_widgets[idx][0].set_sensitive(not auto)
        self._rpm_update()

    def _rpm_update(self) -> None:
        for idx, lab in self._rpm_widgets.items():
            spec = self._state.get(idx, {})
            rpm = rpm_for(idx, spec.get("pwm", 0)) if not spec.get("auto") else "auto"
            lab.set_label(f"{rpm} rpm")

    def _on_key(self, _win: Any, event: Any) -> bool:
        Gdk = self._Gdk
        key = Gdk.keyval_name(event.keyval)
        if key in ("Up", "Down"):
            idx = self._focused_fan()
            if idx is not None:
                adj = self._slider_widgets[idx][1]
                adj.set_value(adj.get_value() + (1 if key == "Up" else -1))
                self._on_slider(None, adj, idx)
            return True
        if key in ("Left", "Right"):
            self._cycle_focus()
            return True
        if key in ("q", "Q", "Escape"):
            self._exit()
        return False

    def _focused_fan(self) -> int | None:
        for idx in (1, 3):
            w = self._slider_widgets.get(idx)
            if w and w[0].has_focus():
                return idx
        return None

    def _cycle_focus(self) -> None:
        widgets = list(self._slider_widgets.values())
        if not widgets:
            return
        cur = next((i for i, w in enumerate(widgets) if w[0].has_focus()), -1)
        nxt = (cur + 1) % len(widgets)
        widgets[nxt][0].grab_focus()

    def _show_popup(self) -> None:
        if self._win is None:
            self._build_popup()
        win = cast(Any, self._win)
        win.present()
        # position near cursor
        scr = win.get_screen()
        if scr:
            try:
                x, y, _ = self._Gdk.Screen.get_pointer(scr)
                win.move(int(x) - 160, int(y) - 160)
            except Exception:
                pass
        win.grab_focus()
        # focus first slider
        if self._slider_widgets:
            first = next(iter(self._slider_widgets.values()))
            first[0].grab_focus()

    def _build_menu(self) -> Any:
        Gtk = self._Gtk
        menu = Gtk.Menu()

        open_item = Gtk.MenuItem.new_with_label("Open Sliders")
        open_item.connect("activate", lambda *_: self._show_popup())
        menu.append(open_item)
        menu.append(Gtk.SeparatorMenuItem())

        for name, label in [("off", "Preset: Off"), ("silent", "Preset: Silent"),
                            ("max", "Preset: Max"), ("cpu", "Preset: CPU Max/GPU Off"),
                            ("gpu", "Preset: GPU Max/CPU Off")]:
            item = Gtk.MenuItem.new_with_label(label)
            item.connect("activate", lambda *_, n=name: self._apply_preset(n), name)
            menu.append(item)

        menu.append(Gtk.SeparatorMenuItem())

        auto_item = Gtk.MenuItem.new_with_label("All Auto")
        auto_item.connect("activate", lambda *_: self._apply_preset("auto"))
        menu.append(auto_item)

        menu.append(Gtk.SeparatorMenuItem())

        quit_item = Gtk.MenuItem.new_with_label("Quit")
        quit_item.connect("activate", lambda *_: self._exit())
        menu.append(quit_item)
        menu.show_all()
        return menu

    def _apply_preset(self, name: str) -> None:
        if name == "auto":
            for idx in (1, 3):
                self._state[idx] = {"pwm": 0, "auto": True}
        else:
            p1, p3 = PRESETS[name]
            self._state[1] = {"pwm": p1, "auto": False}
            self._state[3] = {"pwm": p3, "auto": False}
        save_desired(self._state)
        self._apply_all()
        for idx in (1, 3):
            s = self._state[idx]
            if idx in self._auto_widgets:
                self._auto_widgets[idx].set_active(s["auto"])
                if idx in self._slider_widgets:
                    self._slider_widgets[idx][0].set_sensitive(not s["auto"])
                    self._slider_widgets[idx][1].set_value(s["pwm"])
        self._rpm_update()
        if self._win:
            self._win.present()

    def _on_activate(self, app: Any) -> None:
        app.hold()
        if self._status_icon is not None:
            return
        XApp, GLib = require_xapp()
        from fan_control.gui.runtime import ensure_gtk3

        ensure_gtk3()
        self._GLib = GLib
        self._status_icon = XApp.StatusIcon()
        self._status_icon.set_name("fan-control-slider")
        self._status_icon.set_icon_name(self._icon_name())
        self._status_icon.set_tooltip_text("Fan Control · sliders")
        self._status_icon.set_secondary_menu(self._build_menu())
        self._status_icon.connect("activate", self._on_activate_icon)
        self._status_icon.set_visible(True)
        GLib.timeout_add(2000, self._update_tooltip)

    def _on_activate_icon(self, _icon: Any, _button: int, _time: int) -> None:
        self._show_popup()

    def _update_tooltip(self) -> bool:
        if self._tooltip_refreshing or self._GLib is None:
            return True
        self._tooltip_refreshing = True
        state_snapshot = {k: dict(v) for k, v in self._state.items()}

        def work() -> None:
            from fan_control.gui.async_util import run_idle_once

            try:
                fans = discover()
                if fans:
                    parts = []
                    for f in fans:
                        idx = f["index"]
                        spec = state_snapshot.get(idx, {})
                        val = f"{spec.get('pwm', '?')}" if not spec.get("auto") else "auto"
                        parts.append(f"fan{idx}: {val}")
                    tooltip = f"Fan Control · {', '.join(parts)}"
                else:
                    tooltip = "Fan Control · no fans"
            except Exception:
                tooltip = "Fan Control"

            def done() -> bool:
                try:
                    if self._status_icon is not None:
                        self._status_icon.set_tooltip_text(tooltip)
                except Exception:
                    pass
                self._tooltip_refreshing = False
                return False

            run_idle_once(done)

        threading.Thread(target=work, daemon=True).start()
        return True

    def run(self, argv=None) -> int:
        _, Gtk, Gdk, Gio = require_gtk()
        self._Gtk = Gtk
        self._Gdk = Gdk
        self._Gio = Gio

        app = Gtk.Application(
            application_id="org.fan_control.slider",
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        app.connect("activate", self._on_activate)
        return int(app.run(argv if argv is not None else sys.argv))


def main(argv=None) -> None:
    from fan_control.gui.single import ensure_single
    if "--once" not in (argv or sys.argv) and not ensure_single("slider"):
        print("fan-control-slider: already running, exiting", file=sys.stderr)
        raise SystemExit(0)
    if "--once" in (argv or sys.argv):
        state = load_desired()
        for idx, spec in reversed(state.items()):
            apply_fan(idx, spec["pwm"], spec["auto"])
        return
    try:
        FanSliderTray().run(argv)
    except SystemExit:
        raise
    except Exception as exc:
        print(f"fan-control-slider: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
