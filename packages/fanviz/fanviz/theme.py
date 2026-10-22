"""Theme provider — wraps tokens for component-level styling."""

from __future__ import annotations

from dataclasses import dataclass, field

from fanviz.tokens import Tokens


@dataclass
class Theme:
    """Theme bundles tokens with component-level style overrides."""

    name: str
    tokens: Tokens
    _overrides: dict[str, dict] = field(default_factory=dict)

    def component(self, name: str) -> dict:
        return self._overrides.get(name, {})

    def override(self, component_name: str, **styles: object) -> None:
        self._overrides[component_name] = styles

    @classmethod
    def default(cls) -> Theme:
        return cls(name="charmpane", tokens=Tokens())

    @classmethod
    def dark(cls) -> Theme:
        return cls(name="dark", tokens=Tokens())

    @classmethod
    def light(cls) -> Theme:
        from fanviz.colors import ColorRGB
        light_colors = {
            "bg": ColorRGB(0.96, 0.96, 0.96),
            "bg_subtle": ColorRGB(0.92, 0.92, 0.92),
            "fg": ColorRGB(0.13, 0.13, 0.13),
            "fg_muted": ColorRGB(0.45, 0.45, 0.45),
            "fg_faint": ColorRGB(0.62, 0.62, 0.62),
            "sep": ColorRGB(0.80, 0.80, 0.80),
        }
        tokens = Tokens()
        for key, val in light_colors.items():
            object.__setattr__(tokens.colors, key, val)
        return cls(name="light", tokens=tokens)


# Global default theme
_current_theme: Theme = Theme.default()


def get_theme() -> Theme:
    return _current_theme


def set_theme(theme: Theme) -> None:
    global _current_theme
    _current_theme = theme
