# Requirements: Fan Control panel surface (Cinnamon applet + observability)

## Framing (five lines)
- What is it: a Cinnamon panel applet (and matching popover) that shows live fan/thermal state with health indicators and a compact fan-speed meter, plus a settings dialog for display format and app toggles.
- Why it exists: the current applet label is a raw temperature string with two separate GPU-fan menu items and no health/trend observability; operators cannot see throttling state, clock limits, or temp direction at a glance.
- Problem: users must open a terminal or the full GUI to learn whether thermal guard is active, which clocks are capped, whether temps are rising or falling, or to flip the GPU fan — friction every few minutes on a machine that runs hot under load.
- How it solves it (better): one glanceable panel icon + popover with color-coded health badges, a segmented inline fan-speed meter, trend arrows, and toggle controls — all fed by the existing thermal-guard/grind state JSON, with unit and format choices persisted in a settings dialog.
- Who it is for: primary — the operator of this fan_control install on Cinnamon; secondary — anyone packaging the applet for other Cinnamon desktops.

## Domain DSL
| Term | Meaning in this field | We will use |
|------|----------------------|-------------|
| applet | Cinnamon panel plugin (JS, `*.@local` UUID) | `applet` |
| panel label | text shown in the panel next to the icon | `panel_label` |
| popover / popup menu | menu opened on applet click | `menu` |
| health indicator | red/yellow/green status light (badge) | `health_light` |
| fan-speed meter | small vertical segmented bar (like volume/equalizer) | `speed_meter` |
| temperature unit | °C vs °F display choice | `unit` |
| display template | user-controlled format string for the panel label | `label_template` |
| thermal-guard level | integer 0–4 throttle policy step (see thermal_guard.py) | `guard_level` |
| clock cap | current max_perf_pct / turbo / GPU -lgc limits | `clock_caps` |
| temperature trend | rising / falling / stable over recent samples | `trend` |
| GPU fan toggle | single switch (on = max, off = hold floor) replacing two menu items | `gpu_fan_toggle` |
| elevation | privilege needed to write intel_pstate / nvidia-smi / thermal-guard | `elevation` |

Rules: code, identifiers, and docs use the right-hand column only.

## Audience tracks

### If developer / internal tooling
- Enablement: panel status reads drop from "open terminal → fanctl status" (N=4 steps) to "glance at panel" (N=0).
- Efficiency: throttle level, clock caps, and temp trend visible without reading `/tmp/thermal_guard_state.json` or logs.
- Exit effort if we abandon it: low — applet is self-contained JS + existing Python state JSON; revert UUID from `enabled-applets`.
- Maintenance appetite: yes — owned by fan_control repo; no upstream Cinnamon dependency beyond stable PopupMenu API.

### If boxed / downloadable product
- Buyer's five questions: (1) Is my machine cool? health_light + trend. (2) Are fans doing their job? speed_meter + RPM. (3) Is it throttling? guard_level + clock_caps row. (4) Can I change units/format? settings dialog. (5) Can I flip the GPU fan without a terminal? gpu_fan_toggle.
- Grandma test: add applet → see green/yellow/red light and a fan meter; one click opens popover; toggle is a switch, not two competing menu items; settings dialog has °C/°F radio and an icon picker.
- Update policy: label template and unit persist across applet reloads (`~/.config/fan_control/applet_settings.json`); no silent format breakage.
- What they tell a friend in a sentence: "It's a tiny panel fan gauge that turns red when the laptop cooks itself and lets me flip the GPU fan with one switch."

## Steelman
A single Cinnamon `TextIconApplet` whose panel label is rendered from a user-editable template (tokens like `{cpu}`, `{gpu}`, `{rpm1}`, `{unit}`), whose icon is a minimal fan SVG selectable from a small curated set, and whose popover is a structured status board: one row per sensor with a health_light badge, a speed_meter (vertical segments scaled to RPM or duty), a trend arrow, a clock-caps summary, a single GPU-fan Switch, a guard-level indicator, and a gear that opens a GTK settings dialog (unit radio, template presets, icon selector, app-launch toggles). Thermal-guard activation is a no-password path (systemd user unit or passwordless polkit rule for `fan_control.thermal-guard`) so the menu item never prompts. All display data is read from the existing JSON state files — the applet stays a pure consumer of `fan_control` headless state; no new privileged reads.

## Critique of the steelman
- Cost / time: medium — applet JS rework (~300–400 lines), settings dialog (GTK via Python or Cinnamon `Settings` API), polkit/systemd helper for passwordless guard, label-template engine with tests. Roughly 1–2 focused sessions, not a multi-day project.
- Risks and failure modes: (a) Cinnamon PopupMenu API quirks (badges/switches differ across 5.x/6.x) — mitigate by copying patterns from installed applets (`defense-status@local`); (b) template injection / broken labels from user format strings — clamp and fall back to a safe default; (c) passwordless elevation widens attack surface — restrict polkit action to a single fixed argv (`thermal-guard --once`), never a shell; (d) RPM/duty sources can be stale or shared-PWM-zero — always prefer RPM, show `—` when missing.
- What it forces us to support forever: settings schema, template token set, icon asset set, the polkit/systemd helper, and the health/trend thresholds — all must be versioned and documented.
- Alternatives that are 80% good enough: (1) keep current applet, only recolor icon + add trend string — ~20% of effort, misses template/settings/toggle asks; (2) ship only the GTK slider tray with badges and skip Cinnamon applet — abandons the panel surface the user just praised; (3) adopt an existing Cinnamon sensor applet (e.g. freon) and fork — needs research at G2; may lack fan-duty meter + our state JSON.

## Values conflicts
| Tension | Field norm | Our position |
|---------|------------|--------------|
| Passwordless thermal-guard activation vs least-privilege | desktop apps often `pkexec` with user password | use a narrow polkit rule or systemd `--user` path that only runs the fixed guard binary; no shell, no free-form argv |
| Rich panel telemetry vs privacy | status applets often ship network/telemetry | read only local `/tmp/*_state.json` + hwmon; zero network, zero telemetry |
| User-editable format templates vs injection | format strings can include unexpected tokens | whitelist token set; escape/strip non-token text; fall back on parse error |

## Out of scope
- Icon selector beyond a **curated set of 4–6 local SVGs** (full icon-theme browser / GtkIconChooser is a larger project — research only at G2, do not block on it).
- Rewriting the GTK slider tray or full GUI; they stay as optional launch targets toggled from settings.
- New sensor sources (mic/grind pipeline UI); grind score may appear as a token if already in state JSON, but no grind-specific controls.
- Windows/macOS or non-Cinnamon desktops.
- Changing thermal-guard policy thresholds or fan enforcer write order (read-only observability + activation path only).
- Multi-language i18n of the applet (English labels only for now).

## Open questions (blockers only)
- Passwordless elevation mechanism: systemd `--user` unit vs polkit `.policy` for `fan_control.thermal-guard --once` — decide at G2 (research), both are viable; do not block G1.
- Whether Cinnamon 6.6 PopupMenu supports styled badge/switch widgets natively or needs custom `PopupMenuIconMenuItem` / CSS — confirm at G2/G3 before locking the popover layout.
