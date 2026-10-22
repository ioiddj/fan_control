"""Charmtone Pantera color tokens for Cairo drawing."""

from __future__ import annotations

# RGB tuples (0.0–1.0) for Cairo
BG = (0.125, 0.122, 0.149)        # #201F26 Pepper — screen
BG_SUBTLE = (0.176, 0.173, 0.212)  # #2D2C36 BBQ — surfaces
FG = (0.925, 0.922, 0.941)        # #ECEBF0 Sash — primary text
FG_MUTED = (0.522, 0.514, 0.573)  # #858392 Squid — labels
FG_FAINT = (0.376, 0.373, 0.420)  # #605F6B Oyster — dim text
BRAND_A = (1.0, 0.376, 1.0)       # #FF60FF Dolly — accent
BRAND_B = (0.420, 0.314, 1.0)     # #6B50FF Charple — accent
SUCCESS = (0.071, 0.780, 0.561)   # #12C78F Guac — OK / AUTO
WARN = (0.961, 0.937, 0.204)      # #F5EF34 — attention
DANGER = (1.0, 0.341, 0.490)      # #FF577D — crit / OFF
SEP = (0.227, 0.224, 0.263)       # #3A3943 Char — rules
INFO = (0.420, 0.314, 1.0)        # #6B50FF Charple — accent

# Hex strings for CSS
HEX = {
    "bg": "#000000",
    "bg_card": "#0a0a0a",
    "bg_subtle": "#0a0a0a",
    "fg": "#e0e0e0",
    "fg_muted": "#858392",
    "fg_faint": "#605F6B",
    "brand_a": "#FF60FF",
    "brand_b": "#6B50FF",
    "success": "#12C78F",
    "warn": "#F5EF34",
    "danger": "#FF577D",
    "sep": "#3A3943",
    "orange": "#ff9900",
    "cyan": "#00ffff",
}


def temp_to_rgb(temp_c: float) -> tuple[float, float, float]:
    """Map temperature to a perceptual color: blue → green → yellow → orange → red."""
    t = max(0.0, min(100.0, temp_c))
    if t < 30:
        # Cool blue
        return (0.2, 0.4, 0.9)
    if t < 50:
        # Blue to green
        f = (t - 30) / 20
        return (0.2 * (1 - f) + 0.1 * f, 0.4 * (1 - f) + 0.7 * f, 0.9 * (1 - f) + 0.3 * f)
    if t < 65:
        # Green to yellow
        f = (t - 50) / 15
        return (0.1 + 0.85 * f, 0.7 + 0.2 * f, 0.3 * (1 - f) + 0.1 * f)
    if t < 80:
        # Yellow to orange
        f = (t - 65) / 15
        return (0.95 + 0.05 * f, 0.9 - 0.25 * f, 0.1 * (1 - f))
    # Orange to red
    f = (t - 80) / 20
    return (1.0, 0.65 - 0.31 * f, 0.1 * (1 - f))


def temp_to_hex(temp_c: float) -> str:
    """Map temperature to hex color string."""
    r, g, b = temp_to_rgb(temp_c)
    return f"#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}"
