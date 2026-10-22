"""Color utilities + Charmtone Pantera design tokens."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ColorRGB:
    """Immutable RGB color with 0.0–1.0 float components (for Cairo)."""

    r: float
    g: float
    b: float

    def with_alpha(self, alpha: float) -> tuple[float, float, float, float]:
        return (self.r, self.g, self.b, alpha)

    def to_hex(self) -> str:
        return rgb_to_hex(self)


def hex_to_rgb(hex_color: str) -> ColorRGB:
    """Convert '#RRGGBB' or '#RGB' to ColorRGB."""
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = h[0]*2 + h[1]*2 + h[2]*2
    if len(h) != 6:
        raise ValueError(f"Invalid hex color: {hex_color}")
    return ColorRGB(
        r=int(h[0:2], 16) / 255.0,
        g=int(h[2:4], 16) / 255.0,
        b=int(h[4:6], 16) / 255.0,
    )


def rgb_to_hex(c: ColorRGB) -> str:
    """Convert ColorRGB to '#RRGGBB'."""
    return f"#{int(c.r*255):02x}{int(c.g*255):02x}{int(c.b*255):02x}"


def blend(a: ColorRGB, b: ColorRGB, factor: float = 0.5) -> ColorRGB:
    """Linearly blend two colors. factor=0 → a, factor=1 → b."""
    f = max(0.0, min(1.0, factor))
    return ColorRGB(
        r=a.r + (b.r - a.r) * f,
        g=a.g + (b.g - a.g) * f,
        b=a.b + (b.b - a.b) * f,
    )


def lighten(c: ColorRGB, amount: float = 0.2) -> ColorRGB:
    """Move color toward white by amount (0–1)."""
    return ColorRGB(
        r=min(1.0, c.r + (1.0 - c.r) * amount),
        g=min(1.0, c.g + (1.0 - c.g) * amount),
        b=min(1.0, c.b + (1.0 - c.b) * amount),
    )


def darken(c: ColorRGB, amount: float = 0.2) -> ColorRGB:
    """Move color toward black by amount (0–1)."""
    return ColorRGB(
        r=c.r * (1.0 - amount),
        g=c.g * (1.0 - amount),
        b=c.b * (1.0 - amount),
    )


# ── Charmtone Pantera palette (Cairo RGB tuples) ──────────────────────────
#
# E221: the names are column-aligned on purpose so the hex comments line up.

BG         = ColorRGB(0.125, 0.122, 0.149)  # noqa: E221  # #201F26 Pepper
BG_SUBTLE  = ColorRGB(0.176, 0.173, 0.212)  # noqa: E221  # #2D2C36 BBQ
FG         = ColorRGB(0.925, 0.922, 0.941)  # noqa: E221  # #ECEBF0 Sash
FG_MUTED   = ColorRGB(0.522, 0.514, 0.573)  # noqa: E221  # #858392 Squid
FG_FAINT   = ColorRGB(0.376, 0.373, 0.420)  # noqa: E221  # #605F6B Oyster
BRAND_A    = ColorRGB(1.0, 0.376, 1.0)  # noqa: E221      # #FF60FF Dolly
BRAND_B    = ColorRGB(0.420, 0.314, 1.0)  # noqa: E221    # #6B50FF Charple
SUCCESS    = ColorRGB(0.071, 0.780, 0.561)  # noqa: E221  # #12C78F Guac
WARN       = ColorRGB(0.961, 0.937, 0.204)  # noqa: E221  # #F5EF34
DANGER     = ColorRGB(1.0, 0.341, 0.490)  # noqa: E221    # #FF577D
SEP        = ColorRGB(0.227, 0.224, 0.263)  # noqa: E221  # #3A3943 Char
INFO       = ColorRGB(0.420, 0.314, 1.0)  # noqa: E221    # #6B50FF

# ── Hex equivalents ────────────────────────────────────────────────────────

HEX = {  # noqa: E221
    "bg":       "#201F26",
    "bg_subtle": "#2D2C36",
    "fg":       "#ECEBF0",
    "fg_muted": "#858392",
    "fg_faint": "#605F6B",
    "brand_a":  "#FF60FF",
    "brand_b":  "#6B50FF",
    "success":  "#12C78F",
    "warn":     "#F5EF34",
    "danger":   "#FF577D",
    "sep":      "#3A3943",
    "info":     "#6B50FF",
}
