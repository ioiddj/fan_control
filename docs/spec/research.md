# Research: Fan Control panel surface

## Restated requirement (one paragraph)

Ship a Cinnamon panel applet that (a) shows a minimal fan icon plus a user-templated label with unit choice (°C/°F), (b) opens a styled popover with health lights (R/Y/G), inline vertical speed meters for each fan, temp trend, thermal-guard level and clock-cap observability, and a single GPU-fan on/off switch, and (c) exposes a settings dialog (label template, unit, curated icon picker, CLI/GUI launch toggles) — with thermal-guard activation that never prompts for a password — while remaining a pure consumer of existing `fan_control` headless state JSON (no new privileged reads, no network).

## Search protocol (queries run, offline-first)

| Query | Where | Result |
|-------|-------|--------|
| `find /usr/share/cinnamon/applets -iname '*fan*'/'*sensor*'` | local FS | no stock fan/sensor applet; sensors packages are MATE/GNOME (`mate-sensors-applet`, `sensors-applet`) |
| `apt-cache search freon / sensors-applet` | apt | freon not packaged here; mate-sensors-applet is MATE-only |
| installed applets under `~/.local/share/cinnamon/applets` | local FS | `bash-sensors@pkkk`, `defense-status@local`, `fan-control@local`, etc. |
| `rg PopupSwitchMenuItem /usr/share/cinnamon/js/ui/popupMenu.js` | Cinnamon 6.6.9 source | `PopupSwitchMenuItem` present (line 906); `PopupImageMenuItem` deprecated |
| `rg settings-schema.json` under system + user applets | local FS | Cinnamon **XletSettings** pattern widely used; types include `combobox`, `iconfilechooser`, `filechooser` |
| `rg popup-error-menu-item\|popup-warning-menu-item` | Cinnamon CSS/classes | stock classes for red/warn text in menus |
| fan icons under Papirus / kora / hicolor | local FS | `sensors-fan-symbolic`, `freon-fan-symbolic`, `indicator-sensors-fan`, `mate-sensors-applet-fan`, `xsi-fan-symbolic`, our `fan-control.svg` |
| `sudo -l`, `/etc/sudoers.d/*` | host | user already has `(root) NOPASSWD: ALL` plus fixed-argv NOPASSWD rows; repo already ships `setup-sudoers.sh` fixed-argv pattern |
| `pkexec` usage in current applet | repo | `applet.js:93` uses `pkexec` → prompts (this is the elevation bug) |
| polkit `allow_active>yes` examples | `/usr/share/polkit-1/actions` | present (fwupd, cinnamon power, rtkit) — viable alternative |
| thermal state schema | `/tmp/thermal_guard_state.json` | already has `level`, `actions.{max_perf,no_turbo,gpu_clock_pct,gpu_power_frac}`, `pkg_c`, `gpu_c`, `apply_ok` |
| RPM readers | `packages/fan-control/fan_control/hardware.py` | `fan.rpm` from hwmon; shared-PWM zero duty → **always prefer RPM** |

Network searches were not required: platform APIs and icons are fully discoverable on-disk (offline-first). No third-party package needs to be added.

## Candidate table

| Candidate | License | Maintained? | Fit (0–5) | Telemetry/lock-in | Decision | Why |
|-----------|---------|-------------|-----------|-------------------|----------|-----|
| Extend `fan-control@local` (own applet) | project (FOSS) | yes (this repo) | 5 | none / offline | **adopt (as base)** | already installed, enabled, feeds correct state JSON; only surface is missing |
| Cinnamon platform: `Settings.AppletSettings` + `settings-schema.json` | GPL (Cinnamon) | yes (Cinnamon 6.6.9) | 5 | none | **adopt** | native settings dialog; supports `combobox`, `iconfilechooser` (curated SVG picker without custom GTK) |
| Cinnamon `PopupSwitchMenuItem` + style classes / `St` widgets in menu | GPL (Cinnamon) | yes | 5 | none | **adopt** | GPU-fan switch, health light classes, custom meter row via `St.BoxLayout` (pattern proven in feedreader/CommandRunner) |
| Fork `bash-sensors@pkkk` | GPL | community | 2 | shell-script flexibility | **reject** | label-from-shell is a poor fit for structured badge/meter board; would still need most of our UI |
| Fork / package **freon** or **mate-sensors-applet** | GPL | community / Mint | 1 | none | **reject** | not installed; freon absent from apt here; MATE applet not a Cinnamon TextIconApplet; neither knows our thermal-guard/`desired.json` semantics |
| Fork `defense-status@local` health-board pattern | local | yes | 4 | none | **adopt (pattern only)** | R/Y/G status rows + `popup-error/warning-menu-item` classes already proven on this host |
| Full GTK icon chooser (`GtkIconChooser` / theme browser) | n/a | — | 3 | n/a | **reject (out of scope)** | requirements mark full theme browser OOS; `iconfilechooser` + curated list covers the ask |
| Separate Python GTK settings app | project | — | 3 | none | **reject** | duplicates XletSettings; two runtimes for one dialog |
| polkit `.policy` `allow_active=yes` for fixed path | n/a | — | 4 | n/a | **backup** | works without password; needs root install of policy file |
| `sudo -n` fixed-argv wrapper (repo pattern) | n/a | yes (this host) | 5 | none | **adopt** | host already NOPASSWD-capable; same pattern as `fan-gpu-off` / `setup-sudoers.sh`; no pkexec prompt |

## Uniqueness statement (why not pure adopt)

1. **Gap:** No existing Cinnamon/MATE sensor applet consumes `fan_control`'s thermal-guard state (`level`, `actions`, `apply_ok`), enforcer `desired.json` (GPU fan intent), and hwmon RPM together to render health lights + speed meters + clock-cap row + one-switch GPU control. Off-the-shelves show temps/fans generically; they do not model *our* throttle policy or *our* hold-off fan intent.
2. **Gap type:** **Integration** (domain state + elevation UX), not missing low-level UI tech — Cinnamon already provides switches, settings schema, icon chooser type, and CSS status classes.
3. **Fashion / ownership?** No — building the thin consumer is cheaper than forking freon/bash-sensors and rewriting them against our state files anyway.
4. **18-month maintainer:** fan_control repo (same owner as today). Surface stays thin: read JSON → render; writes only through existing helpers (`fan-gpu-*`, `thermal-guard` wrapper).

## Deeper-problem check

| Question | Answer |
|----------|--------|
| Forces a god module / circular deps / rewrite? | **No** — new code is (i) applet JS consumer, (ii) optional small `label_template`/`trend` helpers in Python (headless, testable), (iii) fixed-argv elevation wrapper. No change to enforcer/guard control loops. |
| Smaller refactor removes the need? | **No** — gap is presentation + settings + elevation UX, not a missing protocol (state JSON already exists and is versioned by practice). |
| Symptom of bad boundary (GUI owning state)? | **No** — requirements force pure consumer; writes go through existing CLI/helpers. |
| Contradicts project goals? | **No** — headless core / thin GUI is exactly AGENTS “Principled shape”. |

All answers **No** → proceed to build branch.

## Cost ledger

| Item | Cost (time + ongoing) | Justification | Exit path |
|------|------------------------|---------------|-----------|
| Extend `fan-control@local` JS (~2× current size) | ~half day + Ongoing applet maintenance | required surface | remove UUID from `enabled-applets` |
| `settings-schema.json` + XletSettings binds | ~1–2 h | native settings dialog, unit/template/icon/toggles | delete schema; defaults apply |
| Minimal fan SVG variants (curated 4–6) | ~1 h | user icon choice | fall back to `sensors-fan-symbolic` |
| `label_template` / `trend` pure helpers + tests | ~2 h | testable formatting; F1 gate | keep (small) |
| Fixed-argv elevation wrapper (`thermal-guard-once`) + optional sudoers row | ~30–60 min | remove pkexec password prompt | delete wrapper; restore pkexec |
| **New third-party packages** | **0** | platform + stdlib only | n/a |

## Values / ecosystem notes

- **Telemetry:** none — local JSON + hwmon only; no network.
- **License:** applet lives in this FOSS project; Cinnamon APIs are GPL host APIs (integration, not linking a new dep).
- **Elevation surface:** only fixed argv (`thermal-guard --once` / enforcer helpers already used). Prefer `sudo -n` wrapper matching repo convention; polkit `allow_active=yes` is backup if operator wants pkexec UX without password. Never pass shell strings to elevated helpers.
- **Exit:** remove applet from panel + drop sudoers row → ≤1 day, no data migration.

## Final decision

**DECISION: build** — target name: `fan-control@local` surface upgrade (Cinnamon applet + XletSettings schema + pure `label_template`/`trend` helpers + fixed-argv `thermal-guard-once` elevation wrapper). Platform pieces **adopted**: XletSettings/`settings-schema.json`, `PopupSwitchMenuItem`, `iconfilechooser`, stock status CSS classes, existing state JSON contract. Full icon-theme browser and MATE/freon forks **rejected** (scope + fit).

Rough cost: **~4–8 hours** across one focused session (applet JS bulk of it); no new dependencies.
