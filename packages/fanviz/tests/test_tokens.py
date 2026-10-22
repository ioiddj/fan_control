"""Tests for fanviz tokens, sizes, and colors."""

from fanviz.sizes import (
    FanSize, get_diameter, get_hub_radius, get_font_size,
    get_stroke_width, get_blade_detail,
)
from fanviz.colors import (
    ColorRGB, hex_to_rgb, rgb_to_hex, blend, lighten, darken,
)
from fanviz.tokens import Tokens
from fanviz.theme import Theme
from fanviz.selection import SelectionMode
from fanviz.metrics import MetricFormat, _format_value
from fanviz.fan_widget import FanProps, ColorVariant


class TestFanSize:
    def test_all_sizes_have_positive_diameter(self):
        for size in FanSize:
            assert get_diameter(size) > 0

    def test_xs_smallest_xxl_largest(self):
        assert get_diameter(FanSize.XS) < get_diameter(FanSize.XXL)

    def test_hub_radius_scales(self):
        assert get_hub_radius(FanSize.XS) < get_hub_radius(FanSize.XXL)

    def test_font_size_scales(self):
        assert get_font_size(FanSize.XS) < get_font_size(FanSize.XXL)

    def test_blade_detail_levels(self):
        assert get_blade_detail(FanSize.XS) == "minimal"
        assert get_blade_detail(FanSize.SM) == "simple"
        assert get_blade_detail(FanSize.MD) == "full"
        assert get_blade_detail(FanSize.XXL) == "full"

    def test_stroke_width_increases(self):
        assert get_stroke_width(FanSize.XS) < get_stroke_width(FanSize.XXL)


class TestColors:
    def test_hex_to_rgb_roundtrip(self):
        original = ColorRGB(0.5, 0.25, 0.75)
        hex_str = rgb_to_hex(original)
        restored = hex_to_rgb(hex_str)
        assert abs(restored.r - original.r) < 0.01
        assert abs(restored.g - original.g) < 0.01
        assert abs(restored.b - original.b) < 0.01

    def test_hex_parse(self):
        c = hex_to_rgb("#FF0000")
        assert c.r == 1.0
        assert c.g == 0.0
        assert c.b == 0.0

    def test_hex_parse_short(self):
        c = hex_to_rgb("#FFF")
        assert c.r == 1.0
        assert c.g == 1.0
        assert c.b == 1.0

    def test_blend_middle(self):
        a = ColorRGB(0.0, 0.0, 0.0)
        b = ColorRGB(1.0, 1.0, 1.0)
        mid = blend(a, b, 0.5)
        assert abs(mid.r - 0.5) < 0.01

    def test_lighten(self):
        c = ColorRGB(0.0, 0.0, 0.0)
        lighter = lighten(c, 0.5)
        assert lighter.r > 0.0

    def test_darken(self):
        c = ColorRGB(1.0, 1.0, 1.0)
        darker = darken(c, 0.5)
        assert darker.r < 1.0

    def test_with_alpha(self):
        c = ColorRGB(1.0, 0.0, 0.0)
        assert c.with_alpha(0.5) == (1.0, 0.0, 0.0, 0.5)


class TestTokens:
    def test_default_tokens_exist(self):
        t = Tokens()
        assert t.sizes.xs == 48
        assert t.sizes.xxl == 384
        assert t.spacing.s1 == 4
        assert t.radii.md == 4
        assert t.border.thin == 1.0
        assert t.animation.fps == 30

    def test_tokens_are_frozen(self):
        t = Tokens()
        try:
            t.sizes.xs = 999  # type: ignore
            assert False, "Should be frozen"
        except AttributeError:
            pass


class TestTheme:
    def test_default_theme(self):
        th = Theme.default()
        assert th.name == "charmpane"
        assert th.tokens.sizes.md == 128

    def test_dark_theme(self):
        th = Theme.dark()
        assert th.name == "dark"

    def test_light_theme(self):
        th = Theme.light()
        assert th.name == "light"


class TestSelectionMode:
    def test_all_modes_exist(self):
        modes = list(SelectionMode)
        assert len(modes) == 6
        assert SelectionMode.NONE in modes
        assert SelectionMode.MARCHING_ANTS in modes
        assert SelectionMode.GLOW_PULSE in modes
        assert SelectionMode.HAZARD_STATIC in modes
        assert SelectionMode.HAZARD_STREAMING in modes
        assert SelectionMode.BORDER_SHIFT in modes


class TestMetricFormat:
    def test_rpm_format(self):
        assert _format_value(7300, MetricFormat.RPM) == "7300"

    def test_percent_format(self):
        assert _format_value(86, MetricFormat.PERCENT) == "86%"

    def test_watts_format(self):
        assert _format_value(45, MetricFormat.WATTS) == "45W"

    def test_hertz_ghz(self):
        assert _format_value(2_400_000, MetricFormat.HERTZ) == "2.4GHz"

    def test_hertz_mhz(self):
        assert _format_value(3200, MetricFormat.HERTZ) == "3MHz"

    def test_raw_format(self):
        assert _format_value(1234.5, MetricFormat.RAW) == "1234"


class TestFanProps:
    def test_defaults(self):
        p = FanProps()
        assert p.rpm == 0
        assert p.mode == "AUTO"
        assert p.size == FanSize.MD
        assert p.color_variant == ColorVariant.SOLID
        assert p.selected is False
        assert p.selection == SelectionMode.BORDER_SHIFT
        assert p.num_blades == 5

    def test_custom_props(self):
        p = FanProps(
            rpm=5000, mode="MANUAL", size=FanSize.XL,
            color_variant=ColorVariant.OUTLINE, selected=True,
            selection=SelectionMode.MARCHING_ANTS,
        )
        assert p.rpm == 5000
        assert p.size == FanSize.XL
        assert p.selection == SelectionMode.MARCHING_ANTS
