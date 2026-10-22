"""Design token system — Chakra-UI-inspired component styling tokens."""

from __future__ import annotations

from dataclasses import dataclass, field

from fanviz.colors import (
    ColorRGB, BG, BG_SUBTLE, FG, FG_MUTED, FG_FAINT,
    BRAND_A, BRAND_B, SUCCESS, WARN, DANGER, SEP, INFO,
)


@dataclass(frozen=True)
class SizeTokens:
    xs: int = 48
    sm: int = 80
    md: int = 128
    lg: int = 192
    xl: int = 256
    xxl: int = 384


@dataclass(frozen=True)
class SpacingTokens:
    s0: int = 0
    s1: int = 4
    s2: int = 8
    s3: int = 12
    s4: int = 16
    s5: int = 20
    s6: int = 24
    s7: int = 28
    s8: int = 32
    s9: int = 36
    s10: int = 40
    s12: int = 48
    s16: int = 64
    s20: int = 80
    s24: int = 96


@dataclass(frozen=True)
class RadiiTokens:
    none: int = 0
    sm: int = 2
    md: int = 4
    lg: int = 8
    xl: int = 12
    xxl: int = 16
    full: int = 9999


@dataclass(frozen=True)
class FontSizeTokens:
    xs: int = 10
    sm: int = 12
    md: int = 14
    lg: int = 16
    xl: int = 18
    xxl: int = 22
    xxxl: int = 28


@dataclass(frozen=True)
class FontWeightTokens:
    normal: int = 0
    medium: int = 1
    semibold: int = 2
    bold: int = 3


@dataclass(frozen=True)
class FontLineHeightTokens:
    tight: float = 1.2
    normal: float = 1.5
    relaxed: float = 1.75


@dataclass(frozen=True)
class FontFamilyTokens:
    body: str = "sans-serif"
    mono: str = "monospace"


@dataclass(frozen=True)
class FontTokens:
    sizes: FontSizeTokens = field(default_factory=FontSizeTokens)
    weights: FontWeightTokens = field(default_factory=FontWeightTokens)
    line_heights: FontLineHeightTokens = field(default_factory=FontLineHeightTokens)
    families: FontFamilyTokens = field(default_factory=FontFamilyTokens)


@dataclass(frozen=True)
class BorderTokens:
    none: float = 0.0
    thin: float = 1.0
    medium: float = 1.5
    thick: float = 2.0
    heavy: float = 3.0


@dataclass(frozen=True)
class ShadowTokens:
    none: float = 0.0
    sm: float = 2.0
    md: float = 4.0
    lg: float = 8.0
    xl: float = 16.0


@dataclass(frozen=True)
class AnimationTokens:
    duration_fast: int = 100
    duration_normal: int = 200
    duration_slow: int = 350
    duration_ultra: int = 500
    easing_default: str = "ease-in-out"
    easing_linear: str = "linear"
    fps: int = 30
    tick_ms: int = 33


@dataclass(frozen=True)
class ColorTokens:
    bg: ColorRGB = BG
    bg_subtle: ColorRGB = BG_SUBTLE
    fg: ColorRGB = FG
    fg_muted: ColorRGB = FG_MUTED
    fg_faint: ColorRGB = FG_FAINT
    brand_a: ColorRGB = BRAND_A
    brand_b: ColorRGB = BRAND_B
    success: ColorRGB = SUCCESS
    warn: ColorRGB = WARN
    danger: ColorRGB = DANGER
    sep: ColorRGB = SEP
    info: ColorRGB = INFO


@dataclass(frozen=True)
class Tokens:
    sizes: SizeTokens = field(default_factory=SizeTokens)
    spacing: SpacingTokens = field(default_factory=SpacingTokens)
    radii: RadiiTokens = field(default_factory=RadiiTokens)
    font: FontTokens = field(default_factory=FontTokens)
    border: BorderTokens = field(default_factory=BorderTokens)
    shadow: ShadowTokens = field(default_factory=ShadowTokens)
    animation: AnimationTokens = field(default_factory=AnimationTokens)
    colors: ColorTokens = field(default_factory=ColorTokens)
