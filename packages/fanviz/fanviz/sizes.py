"""Size scale — enum + pixel dimension map for all component sizes."""

from __future__ import annotations

from enum import Enum
from typing import Any


class FanSize(Enum):
    """Component size scale. Pixel values are fan widget outer diameter."""

    XS = "xs"
    SM = "sm"
    MD = "md"
    LG = "lg"
    XL = "xl"
    XXL = "2xl"


# Pixel dimensions for each size
_SIZE_MAP: dict[FanSize, dict[str, Any]] = {
    FanSize.XS: {"diameter": 48, "hub": 4, "font": 10, "spacing": 4,
                 "stroke": 1.0, "blade_detail": "minimal"},
    FanSize.SM: {"diameter": 80, "hub": 6, "font": 12, "spacing": 8,
                 "stroke": 1.2, "blade_detail": "simple"},
    FanSize.MD: {"diameter": 128, "hub": 8, "font": 14, "spacing": 12,
                 "stroke": 1.5, "blade_detail": "full"},
    FanSize.LG: {"diameter": 192, "hub": 12, "font": 16, "spacing": 16,
                 "stroke": 2.0, "blade_detail": "full"},
    FanSize.XL: {"diameter": 256, "hub": 16, "font": 18, "spacing": 24,
                 "stroke": 2.5, "blade_detail": "full"},
    FanSize.XXL: {
        "diameter": 384, "hub": 24, "font": 22, "spacing": 32,
        "stroke": 3.0, "blade_detail": "full",
    },
}


def get_diameter(size: FanSize) -> int:
    return int(_SIZE_MAP[size]["diameter"])


def get_hub_radius(size: FanSize) -> float:
    return float(_SIZE_MAP[size]["hub"])


def get_font_size(size: FanSize) -> int:
    return int(_SIZE_MAP[size]["font"])


def get_spacing(size: FanSize) -> int:
    return int(_SIZE_MAP[size]["spacing"])


def get_stroke_width(size: FanSize) -> float:
    return float(_SIZE_MAP[size]["stroke"])


def get_blade_detail(size: FanSize) -> str:
    return str(_SIZE_MAP[size]["blade_detail"])


def get_metric_offset(size: FanSize) -> int:
    return get_spacing(size) + 4


def get_size_config(size: FanSize) -> dict[str, Any]:
    return dict(_SIZE_MAP[size])
