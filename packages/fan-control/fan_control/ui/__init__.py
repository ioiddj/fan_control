"""FAN CTRL UI package."""

from .help_footer import HelpFooter
from .sidebar import Sidebar
from .theme import (
    BG,
    BG_SUBTLE,
    BRAND_A,
    BRAND_B,
    COMPACT_HEIGHT,
    COMPACT_WIDTH,
    DANGER,
    FG,
    FG_FAINT,
    FG_MUTED,
    INFO,
    SEP,
    SUCCESS,
    WARN,
    _c,
    gradient_text,
    section_header,
    status_bullet,
)
from .widgets import CpuGpuPanel, FanBar, FanDetail, FanPanel, TempRow

__all__ = [
    "BG",
    "BG_SUBTLE",
    "BRAND_A",
    "BRAND_B",
    "COMPACT_HEIGHT",
    "COMPACT_WIDTH",
    "CpuGpuPanel",
    "DANGER",
    "FG",
    "FG_FAINT",
    "FG_MUTED",
    "FanBar",
    "FanDetail",
    "FanPanel",
    "HelpFooter",
    "INFO",
    "SEP",
    "SUCCESS",
    "Sidebar",
    "TempRow",
    "WARN",
    "_c",
    "gradient_text",
    "section_header",
    "status_bullet",
]
