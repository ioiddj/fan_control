# Fan Visualization Component Library — Build Plan

## Concern Kernel

Build a standalone, reusable Python package (`fanviz`) providing a
Chakra-UI-inspired design system for fan visualization widgets rendered via
GTK3/Cairo, with size variants (xs–2xl), color/style variants (solid,
outline, ghost, animated), rich selection states (marching ants, glow pulse,
hazard stripes, border shift), anchored metric displays, and positioned info
text — all sharing a unified token-based theme.

## Evidence

- Existing `fan_viz.py` works: 5-blade Bézier fan, RPM-synced animation at
  30fps, stator/hub/PWM arc — solid Cairo foundation.
- Color tokens exist in `colors.py` (RGB tuples + hex strings).
- GTK3 CSS exists in `css.py` with working dark theme.
- No reusable component library exists — everything is hardcoded into
  `fan_control/gui/`.
- Chakra UI docs provide the design token / variant pattern to follow.

## Decision: SHIP

Build the standalone package in-repo at `fanviz/`, with its own
`pyproject.toml`. Integrate into the existing GTK GUI after the library
is functional.

---

## Architecture

```
fanviz/
├── pyproject.toml              # standalone package, pip-installable
├── fanviz/
│   ├── __init__.py             # public API re-exports
│   ├── tokens.py               # design tokens (sizes, spacing, colors, typography)
│   ├── theme.py                # Theme class + default + dark + light themes
│   ├── colors.py               # color utilities (hex↔rgb, blend, temp mapping)
│   ├── sizes.py                # Size enum + pixel dimension map
│   ├── variants.py             # Variant enums (ColorVariant, StyleVariant)
│   ├── animations.py           # Animation engine (timer, easing, patterns)
│   ├── fan_widget.py           # Core FanWidget (Cairo drawing, all variants)
│   ├── selection.py            # SelectionState + all selection animations
│   ├── metrics.py              # MetricBadge + MetricPosition (anchored displays)
│   ├── info_text.py            # InfoText at cardinal positions
│   ├── fan_card.py             # FanCard (composed: fan + metrics + info)
│   └── cairo_utils.py          # Cairo helpers (hazard pattern, glow, dashes)
├── tests/
│   ├── test_tokens.py
│   ├── test_sizes.py
│   ├── test_fan_widget.py
│   ├── test_selection.py
│   └── test_metrics.py
└── examples/
    └── demo.py                 # standalone demo showing all variants/sizes
```

---

## Phase 1: Foundation (tokens, theme, sizes, colors)

### 1.1 `tokens.py` — Design Token System

Chakra-style token structure:

```python
class Tokens:
    sizes: SizeTokens        # xs–2xl pixel dimensions
    spacing: SpacingTokens   # 0–96 scale (4px increments)
    radii: RadiiTokens       # none, sm, md, lg, xl, 2xl, full
    font_sizes: FontTokens   # xs–3xl
    font_weights: ...        # normal, medium, semibold, bold
    line_heights: ...
    colors: ColorTokens      # brand, semantic, component-specific
    shadows: ShadowTokens    # sm, md, lg, xl, outline, inner
    borders: BorderTokens    # width, style, color
    animation: AnimationTokens  # durations, easings
```

### 1.2 `theme.py` — Theme Provider

```python
class Theme:
    tokens: Tokens
    component_styles: dict[str, dict]  # component-level overrides

    @classmethod
    def default(cls) -> "Theme": ...    # dark theme (Charmtone Pantera)
    @classmethod
    def dark(cls) -> "Theme": ...
    @classmethod
    def light(cls) -> "Theme": ...
```

### 1.3 `sizes.py` — Size Scale

| Size | Fan px | Font | Spacing | Use case |
|------|--------|------|---------|----------|
| `xs` | 48 | 10 | 1 | Inline, badge |
| `sm` | 80 | 12 | 2 | Compact list |
| `md` | 128 | 14 | 3 | Default card |
| `lg` | 192 | 16 | 4 | Dashboard |
| `xl` | 256 | 18 | 6 | Focus view |
| `2xl` | 384 | 22 | 8 | Hero / full page |

### 1.4 `colors.py` — Color Utilities

Extend existing `colors.py` with:
- `hex_to_rgb()`, `rgb_to_hex()`
- `blend(color_a, color_b, factor)`
- `with_alpha(color, alpha)`
- `lighten()`, `darken()`
- Re-export Charmtone Pantera tokens

---

## Phase 2: Core Fan Widget

### 2.1 `fan_widget.py` — The Main Component

Refactor from existing `fan_viz.py` with these additions:

**Props (dataclass):**
```python
@dataclass
class FanProps:
    rpm: int = 0
    pwm: int = 0
    pwm_max: int = 255
    mode: str = "AUTO"          # AUTO / MANUAL / OFF
    size: FanSize = FanSize.MD
    color: ColorVariant = ColorVariant.SOLID
    style: StyleVariant = StyleVariant.DEFAULT
    selected: bool = False
    selection: SelectionMode = SelectionMode.NONE
    num_blades: int = 5
    interactive: bool = True    # hover/click response
    anim_speed: float = 1.0     # multiplier for animated variant
    show_pwm_arc: bool = True
    show_hub: bool = True
```

**Variant rendering:**
- **Solid**: Filled blades with mode color (existing behavior, cleaned up)
- **Outline**: Stroke-only blades, no fill, thicker stator ring
- **Ghost**: Very low alpha fill + thin stroke, minimal visual weight
- **Animated**: Blades change color cyclically (rainbow or brand gradient sweep)

**Size rendering:**
- All dimensions derived from `Tokens.sizes[size]`
- Font sizes, hub radius, blade proportions, stroke widths all scale
- Minimum viable size: `xs` (48px) — simplified (fewer blade details)

### 2.2 `selection.py` — Selection Animations

All selection modes run on the same 30fps timer as blade rotation.

| Mode | Visual | Implementation |
|------|--------|---------------|
| `NONE` | No selection indicator | — |
| `BORDER_SHIFT` | Solid border color changes to `brand_b` | CSS class swap / Cairo stroke color |
| `MARCHING_ANTS` | Dashed border with animated dash offset | `cr.set_dash([4, 4])` + offset increment per frame |
| `GLOW_PULSE` | Inner glow pulsing with brand color | Multiple concentric arcs with oscillating alpha |
| `HAZARD_STATIC` | Diagonal yellow/black stripes on border | Cairo pattern fill (diagonal lines) |
| `HAZARD_STREAMING` | Animated flowing hazard stripes | Pattern offset animation per frame |

**Cairo hazard stripe pattern:**
```python
def hazard_pattern(cr, color_a, color_b, stripe_width, offset=0):
    pat = cairo.LinearGradient(...)  # diagonal
    # alternating color stops with offset
```

**Marching ants implementation:**
```python
def marching_ants(cr, cx, cy, radius, dash_offset, color, width):
    cr.set_dash([6, 4])
    cr.set_dash_offset(dash_offset)
    cr.set_source_rgb(*color)
    cr.set_line_width(width)
    cr.arc(cx, cy, radius, 0, 2 * math.pi)
    cr.stroke()
```

### 2.3 `animations.py` — Animation Engine

```python
class AnimationEngine:
    """Single timer drives all animations across all widgets."""
    FPS = 30
    TICK_MS = 33

    def __init__(self):
        self._widgets: list[WeakRef] = []
        self._tid: int = 0

    def register(self, widget): ...
    def unregister(self, widget): ...
    def _tick(self) -> bool: ...  # calls queue_draw on all live widgets
```

One global `AnimationEngine` instance shared by all widgets. Avoids
per-widget timers (expensive, jittery).

---

## Phase 3: Metric Displays & Info Text

### 3.1 `metrics.py` — Anchored Metric Badges

```python
class MetricPosition(Enum):
    TOP = "top"
    RIGHT = "right"
    BOTTOM = "bottom"
    LEFT = "left"
    TOP_LEFT = "top_left"
    TOP_RIGHT = "top_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_RIGHT = "bottom_right"

@dataclass
class MetricBadge:
    value: str              # "7300", "100%", "45W"
    label: str              # "RPM", "PWM", "Power"
    position: MetricPosition
    format: MetricFormat    # RPM | PERCENT | WATTS | HERTZ | RAW
    size: FanSize
    color: str              # hex color
```

Positioning logic:
- Anchor offset from fan center based on `size` (larger fan = more offset)
- Cardinal positions: centered on their axis
- Diagonal positions: offset to corners
- Background pill/badge behind text for readability

### 3.2 `info_text.py` — Cardinal Position Info

"Stations of the cross" — 8 positions around the fan center:

```
  TL --- T --- TR
  |      |      |
  L      C      R
  |      |      |
  BL --- B --- BR
```

Each position can hold a text label (e.g., "CPU", "GPU", temp, RPM).
Text is rendered with the theme's font at the appropriate size.
Leader lines (optional) connect text to the fan edge.

### 3.3 `fan_card.py` — Composed Fan Card

```python
@dataclass
class FanCardConfig:
    fan: FanProps
    metrics: list[MetricBadge]
    info_texts: dict[MetricPosition, str]
    show_controls: bool
    on_click: Callable | None
    on_hover: Callable | None
```

Composes:
- `FanWidget` (center)
- `MetricBadge` at configured positions
- `InfoText` at cardinal positions
- Optional control buttons (off/max/auto) — styled same as fan

---

## Phase 4: Integration & Demo

### 4.1 `examples/demo.py`

Standalone script showing:
- All 6 sizes side by side
- All 4 color variants
- All 6 selection states (click to cycle)
- Metric badges at all positions
- Info text at cardinal positions
- Live RPM animation (simulated or real hwmon)

### 4.2 Integrate into `fan_control/gui/`

Replace `fan_viz.py` + `dashboard.py` fan cards with `fanviz.FanCard`.
Keep existing GTK app structure, just swap the visualization layer.

---

## Implementation Order

| Step | Files | What |
|------|-------|------|
| 1 | `pyproject.toml`, `__init__.py` | Package scaffold |
| 2 | `tokens.py`, `sizes.py`, `colors.py` | Design token foundation |
| 3 | `theme.py` | Theme provider with dark theme |
| 4 | `cairo_utils.py` | Hazard pattern, glow, dash helpers |
| 5 | `animations.py` | Global animation engine |
| 6 | `fan_widget.py` | Core fan with all variants + sizes |
| 7 | `selection.py` | All 6 selection animation modes |
| 8 | `metrics.py` | MetricBadge at 8 positions |
| 9 | `info_text.py` | Cardinal position text |
| 10 | `fan_card.py` | Composed card component |
| 11 | `examples/demo.py` | Standalone demo |
| 12 | `tests/` | Unit tests for tokens, sizes, fan widget |
| 13 | Integration | Swap into `fan_control/gui/` |

---

## Cost Ledger

| Item | Justification |
|------|---------------|
| New package `fanviz` | Existing code is app-specific, not reusable |
| `tokens.py` | No existing design token system; needed for variant consistency |
| `animations.py` global timer | Per-widget GLib timers are expensive at scale; one timer is boring and correct |
| `cairo_utils.py` | Hazard/glow patterns are generic Cairo — extract for reuse |
| `metrics.py` | Existing fan viz only shows RPM below fan; need anchored positions |
| `info_text.py` | No existing component for positioned labels around a widget |
| `fan_card.py` | Composition layer; existing `create_fan_card` is hardcoded to app |

---

## Verification

1. **`examples/demo.py` runs standalone** — shows all variants, sizes, selections
2. **All unit tests pass** — `uv run pytest tests/`
3. **Integration** — existing `fan-control-gui` works with new `FanCard`
4. **Performance** — 30fps maintained with 2 fans + all animations active
5. **Memory** — no leaks in 5-minute soak test (animation engine cleanup)
