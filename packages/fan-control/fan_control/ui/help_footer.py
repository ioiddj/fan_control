"""Crush-style help footer: muted keys, Char • separators, Oyster descriptions."""

from __future__ import annotations

from textual.binding import Binding
from textual.widgets import Static

from .theme import FG_FAINT, FG_MUTED, SEP, _c


class HelpFooter(Static):
    """Single-line help strip built from App BINDINGS with show=True."""

    DEFAULT_CSS = """
    HelpFooter {
        height: 1;
        width: 100%;
    }
    """

    def on_mount(self) -> None:
        self.refresh_bindings()

    def refresh_bindings(self) -> None:
        bindings = getattr(self.app, "BINDINGS", []) or []
        parts: list[str] = []
        for b in bindings:
            if not isinstance(b, Binding):
                continue
            if not b.show:
                continue
            key = b.key
            # Prefer short display for arrows already set as description glyphs
            desc = b.description or ""
            parts.append(
                f"{_c(FG_MUTED, key)} {_c(SEP, '•')} {_c(FG_FAINT, desc)}"
            )
        sep = f" {_c(SEP, '•')} "
        self.update(sep.join(parts) if parts else "")
