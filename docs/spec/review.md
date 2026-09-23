# Review: Fan Control panel surface

Artifacts: requirements.md · research.md · tech-spec.md  
Decision under review: DECISION: build — extend `fan-control@local` (label template, health/meter popover, GPU switch, XletSettings, fixed-argv thermal-guard-once)

## Venture / funding
- One-breath pitch: Panel fan gauge with traffic-light health, speed meters, and a one-switch GPU fan — no terminal, no password for “apply thermal guard.”
- Why now / why us: Applet already live and praised; pkexec prompt and raw temp string are the remaining friction; zero new deps.
- What would make us pass on this: Need for a full icon-theme browser or a second settings GUI would blow the session budget → already cut to OOS.
- Objections: none fatal — pure personal-tooling DX, not revenue work.

## Product management
- Scope creep risks: icon picker → full GtkIconChooser; custom GTK dialog; grind UI; freon fork. All listed Out of scope.
- What ships in v1 vs later: **v1** = settings-schema + Python SSOT (`label_format`, `panel_state`) + applet popover (lights, meters, trend, clock-caps, GPU switch) + `thermal-guard-once`. **Later** = icon theme browser, grind badges, i18n.
- Success metric: (1) panel label respects template + °C/°F after Configure; (2) “Thermal guard: apply now” runs with no password prompt; (3) GPU fan is a single switch showing on/off; (4) new pytest file green with full suite.
- Objections: none if OOS holds.

## DevOps / sysadmin
- Install, config, upgrade, rollback: applet already in `enabled-applets`; schema drops beside `applet.js`; helper in `scripts/` + optional `~/.local/bin`. Rollback = revert paths / remove UUID; collector is read-only.
- Failure modes in production: thermal JSON missing → gray degraded state (exit 0); `sudo -n` fails → helper exit 1, menu notify; concurrent trend writes → atomic replace.
- Observability without telemetry creep: local JSON + hwmon only; no network.
- Objections: host already has broad NOPASSWD — dedicated fixed-argv row is still preferred for audit clarity (nice-to-fix, not blocking).

## Sales / marketing (non-technical)
- Buyer sentence: “A small panel fan gauge that turns red when the laptop cooks, with one switch for the GPU fan.”
- Three demo moments: (1) glance icon+temp; (2) open popover → green/yellow/red + bar meters + trend arrow; (3) Configure → °F and new template without touching a file editor.
- Pricing/packaging implication (if any): none — part of fan_control.
- Objections: none.

## Security / privacy / civil society
- Threat model sketch: local user → applet → fixed helpers; elevation boundary at `sudo -n` fixed argv (`thermal_guard --once`); attacker who can already run code as user is out of band (same as rest of desktop).
- Data handled: PII? no. secrets? no. network by default? **no**.
- License, supply chain, disclosure path: project FOSS; Cinnamon host APIs only; no new packages.
- Objections: passwordless elevation widens local abuse slightly — accepted with fixed argv + no shell; operator already has NOPASSWD patterns on this host.

## End user (grandma / tired professional)
- Install to first success: applet already added → click → read lights; Configure for unit/template — **minutes, no terminal**.
- What confuses on first run: template tokens (documented in schema tooltip); first Configure open may need panel reload if schema was just added.
- Update dread factor (1–5): **2** — schema defaults match previous label behavior; easy rollback.
- Objections: must confirm Configure + iconfilechooser accepts hicolor name (15-min spike in tech-spec).

## Senior developer / maintainer
- Hardest 20% of the code: applet JS popover widgets (meter + switch echo guard) + keeping label logic only in Python.
- Parallel implementation risks: freeze contracts first (done); JS must not re-implement `render_label`.
- Six-month maintainer experience: boring — two small modules, one schema, one JS file; tests name the contracts.
- Objections: JS untested by pytest — mitigated by Python SSOT returning `label` + schema/script contract tests.

## Summary
- Top 3 risks (ranked): (1) Cinnamon settings/iconfilechooser quirks; (2) meter/switch polish in PopupMenu; (3) `sudo -n` from applet env/PATH.
- Must-fix before GO (if any): none — spikes time-boxed in implementation.
- Nice-to-fix later: dedicated sudoers row for thermal-guard-once only; thinner custom fan SVG variants.

## Operator checklist (must all be true)

- [x] Feasible with listed constraints and rough cost acceptable (~4–8 h, zero new deps)
- [x] Necessity gate passed — not vanity, not "didn't look" (G2 research on-disk)
- [x] DECISION line is adopt/fork/build/stop and matches artifacts (`DECISION: build`)
- [x] Pitch is clear to a non-technical buyer (or track is internal-only)
- [x] Grandma test path written if this is a user-facing install
- [x] Security/privacy stance explicit; no surprise network/telemetry
- [x] Deeper-problem check was "No" or refactor comes first (all No)
- [x] Exit/rollback and maintenance owner named (fan_control repo)
- [x] Values conflicts acknowledged (passwordless elevation + template injection → fixed argv + whitelist)
- [ ] **Operator: GO / NO-GO**
