"""Fan Control TUI — Crush-inspired Charmtone Pantera interface."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from pathlib import Path

from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Resize
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import (
    Button,
    Input,
    Label,
    Select,
    Sparkline,
    Static,
)
from textual_plotext import PlotextPlot

from . import config, hardware, intent
from .paths import repo_root
from .socket_server import CommandHandler, serve
from .ui import (
    BRAND_A,
    BRAND_B,
    COMPACT_HEIGHT,
    COMPACT_WIDTH,
    DANGER,
    FG_FAINT,
    FG_MUTED,
    SUCCESS,
    WARN,
    CpuGpuPanel,
    FanBar,
    FanDetail,
    FanPanel,
    HelpFooter,
    Sidebar,
    TempRow,
    _c,
    section_header,
)

# Re-exports for callers/tests that historically imported widgets from app
__all__ = [
    "FanControlApp",
    "TempRow",
    "FanBar",
    "FanPanel",
    "FanDetail",
    "CpuGpuPanel",
    "Sidebar",
    "HelpFooter",
    "SaveProfileScreen",
    "LoadProfileScreen",
    "AdaptiveScreen",
    "main",
]

CSS_PATH = Path(__file__).parent / "ui" / "styles.tcss"


# Socket actions exposed to fan-cli. Keys must cover cli.CANONICAL_ACTIONS;
# values are FanControlApp method names. Aliases from cli.ALIASES resolve
# to these canonical names on both ends (old clients may still send fan2_*).
SOCKET_ACTION_METHODS = {
    "status": "_cmd_status",
    "fan1_off": "_cmd_fan1_off",
    "fan1_max": "_cmd_fan1_max",
    "fan3_off": "_cmd_fan3_off",
    "fan3_max": "_cmd_fan3_max",
    "all_off": "_cmd_all_off",
    "all_max": "_cmd_all_max",
    "balance": "_cmd_balance",
    "panic": "_cmd_panic",
    "cpu_state": "_cmd_cpu_state",
    "turbo_on": "_cmd_turbo_on",
    "turbo_off": "_cmd_turbo_off",
    "cpu_cap": "_cmd_cpu_cap",
    "cpu_cool": "_cmd_cpu_cool",
    "cpu_full": "_cmd_cpu_full",
    "adaptive_status": "_cmd_adaptive_status",
    "adaptive_start": "_cmd_adaptive_start",
    "adaptive_stop": "_cmd_adaptive_stop",
    # Deprecated aliases (fan2 never existed on m15 R2 hardware).
    "fan2_off": "_cmd_fan3_off",
    "fan2_max": "_cmd_fan3_max",
    "cpu_off": "_cmd_fan1_off",
    "cpu_max": "_cmd_fan1_max",
    "gpu_off": "_cmd_fan3_off",
    "gpu_max": "_cmd_fan3_max",
    "video_off": "_cmd_fan3_off",
    "video_max": "_cmd_fan3_max",
    "processor_off": "_cmd_fan1_off",
    "processor_max": "_cmd_fan1_max",
}


class FanControlApp(App):

    TITLE = ""
    SUB_TITLE = ""
    CSS_PATH = CSS_PATH

    BINDINGS = [
        Binding("q", "quit", "quit"),
        Binding("r", "refresh", "refresh", show=True),
        Binding("left", "fan_prev", "◀", show=True),
        Binding("right", "fan_next", "▶", show=True),
        Binding("up", "fan_up", "↑", show=True),
        Binding("down", "fan_down", "↓", show=True),
        Binding("s", "save_profile", "save", show=True),
        Binding("l", "load_profile", "load", show=True),
        Binding("1", "fan1_off", "fan1 off", show=False),
        Binding("2", "fan1_max", "fan1 max", show=False),
        Binding("3", "fan3_off", "fan3 off", show=False),
        Binding("4", "fan3_max", "fan3 max", show=False),
        Binding("0", "all_off", "all off", show=False),
        Binding("9", "all_max", "all max", show=False),
        Binding("b", "balance", "auto", show=True),
        Binding("x", "emergency_off", "panic", show=True),
        Binding("t", "toggle_turbo", "turbo", show=True),
        Binding("bracketleft", "cpu_cap_down", "cpu cap −", show=False),
        Binding("bracketright", "cpu_cap_up", "cpu cap +", show=False),
        Binding("m", "show_modprobe", "modprobe cmd", show=False),
        Binding("a", "show_adaptive", "adaptive", show=True),
    ]

    hwmon: reactive[str] = reactive("")
    _temp_history: reactive[list[float]] = reactive(list)
    _fan_rpm_history: reactive[dict[int, deque]] = reactive(dict)
    _compact: reactive[bool] = reactive(False)

    def compose(self) -> ComposeResult:
        yield Static("", id="compact-header")
        with Horizontal(id="body"):
            with VerticalScroll(id="main"):
                yield Static("", id="temps-label", classes="section-header")
                yield VerticalScroll(id="temps")
                yield Sparkline([], summary_function=max, id="sparkline-box")
                yield Static("", id="fans-label", classes="section-header")
                with Horizontal(id="fan-area"):
                    yield FanPanel(id="fan-bars")
                    yield FanDetail(id="fan-detail")
                yield Static("", id="clocks-label", classes="section-header")
                yield CpuGpuPanel(id="clocks-panel")
                yield Static("", id="chart-label", classes="section-header")
                yield PlotextPlot(id="fan-chart")
            yield Sidebar(id="sidebar")
        yield Static("", id="status-line")
        yield HelpFooter(id="help-footer")

    # ── lifecycle ──

    def on_mount(self) -> None:
        self._status_sticky_until = 0.0
        self._timer: Timer = self.set_interval(2.0, self._tick)
        self._apply_compact(self.size.width, self.size.height)
        self._update_section_headers()
        self._tick()

        self._fan_rpm_history = {1: deque(maxlen=60), 3: deque(maxlen=60)}

        self._handler = CommandHandler()
        for action, method in SOCKET_ACTION_METHODS.items():
            self._handler.register(action, getattr(self, method))
        self._server_task = asyncio.create_task(serve(self._handler))

    def on_resize(self, event: Resize) -> None:
        self._apply_compact(event.size.width, event.size.height)
        self._update_section_headers()

    def _apply_compact(self, width: int, height: int) -> None:
        compact = width < COMPACT_WIDTH or height < COMPACT_HEIGHT
        self._compact = compact
        sidebar = self.query_one("#sidebar", Sidebar)
        header = self.query_one("#compact-header", Static)
        if compact:
            sidebar.add_class("compact-hidden")
            header.add_class("visible")
            header.update(
                f"{_c(BRAND_A, 'FAN')} {_c(BRAND_B, 'CTRL')}"
                f"  {_c(FG_MUTED, '·')}  {_c(FG_FAINT, 'compact')}"
            )
        else:
            sidebar.remove_class("compact-hidden")
            header.remove_class("visible")
            header.update("")

    def _main_width(self) -> int:
        try:
            main = self.query_one("#main")
            return max(20, main.size.width)
        except Exception:
            return max(20, self.size.width - (0 if self._compact else 32) - 4)

    def _update_section_headers(self) -> None:
        w = self._main_width()
        with contextlib.suppress(Exception):
            self.query_one("#temps-label", Static).update(
                section_header("temperatures", w)
            )
            self.query_one("#fans-label", Static).update(
                section_header("fans  ← → select · ↑ ↓ speed", w)
            )
            self.query_one("#clocks-label", Static).update(
                section_header("clocks  t turbo · [ ] cpu cap", w)
            )
            self.query_one("#chart-label", Static).update(
                section_header("fan rpm history", w)
            )

    # ── socket commands (unchanged behavior) ──

    def _cmd_status(self) -> str:
        s = hardware.discover()
        return f"{len(s.fans)} fans, {len(s.temperatures)} sensors, hwmon={s.hwmon_path}"

    def _cmd_fan1_off(self) -> str:
        if h := self._require():
            hardware.set_fan_off(h, 1)
            return "fan1 off"
        return "no hwmon"

    def _cmd_fan1_max(self) -> str:
        if h := self._require():
            hardware.set_fan_max(h, 1)
            return "fan1 max"
        return "no hwmon"

    def _cmd_fan3_off(self) -> str:
        if h := self._require():
            hardware.set_fan_off(h, 3)
            return "fan3 off"
        return "no hwmon"

    def _cmd_fan3_max(self) -> str:
        if h := self._require():
            hardware.set_fan_max(h, 3)
            return "fan3 max"
        return "no hwmon"

    def _cmd_all_off(self) -> str:
        if h := self._require():
            hardware.apply_fans(h, {1: 0, 3: 0})
            return "all off"
        return "no hwmon"

    def _cmd_all_max(self) -> str:
        if h := self._require():
            hardware.set_fan_max(h, 1)
            hardware.set_fan_max(h, 3)
            return "all max"
        return "no hwmon"

    def _cmd_balance(self) -> str:
        if h := self._require():
            hardware.set_auto(h, 1)
            hardware.set_auto(h, 3)
            return "auto/balanced"
        return "no hwmon"

    def _cmd_panic(self) -> str:
        if h := self._require():
            hardware.apply_fans(h, {1: 0, 3: 0})
            return "panic off"
        return "no hwmon"

    def _cmd_cpu_state(self) -> str:
        cpu = hardware.get_cpu_state()
        return (
            f"governor={cpu.governor} cur={cpu.cur_freq_khz}kHz "
            f"cap={cpu.max_perf_pct}% no_turbo={cpu.no_turbo}"
        )

    def _cmd_turbo_on(self) -> str:
        if hardware.set_cpu_no_turbo(False):
            config.append_log("turbo ON")
            return "turbo on"
        return "failed (root required?)"

    def _cmd_turbo_off(self) -> str:
        if hardware.set_cpu_no_turbo(True):
            config.append_log("turbo OFF")
            return "turbo off"
        return "failed (root required?)"

    def _cmd_cpu_cap(self, pct: int = 100) -> str:
        pct = max(10, min(100, int(pct)))
        if hardware.set_cpu_max_perf_pct(pct):
            config.append_log(f"cpu cap {pct}%")
            return f"cpu cap {pct}%"
        return "failed (root required?)"

    def _cmd_cpu_cool(self) -> str:
        ok1 = hardware.set_cpu_no_turbo(True)
        ok2 = hardware.set_cpu_max_perf_pct(50)
        if ok1 and ok2:
            config.append_log("cpu cool mode (cap 50%, turbo off)")
            return "cool mode: cap 50%, turbo off"
        return "failed (root required?)"

    def _cmd_cpu_full(self) -> str:
        ok1 = hardware.set_cpu_no_turbo(False)
        ok2 = hardware.set_cpu_max_perf_pct(100)
        if ok1 and ok2:
            config.append_log("cpu full speed (cap 100%, turbo on)")
            return "full speed: cap 100%, turbo on"
        return "failed (root required?)"

    def _cmd_adaptive_status(self) -> str:
        state = config.get_adaptive_state()
        if not state:
            return "adaptive: not running"
        s = state.get("state", "?")
        pwm = state.get("pwm", 0)
        temp = state.get("temp", 0)
        grind = state.get("grind_count", 0)
        mean_rpm = state.get("mean_rpm", 0)
        return (
            f"adaptive: state={s} pwm={pwm} rpm={int(mean_rpm)} "
            f"temp={temp:.0f}°C grinds={grind}"
        )

    def _cmd_adaptive_start(self) -> str:
        import subprocess

        cfg = config.load_adaptive_config()
        script = str(repo_root() / "scripts" / "fan_adaptive.py")
        cmd = [
            "sudo", "nohup", "python3", script,
            "--fan", str(cfg.fan_index),
            "--target-pwm", str(cfg.target_pwm),
            "--variance-threshold", str(cfg.variance_threshold),
            "--rpm-drop-threshold", str(cfg.rpm_drop_threshold),
            "--confirm-count", str(cfg.confirm_count),
            "--restart-settle", str(cfg.restart_settle),
            "--restart-step", str(cfg.restart_step),
            "--restart-interval", str(cfg.restart_interval),
            "--max-temp", str(cfg.max_temp),
            "--sample-interval", str(cfg.sample_interval),
            "--rpm-window", str(cfg.rpm_window),
        ]
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            config.append_log(
                f"adaptive started: fan{cfg.fan_index} target={cfg.target_pwm}"
            )
            return f"adaptive started: fan{cfg.fan_index} target={cfg.target_pwm}"
        except Exception as e:
            return f"adaptive start failed: {e}"

    def _cmd_adaptive_stop(self) -> str:
        import subprocess

        try:
            subprocess.run(
                [
                    "python3",
                    str(repo_root() / "scripts" / "fan_adaptive.py"),
                    "--stop",
                ],
                capture_output=True,
                timeout=5,
            )
            config.append_log("adaptive stopped")
            return "adaptive stopped"
        except Exception as e:
            return f"adaptive stop failed: {e}"

    def _tick(self) -> None:
        self.call_later(self._refresh)

    async def _refresh(self) -> None:
        state = hardware.discover()
        self.hwmon = state.hwmon_path
        self._update_section_headers()

        # temperatures
        box = self.query_one("#temps")
        seen: set[str] = set()
        for i, (label, temp) in enumerate(sorted(state.temperatures.items())):
            tid = f"t{i}"
            seen.add(tid)
            existing = box.query(f"#{tid}")
            if existing:
                existing.first(TempRow).update_value(label, temp)
            else:
                row = TempRow(label, temp, id=tid)
                await box.mount(row)
                row.update_value(label, temp)
        for w in box.query(TempRow):
            if w.id not in seen:
                await w.remove()

        # sparkline
        if state.temperatures:
            max_temp = max(state.temperatures.values())
            self._temp_history = list(self._temp_history) + [max_temp]
            if len(self._temp_history) > 60:
                self._temp_history = self._temp_history[-60:]
            sparkline = self.query_one("#sparkline-box", Sparkline)
            sparkline.data = self._temp_history

        # fans
        fan_panel = self.query_one("#fan-bars", FanPanel)
        fan_panel.update_fans(state.fans)

        detail = self.query_one("#fan-detail", FanDetail)
        detail.update_detail(fan_panel.get_selected(), state.hwmon_path)

        cpu = hardware.get_cpu_state()
        gpu = hardware.get_nvidia_state()
        self.query_one("#clocks-panel", CpuGpuPanel).update_state(cpu, gpu)

        if state.fans:
            for fan in state.fans:
                if fan.index not in self._fan_rpm_history:
                    self._fan_rpm_history[fan.index] = deque(maxlen=60)
                self._fan_rpm_history[fan.index].append(fan.rpm)
            self._update_chart()

        # sidebar
        sidebar = self.query_one("#sidebar", Sidebar)
        sidebar.update_meta(state.hwmon_path)
        adaptive = config.get_adaptive_state()
        sidebar.update_status(
            module_loaded=state.module_loaded,
            adaptive_running=bool(adaptive),
            turbo_on=not bool(cpu.no_turbo),
            sensor_count=len(state.temperatures),
            fan_count=len(state.fans),
        )
        sidebar.update_fans_summary(state.fans)

        # compact header status fold-in
        if self._compact:
            mod = "mod●" if state.module_loaded else "mod○"
            self.query_one("#compact-header", Static).update(
                f"{_c(BRAND_A, 'FAN')} {_c(BRAND_B, 'CTRL')}"
                f"  {_c(FG_MUTED, '·')}  {_c(SUCCESS if state.module_loaded else WARN, mod)}"
                f"  {_c(FG_FAINT, f'{len(state.fans)}f {len(state.temperatures)}s')}"
            )

        # dim status line (ephemeral + summary)
        if not state.module_loaded:
            self._status(
                f"{_c(WARN, 'dell_smm_hwmon not loaded')}"
                f"  {_c(FG_MUTED, '·')}"
                f" {_c(FG_FAINT, 'run [sudo modprobe dell_smm_hwmon force=1]')}"
                f"  {_c(FG_MUTED, '·')}"
                f" {_c(SUCCESS, f'{len(state.temperatures)} sensors')}",
            )
        elif not state.fans:
            self._status(
                f"{_c(WARN, 'no fans found')}"
                f"  {_c(FG_MUTED, '·')}"
                f" {_c(SUCCESS, f'{len(state.temperatures)} sensors')}",
            )
        else:
            self._status(
                f"{_c(FG_MUTED, state.hwmon_path)}"
                f"  {_c(FG_MUTED, '·')}  "
                f"{_c(SUCCESS, f'{len(state.fans)} fans')}"
                f"  {_c(FG_MUTED, '·')}  "
                f"{_c(FG_FAINT, f'{len(state.temperatures)} sensors')}",
            )

    def _update_chart(self) -> None:
        """Update the plotext chart with fan RPM history."""
        try:
            chart = self.query_one("#fan-chart", PlotextPlot)
            plt = chart.plt
            plt.clear_data()
            plt.clear_figure()

            # Apply series colors (Charple / Dolly) — fix unused color map
            colors = {1: BRAND_B, 3: BRAND_A}
            labels = {1: "fan1", 3: "fan3"}

            for idx, history in self._fan_rpm_history.items():
                if not history:
                    continue
                color = colors.get(idx, BRAND_B)
                label = labels.get(idx, f"fan{idx}")
                try:
                    plt.plot(list(history), label=label, color=color)
                except TypeError:
                    plt.plot(list(history), label=label)

            plt.title("Fan RPM")
            try:
                plt.theme("dark")
            except Exception:
                with contextlib.suppress(Exception):
                    plt.theme("textual-design-dark")
            plt.xlabel("time")
            plt.ylabel("rpm")
        except Exception:
            pass

    # ── actions ──

    def _require(self) -> str | None:
        if not self.hwmon:
            self._status("no hwmon — is the module loaded?", DANGER)
            return None
        return self.hwmon

    def _snap(self) -> None:
        if not self.hwmon:
            return
        s = hardware.discover()
        config.save_state(
            fans=[
                {
                    "index": f.index,
                    "pwm": f.pwm,
                    "pwm_enable": f.pwm_enable,
                    "rpm": f.rpm,
                }
                for f in s.fans
            ],
            temperatures=s.temperatures,
        )

    def action_refresh(self) -> None:
        self.call_later(self._refresh)

    def action_show_modprobe(self) -> None:
        self._status(
            f"{_c(FG_MUTED, 'Open another terminal and run:')}"
            f"  {_c(SUCCESS, 'sudo modprobe dell_smm_hwmon force=1')}"
            f"  {_c(FG_MUTED, '· then press r to refresh')}",
        )

    def action_show_adaptive(self) -> None:
        self.push_screen(AdaptiveScreen())

    def action_fan1_off(self) -> None:
        if h := self._require():
            self._snap()
            try:
                intent.commit({1: 0, 3: -1})
            except intent.IntentRefused as e:
                self._status(str(e), DANGER, sticky=True)
                return
            except (OSError, PermissionError) as e:
                self._status(f"intent not saved: {e}", DANGER, sticky=True)
            hardware.set_fan_off(h, 1)
            config.append_log("fan1 off")
            self.call_later(self._refresh)

    def action_fan1_max(self) -> None:
        if h := self._require():
            self._snap()
            try:
                intent.commit({1: 255, 3: -1})
            except (intent.IntentRefused, OSError, PermissionError) as e:
                self._status(f"intent: {e}", WARN, sticky=True)
            hardware.set_fan_max(h, 1)
            config.append_log("fan1 max")
            self.call_later(self._refresh)

    def action_fan3_off(self) -> None:
        if h := self._require():
            self._snap()
            # Record intent so the root enforcer holds GPU-off across EC reverts.
            try:
                intent.commit({1: 255, 3: 0})
            except (intent.IntentRefused, OSError, PermissionError) as e:
                self._status(f"intent: {e}", WARN, sticky=True)
            # Profile apply: on-fans first (CPU max), then GPU off.
            hardware.apply_fans(h, {1: 255, 3: 0})
            config.append_log("gpu off (hold)")
            self.call_later(self._refresh)

    def action_fan3_max(self) -> None:
        if h := self._require():
            self._snap()
            try:
                intent.commit({1: -1, 3: 255})
            except (intent.IntentRefused, OSError, PermissionError) as e:
                self._status(f"intent: {e}", WARN, sticky=True)
            hardware.set_fan_max(h, 3)
            config.append_log("fan3 max")
            self.call_later(self._refresh)

    def action_fan_prev(self) -> None:
        fan_panel = self.query_one("#fan-bars", FanPanel)
        fan_panel.select_prev()
        self._update_detail()

    def action_fan_next(self) -> None:
        fan_panel = self.query_one("#fan-bars", FanPanel)
        fan_panel.select_next()
        self._update_detail()

    def action_fan_up(self) -> None:
        """Increase selected fan speed by 10%."""
        if h := self._require():
            fan_panel = self.query_one("#fan-bars", FanPanel)
            sel = fan_panel.get_selected()
            if not sel:
                return
            self._snap()
            new_pwm = min(sel["pwm"] + 26, sel["pwm_max"])
            hardware.set_manual(h, sel["index"], True)
            hardware.set_pwm(h, sel["index"], new_pwm)
            # Record intent so the enforcer holds the change across EC reverts.
            try:
                current = intent.load()
                target = {i: it.duty for i, it in current.items()}
                target[sel["index"]] = new_pwm
                intent.commit(target)
            except intent.IntentRefused:
                pass
            config.append_log(f"{sel['label']} → {new_pwm}")
            self.call_later(self._refresh)

    def action_fan_down(self) -> None:
        """Decrease selected fan speed by 10%."""
        if h := self._require():
            fan_panel = self.query_one("#fan-bars", FanPanel)
            sel = fan_panel.get_selected()
            if not sel:
                return
            self._snap()
            new_pwm = max(sel["pwm"] - 26, 0)
            hardware.set_manual(h, sel["index"], True)
            hardware.set_pwm(h, sel["index"], new_pwm)
            try:
                current = intent.load()
                target = {i: it.duty for i, it in current.items()}
                target[sel["index"]] = new_pwm
                intent.commit(target)
            except intent.IntentRefused:
                pass
            config.append_log(f"{sel['label']} → {new_pwm}")
            self.call_later(self._refresh)

    def _update_detail(self) -> None:
        fan_panel = self.query_one("#fan-bars", FanPanel)
        detail = self.query_one("#fan-detail", FanDetail)
        detail.update_detail(fan_panel.get_selected(), self.hwmon)

    def action_all_off(self) -> None:
        if h := self._require():
            self._snap()
            hardware.apply_fans(h, {1: 0, 3: 0})
            config.append_log("ALL off")
            self.call_later(self._refresh)

    def action_all_max(self) -> None:
        if h := self._require():
            self._snap()
            hardware.set_fan_max(h, 1)
            hardware.set_fan_max(h, 3)
            try:
                intent.commit({1: 255, 3: 255})
            except (intent.IntentRefused, OSError, PermissionError) as e:
                self._status(f"intent: {e}", WARN, sticky=True)
            config.append_log("ALL max")
            self.call_later(self._refresh)

    def action_balance(self) -> None:
        if h := self._require():
            self._snap()
            hardware.set_auto(h, 1)
            hardware.set_auto(h, 3)
            try:
                intent.commit({1: -1, 3: -1})
            except (intent.IntentRefused, OSError, PermissionError) as e:
                self._status(f"intent: {e}", WARN, sticky=True)
            config.append_log("auto/balanced")
            self.call_later(self._refresh)

    def action_emergency_off(self) -> None:
        if h := self._require():
            self._snap()
            hardware.apply_fans(h, {1: 0, 3: 0})
            config.append_log("*** EMERGENCY OFF ***")
            self.call_later(self._refresh)

    def action_toggle_turbo(self) -> None:
        cpu = hardware.get_cpu_state()
        new_state = not bool(cpu.no_turbo)
        if hardware.set_cpu_no_turbo(new_state):
            config.append_log(f"turbo {'off' if new_state else 'on'}")
            self._status(
                f"turbo {_c(SUCCESS, 'OFF') if new_state else _c(WARN, 'ON')}",
            )
            self.call_later(self._refresh)
        else:
            self._status(
                "write failed — root needed? run TUI via sudo or add udev rule",
                DANGER,
            )

    def action_cpu_cap_down(self) -> None:
        cpu = hardware.get_cpu_state()
        new_pct = max(20, cpu.max_perf_pct - 10)
        if hardware.set_cpu_max_perf_pct(new_pct):
            config.append_log(f"cpu cap {new_pct}%")
            self._status(f"cpu cap {_c(SUCCESS, f'{new_pct}%')}")
            self.call_later(self._refresh)
        else:
            self._status("write failed — root needed? run TUI via sudo", DANGER)

    def action_cpu_cap_up(self) -> None:
        cpu = hardware.get_cpu_state()
        new_pct = min(100, cpu.max_perf_pct + 10)
        if hardware.set_cpu_max_perf_pct(new_pct):
            config.append_log(f"cpu cap {new_pct}%")
            self._status(f"cpu cap {_c(SUCCESS, f'{new_pct}%')}")
            self.call_later(self._refresh)
        else:
            self._status("write failed — root needed? run TUI via sudo", DANGER)

    def action_save_profile(self) -> None:
        self.push_screen(SaveProfileScreen())

    def action_load_profile(self) -> None:
        self.push_screen(LoadProfileScreen())

    def _apply_profile_cpu_gpu(self, profile: config.Profile) -> list[str]:
        """Apply a profile's CPU/GPU clock settings. Returns status messages."""
        msgs: list[str] = []
        if profile.cpu_no_turbo is not None:
            if hardware.set_cpu_no_turbo(profile.cpu_no_turbo):
                msgs.append(f"turbo {'off' if profile.cpu_no_turbo else 'on'}")
        if profile.cpu_max_perf_pct is not None:
            pct = max(10, min(100, profile.cpu_max_perf_pct))
            if hardware.set_cpu_max_perf_pct(pct):
                msgs.append(f"cpu cap {pct}%")
        if profile.gpu_power_cap_w is not None:
            if hardware.set_nvidia_power_limit(profile.gpu_power_cap_w):
                msgs.append(f"gpu power {profile.gpu_power_cap_w}W")
        return msgs

    @on(Select.Changed, "#profile-select")
    def _on_select(self, event: Select.Changed) -> None:
        name = event.value
        if not isinstance(name, str):
            return
        profile = config.load_profile(name)
        if not profile:
            self._status(f"profile not found: {name}", DANGER, sticky=True)
            return
        if not self.hwmon:
            self._status(
                f"{_c(WARN, 'cannot apply profile')}"
                f"  {_c(FG_MUTED, '·')}"
                f" {_c(FG_FAINT, 'dell_smm_hwmon not loaded — press m for instructions')}",
                sticky=True,
            )
            self.query_one("#profile-select", Select).clear()
            return
        if h := self._require():
            self._snap()
            fans, notes, refusal = config.check_profile_safety(profile.fans)
            if refusal:
                self._status(refusal, DANGER, sticky=True)
                self.query_one("#profile-select", Select).clear()
                return
            if not hardware.apply_fans(h, fans):
                notes.append("pwm write failed (root?)")
            try:
                intent.commit(fans)
            except intent.IntentRefused as e:
                notes.append(f"intent refused: {e}")
            except (OSError, PermissionError) as e:
                notes.append(f"intent not saved: {e}")
            extra = self._apply_profile_cpu_gpu(profile)
            extra_txt = (
                f"  ·  {_c(FG_MUTED, ' + '.join(extra + notes))}" if extra or notes else ""
            )
            config.append_log(f"loaded: {name}")
            self._status(f"loaded {_c(SUCCESS, name)}{extra_txt}", sticky=True)
            self.query_one("#profile-select", Select).clear()
            self.call_later(self._refresh)

    def _status(
        self,
        text: str,
        color: str = FG_MUTED,
        *,
        sticky: bool = False,
        force: bool = False,
    ) -> None:
        now = time.monotonic()
        if not force and not sticky and now < getattr(self, "_status_sticky_until", 0.0):
            return
        if sticky:
            self._status_sticky_until = now + 4.0
        elif force:
            self._status_sticky_until = 0.0
        # If text already contains markup spans, don't double-wrap
        if "[" in text and "]" in text:
            self.query_one("#status-line", Static).update(f" {text}")
        else:
            self.query_one("#status-line", Static).update(_c(color, f" {text}"))


# ── modal screens ──────────────────────────────────────────────────────────

class SaveProfileScreen(ModalScreen[None]):
    def compose(self) -> ComposeResult:
        with Vertical(id="save-box"):
            yield Label(_c(FG_FAINT, "save profile"))
            yield Label(_c(FG_MUTED, "name:"), id="save-lbl")
            yield Input(placeholder="untitled", id="save-name")
            with Horizontal():
                yield Button("save", variant="primary", id="do-save")
                yield Button("cancel", variant="default", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss()
            return
        name = self.query_one("#save-name", Input).value.strip()
        if not name:
            self.query_one("#save-lbl", Label).update(_c(DANGER, "name required"))
            return
        app: FanControlApp = self.app  # type: ignore[assignment]
        if not app.hwmon:
            self.dismiss()
            return
        s = hardware.discover()
        cpu = hardware.get_cpu_state()
        config.save_profile(
            name,
            {f.index: f.pwm for f in s.fans},
            "saved from TUI",
            cpu_max_perf_pct=cpu.max_perf_pct,
            cpu_no_turbo=bool(cpu.no_turbo),
        )
        config.append_log(f"profile saved: {name}")
        app._status(f"saved {_c(SUCCESS, name)}", sticky=True)
        with contextlib.suppress(Exception):
            app.query_one("#sidebar", Sidebar).refresh_profiles()
        self.dismiss()


class LoadProfileScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape", "dismiss")]

    def compose(self) -> ComposeResult:
        with Vertical(id="load-box"):
            yield Label(_c(FG_FAINT, "load profile"))
            for i, p in enumerate(config.list_profiles()):
                tag = f"  {_c(FG_FAINT, 'builtin')}" if p.builtin else ""
                safe_id = f"p-{i}"
                yield Button(
                    f"{_c(SUCCESS, p.name)}{tag}",
                    id=safe_id,
                )
            yield Button(_c(FG_MUTED, "cancel"), id="cancel-load")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        if btn_id == "cancel-load":
            self.dismiss()
            return
        try:
            idx = int(btn_id.removeprefix("p-"))
        except ValueError:
            self.dismiss()
            return
        profiles = config.list_profiles()
        if idx >= len(profiles):
            self.dismiss()
            return
        name = profiles[idx].name
        profile = config.load_profile(name)
        if not profile:
            self.dismiss()
            return
        app: FanControlApp = self.app  # type: ignore[assignment]
        if not app.hwmon:
            app._status(
                f"{_c(WARN, 'cannot apply profile')}"
                f"  {_c(FG_MUTED, '·')}"
                f" {_c(FG_FAINT, 'dell_smm_hwmon not loaded')}",
                sticky=True,
            )
            self.dismiss()
            return
        app._snap()
        fans, notes, refusal = config.check_profile_safety(profile.fans)
        if refusal:
            app._status(refusal, DANGER, sticky=True)
            self.dismiss()
            return
        if not hardware.apply_fans(app.hwmon, fans):
            notes.append("pwm write failed (root?)")
        try:
            intent.commit(fans)
        except intent.IntentRefused as e:
            notes.append(f"intent refused: {e}")
        except (OSError, PermissionError) as e:
            notes.append(f"intent not saved: {e}")
        extra = app._apply_profile_cpu_gpu(profile)
        extra_txt = f" · {' + '.join(extra + notes)}" if extra or notes else ""
        config.append_log(f"loaded: {name}")
        app._status(f"loaded {_c(SUCCESS, name)}{extra_txt}", sticky=True)
        self.dismiss()
        app.call_later(app._refresh)


class AdaptiveScreen(ModalScreen[None]):
    """Modal for configuring and controlling fan_adaptive."""

    BINDINGS = [Binding("escape", "dismiss")]

    def compose(self) -> ComposeResult:
        cfg = config.load_adaptive_config()
        with Vertical(id="adaptive-box"):
            yield Label(
                _c(FG_FAINT, "adaptive fan controller — circuit breaker"),
                id="adaptive-title",
            )
            yield Static(self._status_text(), id="adaptive-status")

            yield Label(_c(FG_FAINT, " detection"), classes="adaptive-section")
            with Horizontal(classes="adaptive-row"):
                yield Label("variance threshold:")
                yield Input(value=str(cfg.variance_threshold), id="cfg-variance")
            with Horizontal(classes="adaptive-row"):
                yield Label("rpm drop threshold (%):")
                yield Input(
                    value=str(int(cfg.rpm_drop_threshold * 100)), id="cfg-rpm-drop"
                )
            with Horizontal(classes="adaptive-row"):
                yield Label("confirm count:")
                yield Input(value=str(cfg.confirm_count), id="cfg-confirm")

            yield Label(_c(FG_FAINT, " restart"), classes="adaptive-section")
            with Horizontal(classes="adaptive-row"):
                yield Label("settle time (s):")
                yield Input(value=str(cfg.restart_settle), id="cfg-settle")
            with Horizontal(classes="adaptive-row"):
                yield Label("restart step (pwm):")
                yield Input(value=str(cfg.restart_step), id="cfg-restart-step")
            with Horizontal(classes="adaptive-row"):
                yield Label("restart interval (s):")
                yield Input(
                    value=str(cfg.restart_interval), id="cfg-restart-interval"
                )

            yield Label(_c(FG_FAINT, " safety"), classes="adaptive-section")
            with Horizontal(classes="adaptive-row"):
                yield Label("target pwm:")
                yield Input(value=str(cfg.target_pwm), id="cfg-target-pwm")
            with Horizontal(classes="adaptive-row"):
                yield Label("max temp (°C):")
                yield Input(value=str(cfg.max_temp), id="cfg-max-temp")
            with Horizontal(classes="adaptive-row"):
                yield Label("sample interval (s):")
                yield Input(value=str(cfg.sample_interval), id="cfg-sample")
            with Horizontal(classes="adaptive-row"):
                yield Label("fan index:")
                yield Input(value=str(cfg.fan_index), id="cfg-fan")

            with Horizontal(id="adaptive-buttons"):
                yield Button("start", variant="primary", id="btn-start")
                yield Button("stop", variant="warning", id="btn-stop")
                yield Button("save", variant="success", id="btn-save")
                yield Button("cancel", variant="default", id="btn-cancel")

    def _status_text(self) -> str:
        state = config.get_adaptive_state()
        if not state:
            return f"  {_c(FG_FAINT, 'not running')}"
        s = state.get("state", "?")
        pwm = state.get("pwm", 0)
        temp = state.get("temp", 0)
        grind = state.get("grind_count", 0)
        cons = state.get("consecutive_grinds", 0)
        mean_rpm = state.get("mean_rpm", 0)
        var = state.get("variance", 0)

        if s == "NORMAL":
            scol = SUCCESS
        elif s == "GRINDING":
            scol = DANGER
        else:
            scol = WARN

        lines = [
            f"  {_c(FG_MUTED, 'state:')}    {_c(scol, s)}  "
            f"{_c(FG_MUTED, 'pwm:')} {_c(SUCCESS, str(pwm))}  "
            f"{_c(FG_MUTED, 'rpm:')} {_c(SUCCESS, str(int(mean_rpm)))}  "
            f"{_c(FG_MUTED, 'temp:')} {_c(SUCCESS, f'{temp:.0f}°C')}",
            f"  {_c(FG_MUTED, 'variance:')} {_c(SUCCESS, str(int(var)))}  "
            f"{_c(FG_MUTED, 'grinds:')} {_c(WARN, str(grind))}  "
            f"{_c(FG_MUTED, 'consecutive:')} {_c(WARN, str(cons))}",
        ]
        return "\n".join(lines)

    def _collect_config(self) -> config.AdaptiveConfig:
        def _int(widget_id: str, default: int) -> int:
            try:
                return int(self.query_one(f"#{widget_id}", Input).value.strip())
            except (ValueError, AttributeError):
                return default

        def _float(widget_id: str, default: float) -> float:
            try:
                return float(self.query_one(f"#{widget_id}", Input).value.strip())
            except (ValueError, AttributeError):
                return default

        return config.AdaptiveConfig(
            fan_index=_int("cfg-fan", 1),
            target_pwm=_int("cfg-target-pwm", 255),
            variance_threshold=_float("cfg-variance", 150000.0),
            rpm_drop_threshold=_float("cfg-rpm-drop", 25) / 100.0,
            confirm_count=_int("cfg-confirm", 3),
            restart_settle=_float("cfg-settle", 3.0),
            restart_step=_int("cfg-restart-step", 5),
            restart_interval=_float("cfg-restart-interval", 2.0),
            max_temp=_float("cfg-max-temp", 92.0),
            sample_interval=_float("cfg-sample", 0.5),
            rpm_window=20,
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        app: FanControlApp = self.app  # type: ignore[assignment]

        if event.button.id == "btn-cancel":
            self.dismiss()
            return

        if event.button.id == "btn-save":
            cfg = self._collect_config()
            config.save_adaptive_config(cfg)
            config.append_log("adaptive config saved")
            app._status(f"adaptive config {_c(SUCCESS, 'saved')}")
            return

        if event.button.id == "btn-stop":
            import subprocess

            try:
                subprocess.run(
                    [
                        "python3",
                        str(repo_root() / "scripts" / "fan_adaptive.py"),
                        "--stop",
                    ],
                    capture_output=True,
                    timeout=5,
                )
                config.append_log("adaptive controller stopped")
                app._status(f"adaptive controller {_c(WARN, 'stopped')}")
            except Exception as e:
                app._status(f"stop failed: {e}", DANGER)
            return

        if event.button.id == "btn-start":
            cfg = self._collect_config()
            config.save_adaptive_config(cfg)

            import subprocess

            script = str(repo_root() / "scripts" / "fan_adaptive.py")
            cmd = [
                "sudo", "nohup", "python3", script,
                "--fan", str(cfg.fan_index),
                "--target-pwm", str(cfg.target_pwm),
                "--variance-threshold", str(cfg.variance_threshold),
                "--rpm-drop-threshold", str(cfg.rpm_drop_threshold),
                "--confirm-count", str(cfg.confirm_count),
                "--restart-settle", str(cfg.restart_settle),
                "--restart-step", str(cfg.restart_step),
                "--restart-interval", str(cfg.restart_interval),
                "--max-temp", str(cfg.max_temp),
                "--sample-interval", str(cfg.sample_interval),
                "--rpm-window", str(cfg.rpm_window),
            ]
            try:
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                config.append_log(
                    f"adaptive started: fan{cfg.fan_index} target={cfg.target_pwm}"
                )
                app._status(f"adaptive controller {_c(SUCCESS, 'started')}")
            except Exception as e:
                app._status(f"start failed: {e}", DANGER)
            return


def main() -> None:
    config.ensure_dirs()
    FanControlApp().run()


if __name__ == "__main__":
    main()
