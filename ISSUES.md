# ISSUES.md — fan_control (project)

**Format version:** `issues/v2`  
**Scope:** project bugs/friction — host harness issues stay in `~/ISSUES.md`.  
**Machine parse:** `node --experimental-strip-types ~/.config/opencode/scripts/md-logs.ts issues` (host tool).  

| Field | Values |
|-------|--------|
| `id` | `ISS-NNN` project-local |
| `status` | `open` \| `applied` \| `parked` \| `wontfix` |
| `severity` | `high` \| `medium` \| `low` \| `info` |
| **Potential fix** | always |
| **Applied fix** | commit-style when `applied` |

---

## ISS-001 — fanctl hold can fail on transient PWM collapse sample

- **status:** `open` · **severity:** `low` · **date:** 2026-09-22
- **tags:** fanctl, hold, ec

**What:** `fanctl hold` can exit 4 when one sample reads mixed/zero PWM
(EC glitch or brief enforcer write window) even if duty recovers within the
enforcer interval (1.5s). ~1/4 runs; 0.15s raw poll often sees zero bad samples.
Final sample usually 255/255. Mirrors host-era observation.

**Potential fix:** Require N consecutive bad samples or duration ≥ one
enforcer interval before FAIL; report `flaps` vs sustained `collapses`.

---

## ISS-002 — Shared PWM register reads 0 while fans spin

- **status:** `open` · **severity:** `medium` · **date:** 2026-09-23
- **tags:** ec, shared-pwm, triage, hwmon

**What:** With GPU-off hold (desired fan1=255, fan3=off), sysfs `pwm1`/`pwm3`
and cooling levels often **all read 0** while `fan1_input` stays 7300–7500 and
`fan3_input` is at EC floor (~600). Triage that used PWM alone false-failed
safety/shared/desired. **Mitigation landed:** RPM-aware triage (this commit).

**Potential fix:** Document EC readback; or drive only cooling levels and treat
PWM as write-only; or re-read after enforcer tick with delay.

---

## ISS-003 — Package ≥95°C under agent load on both profiles

- **status:** `open` · **severity:** `medium` · **date:** 2026-09-23
- **tags:** thermal, temp, load

**What:** A/B `fan-sample` (n=10 each): `both_max` pkg_med **99.5°C** @ load1
med 3.91; `gpu_off` pkg_med **100°C** @ load1 med 3.68. **Heat tracks load,
not GPU-off** — same thermal envelope. HARDWARE_NOTES GOOD range (80–91°C)
was under lighter load. `fanctl triage` exits 4 solely on temp fail.

**Potential fix:** Triage temp threshold vs load1 (or warn-only when both
profiles match); reduce concurrent agent load during thermal tests; verify
paste/ambient if 100°C persists at load1&lt;1.

---

## ISS-004 — Tray/Slider XApp.StatusIcon may not appear in Cinnamon panel

- **status:** `open` · **severity:** `medium` · **date:** 2026-09-23
- **tags:** tray, cinnamon, xapp, desktop

**What:** Processes stay up (`fan_control.gui.tray`, `slider_tray`) with X
windows **IsUnMapped** (normal for StatusIcon), but operator reported no
visible desklet/applet/taskbar control. Desktop+autostart entries installed;
icon name set to themed `indicator-sensors-fan`. Visibility not confirmed via
screenshot.

**Potential fix:** Confirm Cinnamon status-area registration; fall back to
`Gtk.StatusIcon`/Ayatana AppIndicator; or ship a Cinnamon applet `.json`.

---

## Backlog / parked

| id | note |
|----|------|
| — | fanviz remains a separate untracked sibling until promoted into this repo |
