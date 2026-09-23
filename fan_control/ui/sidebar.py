"""Right-rail Sidebar — logo, meta, status, fan summary, profiles."""

from __future__ import annotations

import pyfiglet
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Select, Static

from .. import config
from .theme import (
    FG,
    FG_FAINT,
    FG_MUTED,
    SEP,
    SUCCESS,
    SIDEBAR_WIDTH,
    WARN,
    _c,
    empty_none,
    gradient_text,
    hatch_line,
    section_header,
    status_bullet,
)


def _build_logo(*, compact: bool = False) -> str:
    if compact:
        return gradient_text("FAN CTRL")
    raw = pyfiglet.figlet_format("FAN CTRL", font="cybermedium").rstrip("\n")
    lines = raw.split("\n")
    painted = [gradient_text(line) for line in lines]
    # Frame with brand hatch (not cyan/magenta blocks)
    hatch = hatch_line(min(SIDEBAR_WIDTH - 2, max(len(line) for line in lines) if lines else 20))
    return "\n".join([*painted, hatch])


class Sidebar(Vertical):
    """Crush-style context rail."""

    def compose(self) -> ComposeResult:
        yield Static(_build_logo(), id="logo")
        yield Static("", id="sidebar-meta")
        yield Static("", id="sidebar-status")
        yield Static("", id="sidebar-fans")
        yield Static(
            section_header("profiles", SIDEBAR_WIDTH - 2),
            id="profiles-header",
            classes="sidebar-section-title",
        )
        yield Select(
            [],
            prompt="select…",
            id="profile-select",
            allow_blank=True,
        )
        yield Static(empty_none(), id="sidebar-profiles")

    def on_mount(self) -> None:
        self.refresh_profiles()

    def set_compact_logo(self, compact: bool) -> None:
        self.query_one("#logo", Static).update(_build_logo(compact=compact))

    def update_meta(self, hwmon_path: str) -> None:
        path = hwmon_path or "no hwmon"
        short = path if len(path) <= 28 else "…" + path[-27:]
        self.query_one("#sidebar-meta", Static).update(
            f"{_c(FG_MUTED, 'dell m15 r2')}\n"
            f"{_c(FG_FAINT, short)}"
        )

    def update_status(
        self,
        *,
        module_loaded: bool,
        adaptive_running: bool,
        turbo_on: bool,
        sensor_count: int,
        fan_count: int,
    ) -> None:
        lines = [
            section_header("status", SIDEBAR_WIDTH - 2),
            status_bullet("module", module_loaded, "dell_smm" if module_loaded else "unloaded"),
            status_bullet("adaptive", adaptive_running, "running" if adaptive_running else "idle"),
            status_bullet("turbo", turbo_on, "on" if turbo_on else "off"),
            f" {_c(FG_FAINT, f'{fan_count} fans · {sensor_count} sensors')}",
        ]
        self.query_one("#sidebar-status", Static).update("\n".join(lines))

    def update_fans_summary(self, fans: list) -> None:
        header = section_header("fans", SIDEBAR_WIDTH - 2)
        if not fans:
            body = f" {empty_none()}"
        else:
            rows: list[str] = []
            for f in fans:
                mode = {0: "OFF", 1: "MAN", 2: "AUTO"}.get(f.pwm_enable, "?")
                if f.pwm_enable == 2:
                    mcol = SUCCESS
                elif f.pwm_enable == 0:
                    mcol = WARN
                else:
                    mcol = FG
                pct = (f.pwm / f.pwm_max * 100) if f.pwm_max else 0
                bullet = _c(SUCCESS, "●") if f.rpm > 0 else _c(FG_FAINT, "○")
                rows.append(
                    f" {bullet} {_c(FG, f.label[:8]):<10s}"
                    f" {_c(mcol, f'{mode:<4s}')}"
                    f" {_c(FG_MUTED, f'{pct:3.0f}%')}"
                )
            body = "\n".join(rows)
        self.query_one("#sidebar-fans", Static).update(f"{header}\n{body}")

    def refresh_profiles(self) -> None:
        profiles = config.list_profiles()
        select = self.query_one("#profile-select", Select)
        options = [(p.name, p.name) for p in profiles]
        select.set_options(options)

        if not profiles:
            listing = f" {empty_none()}"
        else:
            lines: list[str] = []
            for p in profiles:
                tag = _c(FG_FAINT, " builtin") if p.builtin else ""
                lines.append(f" {_c(SEP, '·')} {_c(FG, p.name)}{tag}")
            listing = "\n".join(lines)
        self.query_one("#sidebar-profiles", Static).update(listing)
