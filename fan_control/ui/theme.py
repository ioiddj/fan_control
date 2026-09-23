"""Charmtone Pantera design tokens and markup helpers for FAN CTRL."""

from __future__ import annotations

from textual.color import Gradient

# ── Charmtone Pantera semantic tokens ──────────────────────────────────────

BG = "#201F26"          # Pepper — screen
BG_SUBTLE = "#2D2C36"   # BBQ — sidebar / status surfaces
FG = "#ECEBF0"          # Sash — primary values
FG_MUTED = "#858392"    # Squid — keys, paths
FG_FAINT = "#605F6B"    # Oyster — section titles, empty None
BRAND_A = "#FF60FF"     # Dolly — logo gradient start
BRAND_B = "#6B50FF"     # Charple — logo gradient end / accent
SUCCESS = "#12C78F"     # Guac — online / OK / AUTO
WARN = "#F5EF34"        # warm / attention
DANGER = "#FF577D"      # crit / OFF
SEP = "#3A3943"         # Char — rules + help dots
INFO = "#6B50FF"        # Charple as accent for selected metrics

# Compact layout breakpoints (plan: Crush-inspired)
COMPACT_WIDTH = 100
COMPACT_HEIGHT = 30
SIDEBAR_WIDTH = 32

_LOGO_GRAD = Gradient((0.0, BRAND_A), (1.0, BRAND_B), quality=64)


def _c(hex_color: str, text: str) -> str:
    """Textual color markup helper — uses [#hex]text[/] syntax."""
    return f"[{hex_color}]{text}[/]"


def gradient_text(text: str, color_a: str = BRAND_A, color_b: str = BRAND_B) -> str:
    """Paint *text* with a per-character foreground gradient (Crush ApplyForegroundGrad)."""
    if not text:
        return ""
    # Preserve whitespace spans without coloring trailing pads oddly
    chars = list(text)
    n = len(chars)
    if n == 1:
        return _c(color_a, chars[0])
    grad = (
        _LOGO_GRAD
        if (color_a, color_b) == (BRAND_A, BRAND_B)
        else Gradient((0.0, color_a), (1.0, color_b), quality=max(n, 2))
    )
    parts: list[str] = []
    for i, ch in enumerate(chars):
        if ch == " ":
            parts.append(" ")
            continue
        pos = i / (n - 1)
        hex_col = grad.get_color(pos).hex
        parts.append(_c(hex_col, ch))
    return "".join(parts)


def section_header(title: str, width: int) -> str:
    """Crush-style section rule: faint title + fill ─ in sep color."""
    title = title.strip().lower()
    prefix = f" {title} "
    rule_len = max(0, width - len(prefix) - 1)
    return _c(FG_FAINT, prefix) + _c(SEP, "─" * rule_len)


def status_bullet(label: str, ok: bool, detail: str = "") -> str:
    """Sidebar status line: Guac ● when ok, faint ○ otherwise."""
    bullet = _c(SUCCESS, "●") if ok else _c(FG_FAINT, "○")
    name = _c(FG_MUTED, label)
    extra = f"  {_c(FG_FAINT, detail)}" if detail else ""
    return f" {bullet} {name}{extra}"


def hatch_line(width: int = 28) -> str:
    """Brand-primary diagonal hatch used beside/under the logo."""
    pattern = "╱" * max(1, width)
    return _c(BRAND_B, pattern)


def empty_none() -> str:
    """Crush empty-state literal."""
    return _c(FG_FAINT, "None")
