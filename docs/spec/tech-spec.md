# Technical Spec: Fan Control panel surface

## 1. Context

- Requirements: [requirements.md](./requirements.md)
- Research: **DECISION: build** — extend `fan-control@local`; adopt Cinnamon XletSettings, `PopupSwitchMenuItem`, `iconfilechooser`, `sudo -n` fixed-argv elevation ([research.md](./research.md)).
- Constraints:
  - Runtime: Cinnamon 6.6.9 applet (JS) + system `/usr/bin/python3` ≥3.11 headless helpers; offline, zero network, zero new pip deps.
  - Perf: panel refresh every 3s; collector must finish **<200 ms** typical (hwmon + JSON reads only).
  - Security: elevated path is **fixed argv only** (`thermal-guard --once`); never a shell string; settings templates are whitelist-token substitution (no `eval`).
  - Display data is read-only; mutations go through existing helpers (`fan-gpu-on/off`, `thermal-guard-once`).

## 2. Architecture

| Module | Role | Public exports |
|--------|------|----------------|
| `packages/fan-control/fan_control/label_format.py` | Pure display logic (SSOT for tokens/units/trend/health/meters) | `LABEL_TOKENS`, `unit_label`, `c_to_display`, `render_label`, `trend_of`, `health_light`, `meter_fill`, `DEFAULT_LABEL_TEMPLATE` |
| `packages/fan-control/fan_control/panel_state.py` | Merge thermal-guard JSON + hwmon RPM + `desired.json` → one snapshot for the applet | `PanelState`, `FanMeter`, `collect_panel_state`, `main` (`--json`) |
| `assets/cinnamon/fan-control@local/applet.js` | Thin consumer: settings bind, label render, popover widgets | (Cinnamon `main`) |
| `assets/cinnamon/fan-control@local/settings-schema.json` | XletSettings schema (unit, template, icon, launch toggles) | keys below |
| `scripts/thermal-guard-once` | Fixed-argv elevation wrapper (`sudo -n`) | CLI exit 0/1 |
| `~/.local/bin/fan-panel-status` | PATH bootstrap → `panel_state.main` (optional; applet may call module path) | CLI JSON stdout |

**Boundaries:** headless core owns formatting + state merge. Applet owns only St/PopupMenu rendering and spawn of helpers. No GUI imports in Python core.

**Data flow (happy path):**

1. Timer (3s) → applet runs `panel_state --json` (async or sync spawn) **or** reads `/tmp/thermal_guard_state.json` + collector output.
2. Python: read thermal state, `hardware.discover()` RPMs, `desired.json` fans.3 → `PanelState` (+ keep last N pkg samples in `/tmp/fan_control_trend.json` for trend).
3. Python returns JSON; JS calls `render_label` equivalent… **Correction:** token rendering is Python SSOT; applet either (a) embeds a minimal JS twin of the same algorithm with **fixtures tested against Python**, or (b) asks Python for the final label string.

**Chosen (b) for correctness:** `panel_state --json` includes `label` already rendered from settings passed as args:

```text
python3 -m fan_control.panel_state \
  --template "$TEMPLATE" --unit c|f --json
```

Applet passes bound settings; falls back to defaults on parse error.

**Not built now:** full icon-theme browser; grind-specific UI; i18n; non-Cinnamon; changes to enforcer/guard policy loops; GTK settings app (use Cinnamon Configure dialog).

## 3. API contracts

### `fan_control.label_format` (stable, pure)

```text
DEFAULT_LABEL_TEMPLATE: str = "{cpu}°{unit} {rpm1}"

LABEL_TOKENS: frozenset[str]
  = {cpu, gpu, unit, rpm1, rpm3, pct1, pct3, level, trend, health,
     grind, guard}

unit_label(unit: str) -> str
  Errors: ValueError if unit not in {"c","f"} (case-insensitive)
  Side effects: none
  Stability: stable
  Docstring: Display symbol for temperature unit (C/F).

c_to_display(celsius: float | None, unit: str) -> int | None
  Errors: ValueError on bad unit; None in → None out
  Side effects: none
  Stability: stable
  Docstring: Convert °C to rounded display value for unit.

render_label(template: str, data: Mapping[str, object], *, unit: str) -> str
  Errors: never raises for bad template — unknown tokens → ""; length clamped to 48 chars
  Side effects: none
  Stability: stable
  Docstring: Substitute whitelist tokens from data into panel template.

trend_of(samples: Sequence[float], *, deadband: float = 1.0) -> str
  Errors: len<2 → "unknown"
  Returns: "rising" | "falling" | "stable" | "unknown"
  Side effects: none
  Stability: stable
  Docstring: Temperature direction from recent °C samples with deadband.

health_light(pkg_c: float | None, *, level: int, apply_ok: bool | None) -> str
  Returns: "red" | "yellow" | "green" | "gray"
  Rules: gray if pkg_c is None; red if level>=3 or pkg_c>=97 or apply_ok is False;
         yellow if level>=1 or pkg_c>=90; else green
  Side effects: none
  Stability: stable
  Docstring: R/Y/G health light for panel and popover badges.

meter_fill(rpm: int | None, *, max_rpm: int = 8000, segments: int = 5) -> int
  Errors: segments in 1..16; rpm None → 0
  Returns: filled segment count 0..segments
  Side effects: none
  Stability: stable
  Docstring: Segments to light for inline speed meter (volume-style).
```

### `fan_control.panel_state` (stable CLI + dataclass)

```text
FanMeter:
  index: int
  label: str
  rpm: int
  pct_rpm: int          # 0-100 vs max_rpm
  segments: int         # 0..segments
  health: str           # red|yellow|green|gray  (off-floor → green; 0 rpm while desired on → red)

PanelState:
  ts: float
  pkg_c: float | None
  gpu_c: float | None
  unit: str             # echo of request
  level: int            # thermal guard 0-4
  apply_ok: bool | None
  actions: dict         # max_perf, no_turbo, gpu_clock_pct, gpu_power_frac
  trend: str
  health: str
  fans: list[FanMeter]  # cpu=fan1, gpu/video=fan3
  gpu_fan_on: bool      # True if desired fans.3 not off
  grind_score: float | None
  label: str            # rendered template
  tokens: dict          # raw token map (for tests / tooltip)

collect_panel_state(*, template: str, unit: str, history_path: Path | None = None) -> PanelState
  Errors: FileNotFoundError on missing thermal state → level=0, temps None (degraded, not raise)
  Side effects: appends one pkg sample to history_path (default /tmp/fan_control_trend.json), max 30 samples
  Stability: stable
  Docstring: One snapshot for the panel applet (temps, RPM, guard, trend, label).

main(argv: list[str] | None = None) -> int
  CLI: --template STR --unit c|f --json (default --json)
  stdout: single JSON object (PanelState)
  exit: 0 ok (even degraded); 2 bad args
  Side effects: history file write as above
  Stability: stable
```

### `scripts/thermal-guard-once` (stable)

```text
thermal-guard-once
  Runs: sudo -n /usr/bin/python3 <repo>/scripts/thermal-guard.py --once
        (or fan_control.thermal_guard --once with PYTHONPATH)
  exit: 0 apply_ok, 1 failure/permission
  Side effects: root writes intel_pstate/nvidia (same as existing guard)
  Stability: stable
  Never: shell interpolation of user strings
```

### Applet settings keys (`settings-schema.json`) — SSOT with JS binds

| key | type | default |
|-----|------|---------|
| `unit` | radiogroup | `"c"` (`{"Celsius":"c","Fahrenheit":"f"}`) |
| `label_template` | entry | `"{cpu}°{unit} {rpm1}"` |
| `panel_icon` | iconfilechooser | `"sensors-fan-symbolic"` |
| `show_icon` | switch | true |
| `refresh_secs` | spinbutton 1–30 | 3 |
| `launch_cli` | switch | true |
| `launch_gui` | switch | true |
| `show_grind` | switch | true |

Configure dialog = Cinnamon’s built-in applet settings UI (right-click → Configure) — **no custom GTK dialog** (YAGNI; schema covers format + toggles + icon picker).

### Applet JS surface (behavioral contract, not TS-typed)

```text
_refresh():
  spawn panel_state with bound template/unit → JSON
  set_applet_label(state.label) if show_icon/label settings allow
  set_applet_icon_name(panel_icon)
  health → icon color class or tooltip prefix
  rebuild popover rows (idempotent _updateMenuRows)

menu:
  health lights as colored labels (popup-error / popup-warning / default)
  one row per fan: [meter segments] label · rpm · °temp · trend arrow
  clock-caps row: max_perf%, turbo, GPU % from state.actions
  PopupSwitchMenuItem "GPU fan" → state.gpu_fan_on; toggled → spawn fan-gpu-on/off
  "Thermal guard: apply now" → spawn thermal-guard-once (no pkexec)
  optional: Open CLI / Open GUI if launch_* settings true
```

## 4. Function stubs

Planned paths — create with `NotImplementedError` bodies (G4 imports them):

```python
# packages/fan-control/fan_control/label_format.py
DEFAULT_LABEL_TEMPLATE = "{cpu}°{unit} {rpm1}"
LABEL_TOKENS = frozenset({...})

def unit_label(unit: str) -> str:
    """Display symbol for temperature unit (C/F)."""
    raise NotImplementedError

def c_to_display(celsius: float | None, unit: str) -> int | None:
    """Convert °C to rounded display value for unit."""
    raise NotImplementedError

def render_label(template: str, data: Mapping[str, object], *, unit: str) -> str:
    """Substitute whitelist tokens from data into panel template."""
    raise NotImplementedError

def trend_of(samples: Sequence[float], *, deadband: float = 1.0) -> str:
    """Temperature direction from recent °C samples with deadband."""
    raise NotImplementedError

def health_light(pkg_c: float | None, *, level: int, apply_ok: bool | None) -> str:
    """R/Y/G health light for panel and popover badges."""
    raise NotImplementedError

def meter_fill(rpm: int | None, *, max_rpm: int = 8000, segments: int = 5) -> int:
    """Segments to light for inline speed meter."""
    raise NotImplementedError
```

```python
# packages/fan-control/fan_control/panel_state.py
@dataclass(frozen=True)
class FanMeter:
    index: int
    label: str
    rpm: int
    pct_rpm: int
    segments: int
    health: str

@dataclass(frozen=True)
class PanelState:
    ts: float
    pkg_c: float | None
    gpu_c: float | None
    unit: str
    level: int
    apply_ok: bool | None
    actions: dict
    trend: str
    health: str
    fans: list[FanMeter]
    gpu_fan_on: bool
    grind_score: float | None
    label: str
    tokens: dict

def collect_panel_state(*, template: str, unit: str, history_path: Path | None = None) -> PanelState:
    """One snapshot for the panel applet (temps, RPM, guard, trend, label)."""
    raise NotImplementedError

def main(argv: list[str] | None = None) -> int:
    """CLI: print PanelState JSON for the Cinnamon applet."""
    raise NotImplementedError
```

```bash
#!/usr/bin/env bash
# scripts/thermal-guard-once — fixed-argv elevation, no shell interpolation
set -euo pipefail
# … resolve repo …
exec sudo -n env PYTHONPATH="$ROOT" /usr/bin/python3 -m fan_control.thermal_guard --once
```

## 5. Critical business logic

### Token substitution (`render_label`)

```
tokens = {k: format(data.get(k)) for k in LABEL_TOKENS if k in data}
# unit always resolved via unit_label(unit)
result = re.sub(r"\{([a-z0-9_]+)\}", lambda m: str(tokens.get(m.group(1), "")), template)
# collapse leftover "{" "}" artifacts from user typos: strip unmatched braces
return result[:48]
```

Worked example:

- template `{cpu}°{unit} · CPU {rpm1} · {health}`
- data: cpu=88.0→display 88, unit=c, rpm1=7400, health=green
- → `88°C · CPU 7400 · green`

### Trend (`trend_of`)

```
if len(samples) < 2: return "unknown"
delta = samples[-1] - samples[0]   # or median window of last 5
if delta >= deadband: return "rising"
if delta <= -deadband: return "falling"
return "stable"
```

History file: ring buffer length 30, atomic write (`tmp` + `os.replace`).

### Health thresholds (aligned with `ThermalGuard` defaults)

```
pkg None → gray
level >= 3 or pkg >= 97 or apply_ok is False → red
level >= 1 or pkg >= 90 → yellow
else green
```

### GPU fan toggle truth

```
desired = json(~/.config/fan_control/desired.json)
gpu_fan_on = not desired["fans"]["3"].get("off", False)
# switch ON  → spawn fan-gpu-on
# switch OFF → spawn fan-gpu-off
```

### Speed meter

```
segments = meter_fill(rpm, max_rpm=8000, segments=5)
# 0 rpm → 0; 600 (EC floor) → 1; 7400 → 5
# Render in JS as N filled + (5-N) dim St widgets, vertical stack, ~2×8 px each
```

## 6. Pain points & gotchas

| Area | Risk | Mitigation |
|------|------|------------|
| Platform | `iconfilechooser` default is icon **name** not path — custom SVG may need hicolor install | Ship curated names already installed under hicolor; document path form as fallback |
| Platform | Applet settings only load when Configure opened — binds must use `Settings.AppletSettings` not raw JSON | Follow bash-sensors pattern (`imports.ui.settings`) |
| Platform | PopupSwitch emits `toggled` — must ignore echo when we `setToggleState` from refresh | Flag `_updatingSwitch` |
| Data | Shared PWM reads pwm=0 while fans spin | Meter uses **RPM only**; pct from rpm/max_rpm |
| Data | thermal state missing (guard down) | Degraded PanelState, health gray, no exception |
| Data | Concurrent writers to trend file | Single applet writer + atomic replace; tolerate OSError |
| Security | Template injection | Whitelist tokens only; no format-spec from user (`{x.y}` rejected — only `{simple}`) |
| Security | Elevation | Fixed argv `sudo -n`; never `pkexec sh -c` |
| Ops | Applet spawn of Python every 3s | Keep collector light; if >200 ms, cache 2s |
| Process | JS/Python label drift | **Python is SSOT** — JS only displays `state.label` from JSON |

**Spikes (time-boxed 15 min each):** (1) `iconfilechooser` with hicolor SVG name on this Cinnamon; (2) vertical `St.BoxLayout` meter inside `PopupBaseMenuItem.addActor`; (3) `sudo -n` thermal-guard-once from applet context (PATH/env).

## 7. Test plan (G4)

Pure headless — always run. Applet JS: contract via schema JSON + spawn script smoke (no Cinnamon in CI).

```text
test_unit_label_c_f_and_rejects
  - unit_label("c")=="C"; unit_label("F")=="F"; ValueError on "k"
test_c_to_display_round_and_none
  - 88.4→88 °C; same → °F conversion; None→None; bad unit ValueError
test_render_label_tokens_and_unknown
  - full template; unknown {foo} → ""; length clamp 48; no crash on empty data
test_render_label_rejects_format_spec
  - "{cpu:.2f}" treated as unknown/empty or literal stripped — no exception
test_trend_rising_falling_stable_unknown
  - [80,81.5] deadband 1 → rising; [81.5,80] → falling; [80,80.2] → stable; [80] → unknown
test_health_light_thresholds
  - None→gray; 88 level0→green; 91 level0→yellow; 97→red; level4→red; apply_ok False→red
test_meter_fill_bounds
  - None→0; 600→≥1; 8000→5; segments clamp; max_rpm 0 safe → 0
test_collect_panel_state_from_fixtures
  - tmp thermal JSON + desired json + fake history → fans length 2, gpu_fan_on matches desired, label rendered
test_collect_panel_state_degraded_missing_thermal
  - no thermal file → level 0, health gray, exit main 0
test_panel_state_cli_json
  - main(["--unit","c","--json"]) prints JSON with keys label/trend/health/fans
test_settings_schema_valid
  - schema JSON parses; required keys; unit radiogroup options c/f; defaults match label_format
test_thermal_guard_once_script_fixed_argv
  - script contains sudo -n and --once; does not contain pkexec or bash -c
```

## 8. Self-criticism (round 1)

| Criticism | Status | Where |
|-----------|--------|-------|
| "There's a library for this" | answered in research.md | G2 reject freon/bash-sensors |
| pkexec/sudo footgun | fixed argv, no shell | §3 thermal-guard-once, test script |
| Template injection | whitelist + no format specs | §5 render_label, tests |
| Label logic forked in JS | Python SSOT returns `label` | §2 data flow |
| PWM zero lies about speed | RPM-only meters | §6 + hardware notes |
| Settings dialog scope creep | XletSettings schema only, no custom GTK | §3 / requirements OOS |
| Phones home | no network in collector | contracts side effects |
| Guard down = blank UI | degraded gray state | test_collect degraded |
| Icon chooser too big | curated iconfilechooser | research OOS |
| Volume meter looks wrong at floor RPM | segments floor to 1 when rpm>0 | §5 meter_fill example |
| Breaking enforcer/guard | no control-loop changes | architecture YAGNI |

## 9. Implementation order

1. **Stubs + contracts** — `label_format.py`, `panel_state.py` stubs; empty tests file (importable).
2. **G4 red tests** — write full test plan file; run → ImportError/NotImplementedError.
3. **Green core** — implement pure functions + collector; pytest green.
4. **Elevation script** — `thermal-guard-once`; shellcheck; local `sudo -n` smoke if permitted.
5. **Settings schema + applet JS** — bind settings; render from `state.label`; popover rows + switch + health lights + meter; remove pkexec path.
6. **Icons** — ensure curated SVGs present; default `sensors-fan-symbolic` or thinner custom.
7. **Runtime proof** — spawn collector; open Configure; toggle GPU switch; apply thermal guard without password; screenshot/label check.
8. **Gates** — pytest, flake8/mypy (where AGENTS defines), shellcheck; CHANGES/ISSUES; fossil commit path-limited.

Parallel-safe: (1–3) pure Python ∥ (4) script ∥ (5–6) applet after contracts frozen.

## 10. Exit & maintenance

- **Disable:** remove applet from panel; optional `show_icon` false keeps code inert. Collector is read-only — safe to leave.
- **Rollback:** git/fossil revert paths above; delete `thermal-guard-once`; restore previous `applet.js` from VCS.
- **Owner:** fan_control repo; ongoing cost low (Cinnamon API drift on major desktop upgrades only).
- **Deprecated later:** if Cinnamon replaces XletSettings, migrate schema keys; if tray supersedes applet, freeze applet at read-only status.

## Gate G3 checklist

- [x] Contracts with types/errors for public surfaces
- [x] Stubs specified at planned paths (created next step)
- [x] Critical logic + worked examples
- [x] Pain points + spike list
- [x] Named test plan with edge cases
- [x] Self-criticism rows mitigated
- [x] Parallel-safe implementation order
- [x] Domain naming only
- [x] No production behavior beyond stubs yet
