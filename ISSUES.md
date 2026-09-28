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

**Mitigation landed:** Cinnamon applet `fan-control@local` (panel label + menu) +
tray `set_icon_name("fan-control")` with hicolor SVG. **Open:** operator must confirm
panel icon after Cinnamon reload / Add Applets.

**Potential fix:** Confirm Cinnamon status-area registration; fall back to
`Gtk.StatusIcon`/Ayatana AppIndicator; or ship a Cinnamon applet `.json`.

---

## ISS-005 — Thermal guard level oscillates under bursty load

- **status:** `open` · **severity:** `medium` · **date:** 2026-09-23
- **tags:** thermal, throttle, hysteresis

**What:** With `thermal-guard.service` active, level flaps 1↔4 as package swings 90–100°C under opencode bursts (2s sample). `max_perf` toggles 25↔85. Protects hardware but may feel uneven.

**Potential fix:** Longer sample interval under level>0; PID-style max_perf; raise exit hold; lower warn thresholds to enter earlier and stay.

---

## ISS-006 — Grind acoustic path returns zero features (mic silence)

- **status:** `open` · **severity:** `medium` · **date:** 2026-09-23
- **tags:** grind, acoustic, mic

**What:** `grind-sample --once` returns `rms=0 crest=0` while `rpm3=600` (fan held off). Mic path may need default source selection, higher gain, or fan-on samples. Detector falls back to RPM-only score when features are zero.

**Potential fix:** List/select default ALSA/PipeWire source; capture while fan is intentionally run at grind-prone PWM for labeled baseline; document quiet-room vs laptop-fan-on protocol.

---

## ISS-007 — Applet Configure/settings not visually confirmed

- **status:** `open` · **severity:** `low` · **date:** 2026-09-23
- **tags:** cinnamon, applet, settings, desktop

**What:** New `settings-schema.json` + rewritten `applet.js` installed and
enabled (`panel1:right:31:fan-control@local`), but Configure dialog, icon
file chooser, and meter/switch rendering have not been screenshot-confirmed
in a live Cinnamon session this session. D-Bus `reloadApplets` not available
on this shell build.

**Potential fix:** Reload applet (remove/re-add or `cinnamon --replace`);
right-click → Configure; verify °C/°F + template + GPU switch; note result
on this issue.

---

## ISS-008 — Iconfilechooser may need installed hicolor name not path

- **status:** `open` · **severity:** `low` · **date:** 2026-09-23
- **tags:** cinnamon, icons, settings

**What:** Schema uses `iconfilechooser` with default `sensors-fan-symbolic`.
If the picker stores an absolute path to a non-theme SVG, `set_applet_icon_name`
may fail; path form needs a file-based icon setter.

**Potential fix:** Prefer theme names from curated list; if path, branch on
`/` in setting and use file-based icon API; ship 2–3 minimal fan SVGs in
hicolor status/.

---

## ISS-009 — Intermediate PWM duty is inert unless the cooling level is driven too

- **status:** `applied` · **severity:** `high` · **date:** 2026-09-27
- **tags:** ec, pwm, hardware-truth, ui-honesty

**What:** A duty sweep driven through intent (so the enforcer held each value
for 4 s, GPU fan off throughout) produced **no speed change at all**:

| intent pwm1 | fan1 rpm | cooling level read |
|---|---|---|
| 255 | 7300 | 0 |
| 128 | 7300 | 0 |
| 1 | 7300 | 2 |
| 255 (restored) | 7300 | 0 |

So on this m15 R2 the CPU fan is effectively **binary**: full speed, or off.
A 0-100% speed slider or dial would be decorative — it would move, it would
report a duty, and the fan would not change. `gui/slider_tray.py` is
precisely such a slider surface, which is the most likely reason the tray
looked non-functional.

**Mechanism (from `scripts/fan_enforcer.py:apply_once`):** the discrete
cooling level is set to `2` (full) only when `duty >= 255`; at any lower duty
the level is left at whatever it was, and `cur_state` is sticky. The enforcer
writes `pwm1 = 128`, but the EC keeps driving the level it was last given, so
the raw PWM write is ignored. This is the same EC behaviour
`HARDWARE_NOTES.md` records as "discrete levels are more reliable than raw
PWM" — now measured rather than assumed.


**Applied fix:** `scripts/fan_enforcer.py:apply_once` now writes the discrete
cooling level for *every* non-auto state (`2` at duty >= 255, else `1`)
instead of only at duty >= 255, because `cur_state` is sticky and a raw PWM
write alone is discarded. `fan_control/states.py` is the new SSOT for the four
states the hardware actually has, with the measured rpm band and settle time
for each, and both the enforcer and any UI bind from it.

**Second, larger defect found while verifying the above:** the daemon resolved
its state file as `$FAN_DESIRED_STATE` -> `~/.config/fan_control/desired.json`
-> `/etc/fan-control/desired.json`, so the **legacy home copy won** and every
write the new persistence spine made to `/etc` was silently ignored. Symptom:
`LOW` did nothing and the cooling level read 0 at all times, because the daemon
was still holding a hand-edited `255/0` from the home file. Fixed by pinning
`Environment=FAN_DESIRED_STATE=/etc/fan-control/desired.json` in the unit, so
the daemon and the control surface cannot read different files. This is the
drift risk `CHG-68` recorded as deliberately unfixed; it is now fixed.

**Verified at runtime, both directions:** with intent `{1:128, 3:auto}` the CPU
fan steps 7300 -> 4300 rpm and holds (cooling level reads 1) with package temp
flat at 73-77 C; restoring `{1:255, 3:0}` returns it to 7300 rpm. Note the
`LOW` band is only reachable while the GPU fan is **not** held off, because the
compensation rule forces CPU to full whenever GPU is off - a real product
conflict the UI must surface rather than silently resolve.

**Potential fix:** Treat the hardware's real state set as the contract:
`FULL`, `OFF` (EC floor ~500-700 rpm), `AUTO`. Expose only those in any UI, and
have the enforcer drive the **cooling level** rather than raw PWM for non-max
duties. Before building a continuous control, measure whether level `1`
(MEDIUM) gives a genuinely distinct, stable speed; if it does, the honest UI is
a 3-4 state selector, not a dial. A dial is only shippable if a measured
duty-to-rpm curve exists to back it.

---

## Backlog / parked

| id | note |
|----|------|
| — | fanviz remains a separate untracked sibling until promoted into this repo |
| — | Full icon-theme browser deferred (G2/G5 OOS) — curated iconfilechooser only |
