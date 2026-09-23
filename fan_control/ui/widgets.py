"""Main-column widgets for FAN CTRL (Crush-inspired restyle)."""

from __future__ import annotations

from textual.widgets import Static

from .theme import (
    BRAND_B,
    DANGER,
    FG,
    FG_FAINT,
    FG_MUTED,
    INFO,
    SEP,
    SUCCESS,
    WARN,
    _c,
)


class TempRow(Static):
    """Single temperature line — muted label, bright value, status tag."""

    def __init__(self, label: str = "", value: float = 0.0, **kw):
        super().__init__(**kw)
        self._label = label
        self._value = value

    def update_value(self, label: str, value: float) -> None:
        self._label = label
        self._value = value

        if value >= 90:
            col, tag = DANGER, "CRIT"
        elif value >= 75:
            col, tag = WARN, "WARM"
        else:
            col, tag = SUCCESS, "OK  "

        dots = min(int(value / 4), 40)
        bar = _c(SEP, "·" * dots)

        self.update(
            f" {_c(FG_MUTED, f'{self._label:<24s}')}"
            f"  {_c(col, f'{value:5.1f}°C')}"
            f"  {_c(col, f'[{tag}]')}"
            f"  {bar}"
        )


class FanBar(Static):
    """Single vertical fan bar with label, percentage, mode, and RPM."""

    BAR_HEIGHT = 8

    def __init__(self, fan_index: int, **kw):
        super().__init__(**kw)
        self.fan_index = fan_index
        self._rpm = 0
        self._pwm = 0
        self._pwm_max = 255
        self._mode = 0
        self._label = f"fan{fan_index}"
        self._selected = False

    def update_state(
        self, label: str, rpm: int, pwm: int, pwm_max: int, mode: int
    ) -> None:
        self._label = label
        self._rpm = rpm
        self._pwm = pwm
        self._pwm_max = pwm_max
        self._mode = mode
        self._redraw()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._redraw()

    def _redraw(self) -> None:
        mode_str = {0: "OFF", 1: "MAN", 2: "AUTO"}.get(self._mode, "?")
        if self._mode == 2:
            mcol = SUCCESS
        elif self._mode == 0:
            mcol = DANGER
        else:
            mcol = INFO

        pct = (self._pwm / self._pwm_max * 100) if self._pwm_max > 0 else 0
        filled = int(pct / 100 * self.BAR_HEIGHT)
        rcol = SUCCESS if self._rpm > 0 else FG_FAINT

        # Crush focus: left accent ▌ + brighter label (no neon ▶◀)
        if self._selected:
            accent = _c(BRAND_B, "▌")
            name = _c(FG, f"{self._label:^10s}")
        else:
            accent = " "
            name = _c(FG_MUTED, f"{self._label:^10s}")

        bar_lines: list[str] = []
        for i in range(self.BAR_HEIGHT):
            level = self.BAR_HEIGHT - 1 - i
            if level < filled:
                if pct >= 80:
                    block = _c(WARN, "██")
                elif pct >= 40:
                    block = _c(SUCCESS, "▓▓")
                else:
                    block = _c(SUCCESS, "░░")
            elif level == filled and pct > 0:
                block = _c(FG_FAINT, "▄▄")
            else:
                block = _c(SEP, "░░")
            bar_lines.append(f"  {block}")

        pct_col = SUCCESS if pct >= 50 else (INFO if pct > 0 else FG_FAINT)
        lines = [
            f"{accent}{name}",
            *bar_lines,
            f"  {_c(pct_col, f'{pct:5.0f}%'):^12s}",
            f"  {_c(mcol, f'{mode_str:^12s}')}",
            f"  {_c(rcol, f'{self._rpm:>5d} rpm'):^12s}",
        ]
        self.update("\n".join(lines))


class FanPanel(Static):
    """Container that holds FanBar widgets and manages selection."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self._selected_idx = 0
        self._fan_data: dict[int, dict] = {}

    @property
    def selected_index(self) -> int:
        return self._selected_idx

    @property
    def fan_indices(self) -> list[int]:
        return sorted(self._fan_data.keys())

    def update_fans(self, fans: list) -> None:
        """Update from hardware.FanState list."""
        self._fan_data = {
            f.index: {
                "index": f.index,
                "label": f.label,
                "rpm": f.rpm,
                "pwm": f.pwm,
                "pwm_max": f.pwm_max,
                "mode": f.pwm_enable,
            }
            for f in fans
        }

        indices = self.fan_indices
        if not indices:
            self._selected_idx = 0
            return
        if self._selected_idx not in indices:
            self._selected_idx = indices[0]

        for idx in indices:
            fid = f"fb{idx}"
            d = self._fan_data[idx]
            existing = self.query(f"#{fid}")
            if existing:
                bar = existing.first(FanBar)
                bar.update_state(
                    d["label"], d["rpm"], d["pwm"], d["pwm_max"], d["mode"]
                )
                bar.set_selected(idx == self._selected_idx)
            else:
                bar = FanBar(idx, id=fid)
                self.mount(bar)
                bar.update_state(
                    d["label"], d["rpm"], d["pwm"], d["pwm_max"], d["mode"]
                )
                bar.set_selected(idx == self._selected_idx)

        for w in self.query(FanBar):
            if w.id and w.id.startswith("fb"):
                try:
                    w_idx = int(w.id.removeprefix("fb"))
                except ValueError:
                    continue
                if w_idx not in indices:
                    w.remove()

    def select_next(self) -> None:
        indices = self.fan_indices
        if not indices:
            return
        cur = (
            indices.index(self._selected_idx)
            if self._selected_idx in indices
            else 0
        )
        self._selected_idx = indices[(cur + 1) % len(indices)]
        self._update_selection()

    def select_prev(self) -> None:
        indices = self.fan_indices
        if not indices:
            return
        cur = (
            indices.index(self._selected_idx)
            if self._selected_idx in indices
            else 0
        )
        self._selected_idx = indices[(cur - 1) % len(indices)]
        self._update_selection()

    def get_selected(self) -> dict | None:
        return self._fan_data.get(self._selected_idx)

    def _update_selection(self) -> None:
        for w in self.query(FanBar):
            if hasattr(w, "fan_index"):
                w.set_selected(w.fan_index == self._selected_idx)


class FanDetail(Static):
    """Selected fan details — no Rich Panel; left accent + muted keys."""

    def update_detail(self, data: dict | None, hwmon: str) -> None:
        if not data:
            self.update(_c(FG_FAINT, " no fan selected"))
            return

        pct = (data["pwm"] / data["pwm_max"] * 100) if data["pwm_max"] > 0 else 0
        mode_str = {0: "OFF", 1: "MANUAL", 2: "AUTO"}.get(data["mode"], "?")
        if data["mode"] == 2:
            mcol = SUCCESS
        elif data["mode"] == 0:
            mcol = DANGER
        else:
            mcol = INFO
        rcol = SUCCESS if data["rpm"] > 0 else FG_FAINT
        pct_col = SUCCESS if pct >= 50 else INFO
        pwm_val = data["pwm"]
        pwm_max = data["pwm_max"]
        rpm_val = data["rpm"]

        title = _c(BRAND_B, "▌") + _c(FG, f" {data['label']}")
        content = (
            f"{title}\n"
            f" {_c(FG_MUTED, 'name:')}    {_c(FG, data['label'])}\n"
            f" {_c(FG_MUTED, 'speed:')}   {_c(pct_col, f'{pct:.0f}%')}\n"
            f" {_c(FG_MUTED, 'pwm:')}     {_c(FG, f'{pwm_val}/{pwm_max}')}\n"
            f" {_c(FG_MUTED, 'mode:')}    {_c(mcol, mode_str)}\n"
            f" {_c(FG_MUTED, 'rpm:')}     {_c(rcol, str(rpm_val))}\n"
            f" {_c(FG_MUTED, 'hwmon:')}   {_c(FG_FAINT, hwmon)}"
        )
        self.update(content)


class CpuGpuPanel(Static):
    """CPU/GPU clock & power — section body without boxed Panel."""

    def update_state(self, cpu, gpu) -> None:
        ghz = cpu.cur_freq_khz / 1_000_000
        max_ghz = (cpu.max_freq_khz / 1_000_000) if cpu.max_freq_khz else 0
        pct = cpu.max_perf_pct

        if cpu.no_turbo:
            turbo_txt, tcol = "OFF ", SUCCESS
        else:
            turbo_txt, tcol = "ON  ", WARN

        if pct <= 50:
            pcol = SUCCESS
        elif pct <= 75:
            pcol = INFO
        else:
            pcol = WARN

        bar_dots = int(pct / 4)
        pbar = _c(pcol, "●" * bar_dots) + _c(SEP, "·" * (25 - bar_dots))

        if gpu.available:
            gpu_line = (
                f" {_c(FG_MUTED, 'gpu:')}     {_c(FG, gpu.name[:30])}"
                f"   {_c(FG_MUTED, 'power cap:')} {_c(FG, f'{gpu.power_limit_w}W')}"
                f" / max {_c(FG_FAINT, f'{gpu.power_max_w}W')}\n"
                f" {_c(FG_MUTED, 'gpu clk:')}  {_c(FG, f'{gpu.clock_cur_mhz} MHz')}"
                f"  {_c(FG_FAINT, f'(min {gpu.clock_min_mhz} / max {gpu.clock_max_mhz})')}\n"
            )
        else:
            gpu_line = (
                f" {_c(FG_MUTED, 'gpu:')}     "
                f"{_c(FG_FAINT, 'nvidia-smi not available (dGPU driverless/idle)')}\n"
            )

        content = (
            f" {_c(FG_MUTED, 'cpu:')}     {_c(FG, f'{ghz:.2f}')} {_c(FG_FAINT, 'GHz now')}"
            f"   {_c(FG_MUTED, 'cap:')} {_c(pcol, f'{pct}%')}"
            f" {_c(FG_FAINT, f'(≈ {max_ghz * pct / 100:.1f} GHz ceiling)')}\n"
            f" {_c(FG_MUTED, 'turbo:')}   {_c(tcol, turbo_txt)}"
            f"   {_c(FG_MUTED, 'governor:')} {_c(FG, cpu.governor or '?')}"
            f"   {_c(FG_MUTED, 'epp:')} {_c(FG, cpu.energy_pref or '?')}\n"
            f" {_c(FG_MUTED, 'cap bar:')}  {pbar}\n"
            f"{gpu_line}"
        )
        self.update(content.rstrip("\n"))
