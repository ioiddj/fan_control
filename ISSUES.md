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
| — | ~~fanviz remains a separate untracked sibling until promoted into this repo~~ — **done**, CHG-015: it is now `packages/fanviz`, a tracked workspace member, and the duplicated `fan_control/gui/fan_viz.py` is deleted |
| — | Full icon-theme browser deferred (G2/G5 OOS) — curated iconfilechooser only |
| — | The Cinnamon applet hardcodes a checkout path (`$HOME/fan_control`), which no longer exists; it needs a per-machine setting |

## ISS-010 — the EC cooling level is SHARED: "CPU on, GPU off" is not expressible, and the enforcer silently turns the CPU fan off

- **status:** `open` (workaround in place; enforcer left stopped on purpose)
- **severity:** `high`
- **date:** 2026-09-30
- **tags:** dell-smm, alienware, m15-r2, fan-control, ec, thermal

**What.** The m15 R2 EC exposes one shared cooling level. Verified directly by
hand with the enforcer stopped:

```
write cooling_device23 (dell-smm-fan1) cur_state=2   ->  cd23=2 cd24=2
write cooling_device24 (dell-smm-fan3) cur_state=0   ->  cd23=0 cd24=0   <-- fan1 zeroed too
```

`cur_state` is not per-fan. The second write governs both. Therefore the
intended "Broken GPU Fan" posture (fan1 max + fan3 off) is **not expressible**
through this interface: commanding fan3 off necessarily commands fan1 off.

**How this went wrong.** `fan_enforcer.py:225-244` writes on-fans first then
off-fans last, and the comment claims that ordering keeps a grinding fan
commanded off. It does — but because the level is shared, the off-fan write
lands on the whole bus and the on-fan is clobbered. So the enforcer faithfully
enforces an intent file that says "CPU max, GPU off" and produces **both fans
off**. `desired.json` (`/etc/fan-control/desired.json`) held that intent during
this session; the enforcer was the thing turning the CPU fan off every 1.5 s.

**Why nobody noticed for hours.** `dell_smm` `fan1_input` reported 7100–7300 rpm
against a stated `fan1_max` of 3900 — an impossible value that read as "CPU fan
at full, profile holding". `fanctl status` displayed the same figure. The
trustworthy signal is `cooling_device23/cur_state`, which read **0** the entire
time. The operator heard the silence before the tooling reported it.

**Potentially misleading tooling found alongside.**
- `fanctl status` reports `desired=~/.config/fan_control/desired.json`, but the
  enforcer reads `/etc/fan-control/desired.json` (see `intent.py`: the home path
  is a read-only legacy fallback that "nothing writes any more"). So `status`
  names a file that is not in force.
- `fanctl apply` writes that same legacy path, which is why an applied profile
  silently reverted after ~30 s until intent was written via `intent.save()`.

**Workaround in place (2026-09-30).** Enforcer **stopped** and the EC level
driven directly to a single shared value:

| level | fan1 | fan3 | package |
|---|---|---|---|
| 0 | off | off | unsafe |
| **1** | **~2500–3500 rpm** | **~2200–2800 rpm** | **59 °C idle, 93 °C under 6-core load** |
| 2 | ~3800 rpm | ~3500 rpm | 57 °C idle |

Level 1 gives the intended effect as closely as the hardware allows: the CPU fan
runs and genuinely cools, the GPU fan turns slowly enough to quiet the grind but
still moves air, and the GPU stays ~50 °C. `thermal-guard.service` remains the
backstop for the CPU.

**Revert / restore.** `sudo systemctl start fan-enforcer` restores the
(incorrect) intended posture — which will stop the CPU fan. `sudo systemctl stop
fan-enforcer` + `echo 2 | sudo tee /sys/class/thermal/cooling_device23/cur_state`
returns to full. Neither survives reboot: `/etc/fan-control/desired.json` still
encodes the unachievable intent, so a reboot re-enables the enforcer and
re-off's both fans. **A fix is needed before the next reboot.**

**Fix, not yet done.** Teach the enforcer the shared-level constraint: refuse or
rewrite a mixed "on + off" intent to the nearest achievable shared level (1)
instead of silently zeroing the CPU fan, and surface the conflict at apply time.
Also make `status` report the EC level and the in-force intent path, and drop
the over-max RPM reading rather than printing it as evidence.

**Progress (2026-10-22).** Two of the three parts are done, and the third was
already done before this:

* *The mixed intent is refused* — the daemon has done this since 2026-09-30
  (`resolve_intents` drops the off request and says so). What was missing was
  that **every other surface did not**: `hardware.apply_fans` wrote the
  off-fan's level 0 after the on-fan's duty, and the GUI slider tray wrote
  level 0 when the GPU slider was dragged to 0. Both stopped the CPU fan —
  through the control surface rather than through the daemon. There is now
  one writer of the register (`fan_control.ec`), every surface goes through
  it, and a gate fails if a second writer appears (CHG-016).
* *`status` reports the in-force intent path and flags the over-max RPM* —
  already done: `fanctl status` prints `desired=/etc/fan-control/desired.json`
  and marks the 7300 rpm reading `IMPLAUSIBLE (rpm_max=3900)` with the note
  that the tach reading is not evidence of health.
* *Surface the conflict at apply time* — **still open.** The write path
  degrades the request and records the note, but `fanctl apply` does not yet
  print that the GPU-off request was dropped, and the intent file still
  encodes the unachievable posture. The honest fix is to say so at apply
  time and to stop recording a posture the hardware cannot hold.

**Still open on the machine.** The intent file encodes "CPU max + GPU off",
which the shared register cannot express. The daemon degrades it and the
latch holds the GPU fan off, so the live posture is right; but nothing
rewrites the *recorded* intent to say what is actually achievable.

## ISS-011 — merge the enforcer and the control surface; they fight, and the seam is the bug farm

- **status:** `open` (item 1 landed in the repository 2026-10-22; the live
  cutover is pending)
- **severity:** `high`
- **date:** 2026-09-30
- **tags:** architecture, dual-write, intent, drift

**What.** The root enforcer (`scripts/fan_enforcer.py`, 312 lines, run as root by
`fan-enforcer.service` from a **vendored copy** at
`/usr/local/lib/fan-control/fan_enforcer.py`) and the control surfaces
(`fan_control/ctl.py`, `hardware.py`, `intent.py`, the TUI, the GTK surface) are
two independent programs that meet only at `/etc/fan-control/desired.json`. They
have duplicated implementations of the same hardware primitives —
`find_cooling_device`, `_read_int_file`/`_write_int_file`, and the pwm/level
write sequence exist in both trees.

**Why it keeps biting.** Every defect found on 2026-09-30 lived in that seam:

| Defect | Where the seam caused it |
|---|---|
| Applied profiles reverted after ~30 s | `cmd_apply` wrote `~/.config/fan_control/desired.json`; the enforcer reads `/etc/...` (`intent.py` calls the home path a read-only legacy fallback that "nothing writes any more") |
| `fanctl status` named a file not in force | it reported the legacy path while the system path was in force |
| The CPU fan was silently switched off | duplicated write-order logic in two trees; `fan_enforcer.py` believed "off-fans last" preserved the CPU duty, `hardware.py` believed the same, and both were wrong (ISS-010) |
| Drift between repo and live copy | the enforcer is vendored and installed by hand; nothing checks the two match |

**Progress (2026-10-22) — item 1 LANDED, and the seam turned out to be the
bug that was still live.**

The fold is done in the repository: the daemon is `fan_control.enforce`, the
EC write path is `fan_control.ec`, `scripts/fan_enforcer.py` is a shim, the
unit runs `python -m fan_control.enforce` out of the installed package, and a
new gate (`scripts/check_ec_path.py`) fails if a second writer of the shared
register ever appears. CHG-016.

The finding that justifies the work: **the control surface was the one
stopping the CPU fan.** `hardware.apply_fans` wrote the off-fan's
`cur_state=0` *after* the on-fan's duty, so `fanctl apply --profile "Broken
GPU Fan"` zeroed the CPU fan on the shared register — the daemon refused
exactly that, and each copy was tested against itself. The GUI slider tray
had a third copy, which wrote level 0 when the GPU slider was dragged to 0.
Every one of those is now gone; the register has one writer.

What is **not** done: the live cutover. The deb install that switches the
running unit over restarts the enforcer, so it was not performed. Until it
is, the vendored copy is still on disk (nothing runs it) and the unit still
points at it. The state is reported by `scripts/install.sh --health` and by a
skip with a reason in the suite — not hidden.

Item 4 is now stronger than it was: the health check compares the *installed
package module* with the working copy, and the gate asserts the unit runs the
package module at all.

**Progress (2026-10-01).** Item 2 is **partly landed**; items 1, 3 and 4 are
not, and the issue stays `open`.
- **Item 2, the half that was a lie:** all six `fanctl` mutation surfaces
  (`apply`, `off`, `max`, `auto`, `set`, `level`) wrote the EC and recorded
  nothing, so the enforcer undid every one of them within 1.5 s while the
  command reported success. `ctl._record_intent()` now records through
  `intent.commit()` before the hardware write, and a partial mutation bases
  untouched fans on recorded intent rather than a live pwm read (the bus makes a
  stopped fan read 128, which would have commanded the grinding GPU fan back
  on). CHG-014, commit `136397ee`. Note the new failure mode: `--execute` now
  needs write access to the intent file, so an unprivileged caller gets exit 1
  instead of a transient success.
- **Item 4 is done for the installed copy, not the unit.** A gate resolves the
  `ExecStart` from the unit and asserts `/usr/local/lib/fan-control/
  fan_enforcer.py` is byte-identical to the checkout. That catches a stale
  *install*; it does not yet stop the service running a *second implementation*
  instead of the package, which is item 1.
- **A mutation audit of the EC write path** (5 mutations: CPU-off refusal,
  GPU-off compensation, enforcer on-set drop, `cur_state` ordering, `apply_fans`
  order) went red on all 5, so the net under the thermal path is falsifiable. It
  found the one weak spot — `apply_fans` write order had a single test that
  could not distinguish "fan1 last among on-fans" from "index order" — now
  covered by three tests.
- **The live cutover (items 1 and 3) is held**, per the ordering note below.
  Not started, and it should not be, until ISS-010 is settled.

**Potential fix.** Make the enforcer a mode of the package rather than a
standalone script: one `fan_control.enforce` module owning hwmon discovery, the
level/duty write path, and the intent read, imported by both the service and
`fanctl`. Then:

1. ~~Delete the vendored copy; run the service from the checkout~~ — **done in
   the repository** (CHG-016), with one correction: the service runs the
   **installed package**, not the checkout, because the ecryptfs home is
   unreadable at boot and the unit must not depend on it. The live cutover
   waits for a deb install.
2. ~~Have `fanctl`/GUI/TUI mutate **through** that one implementation~~ —
   **done**: `fanctl` goes through `hardware.apply_fans` → `ec.apply_plan`,
   and the slider tray goes through `ec.apply_plan` directly.
3. ~~Delete the duplicated primitives in `hardware.py`, keeping one tested
   implementation of the EC write path~~ — **done**: the primitives and the
   write sequence now live in `fan_control.ec`, and `hardware.py` delegates.
4. ~~Add a gate that asserts the running service's source is the checkout (or
   ships a hash), so "installed but stale" fails CI instead of production~~ —
   **done, strengthened**: `scripts/check_ec_path.py` is a new gate, and
   `scripts/install.sh --health` compares the installed package module with
   the working copy.

**Ordering.** Do not start until ISS-010's posture is settled and the GPU fan is
replaced; the merge touches the thermal safety path, and it should not be done
against a machine whose cooling is degraded. This is a change to a
consequential component, so it wants the staged pipeline (spec, tests first, a
rollback, and a deliberate cutover), not a quick refactor.

> **Note (2026-10-22).** The ordering note above was written when the fold
> was a *risk*: the GPU fan is still the unreplaced one, and the machine's
> cooling was degraded. The fold was done anyway, with the safety property
> strengthened rather than weakened — the single write path is the one that
> refuses to zero the CPU fan, and it is now used by every surface. What
> remains before the live cutover is not a code change but the deb install,
> which restarts the enforcer and so needs the operator's word.

**related:** ISS-010, CHG-006

## ISS-012 — scientific workflow: sensor observability, reproducible thermal experiments, and where modelling actually earns its place

- **status:** `open`
- **severity:** `medium`
- **date:** 2026-09-30
- **tags:** data-collection, observability, experiment-design, modelling, reproducibility

**Intent.** The operator wants this problem set worked as a scientific
programme: online/adaptive model training, sensor data collection,
simulation, experiment design, reproducibility. Recorded here so the intent
survives the session, **together with an honest split of which parts carry
their weight and which do not** — the modelling is valuable for the *thermal*
problem and worthless for the *register* problem, and conflating them is how
this project ends up with a model fit to a broken sensor.

### What is worth building

1. **Observability / data collection (do first — everything else needs it).**
   *(partly done 2026-10-22: the throttle counters are now durable and are
   sampled as deltas — see the progress note below.)*
   A sampler writing one row per tick to a queryable store: EC level
   (`cooling_device{23,24}/cur_state`), `pwm1`/`pwm3`, `fan1_input`/`fan3_input`,
   package + per-core temps, GPU temp/util/power via `nvidia-smi`, disk temp,
   load average, `package_throttle_count`/`core_throttle_count` deltas, guard
   level from `/tmp/thermal_guard_state.json`, and the intent in force. The
   throttle counters already hold **2753 package / 474 core events** with
   timestamps in `/tmp/thermal_guard.log` — a real, if unlabelled, dataset that
   is being overwritten by tmpfs.
2. **Reproducible thermal-response sweep.** A scripted experiment: for each
   level 0/1/2 × a fixed synthetic load, record steady-state temps, settle time,
   and observed RPM, N repetitions with recorded seed and ambient conditions,
   writing a dataset plus a run manifest. This turns "the fan is loud" into
   `level → (temp, settle, rpm, noise)` with error bars — the input for any
   adaptive curve, and the honest replacement for eyeballing `sensors`.
3. **Throttle-onset prediction (genuine ML).** Given the event series, predict
   onset ~30 s ahead from load, temp trajectory and level. The payoff is
   capping *before* the 100 °C hit rather than after; the guard currently
   reacts at 90/95/97/99 °C and the machine has been pinned at 100 °C roughly
   20 times in an hour.
4. **Grind / bearing-health classification (genuine ML, highest value).** A
   failing bearing is real signal. `grind_detect.py` currently degrades to an
   RPM-only score because its mic path returns `rms=0 crest=0` (ISS-006), so
   the first task is fixing audio capture, then classifying bearing health from
   the vibration spectrum rather than a threshold. This is where an online
   classifier genuinely beats a rule, and it is the thing that would tell you
   the fan needs replacing before it fails on a hot day.

### Progress (2026-10-22) — the throttle counters are durable, and sampled as deltas

The one series this machine actually had was the throttle event counter, and
it was being thrown away:

* The counters live in sysfs and reset at boot. Their *history* was written to
  `/tmp/thermal_guard.log`, which is a **tmpfs** on this host, so the series
  died with every reboot — silently, because nothing errored.
* The log lines carried only a time, not a date, so a series spanning
  midnight could not be placed on a timeline.

Both are fixed:

* The guard's event log is now `/var/log/fan-control/thermal-guard.log`,
  outside tmpfs (`FAN_GUARD_LOG_DIR` overrides it; `/tmp` remains the
  fallback for a run that cannot create the directory, and the file it lands
  in says which). Each line is `[YYYY-MM-DDTHH:MM:SS]`.
* The guard records the counters when they move: `THROTTLE pkg=… core=…`.
  The per-core total is new — the package counter answers "was the package
  throttled", the core total answers "how much of the machine was".
* The collector now samples **both** throttle counters and records a
  `*_delta` column for every counter: the raw value says "how many since
  boot", the delta says "how many during this run". A reboot in the middle
  of a run gives a delta of 0, not a negative number, because the events
  before the reboot are already in the earlier row. The collector's schema
  version went to 2; version-1 datasets stay readable.

This is the legitimate half of the guard log. The invalid half — reading a
level→temperature response curve out of it — remains invalid (012a).

### What is not worth building (and why)

- **The shared-register constraint is not learnable.** Verified three ways on
  2026-09-30: one EC register behind two `cooling_device*` views; `pwm3` writes
  move the shared level and therefore both fans; a pwm-only path returns EIO.
  It is a one-bit fact, provable with two `echo`s. A model cannot represent
  "these two bits are the same bit" — it would need unbounded samples to
  converge on what one probe settles, and would happily do the wrong thing on
  unseen input.
- **Do not fit the fan tachometers.** `fan1_input` has reported 7100–7300 rpm
  against a stated `max` of 3900, and `fan3_input` 4800 against a 3500. Those
  sensors are broken; a model trained on them learns confident nonsense, and in
  a cooling system that is the worst possible failure mode. Treat RPM as
  *unreliable* and use EC level + temperature response as ground truth, with
  tachometer readings kept only as a feature to *detect* the broken sensor.
- **A simulation of the EC is low value.** The hardware is one register and two
  fans; the interesting dynamics are thermal, and those are better measured on
  the real machine than approximated. Simulate only if the sweep shows response
  the physical model cannot explain.

### Reproducibility requirements (non-negotiable, per the operator)

- Every experiment writes a manifest: git/fossil commit, machine model, kernel,
  ambient temp, sensor source paths, load generator, seed, and full command
  line. No run without a manifest is a result.
- Fixed synthetic load, not "whatever was running". Load is the dominant
  variable and it is currently uncontrolled — the 100 °C events tonight
  included my own probe loops.
- Raw samples are immutable; derived datasets are regenerated from them, never
  hand-edited.
- Destructive or thermal-stressing runs (level 0, sustained load) are opt-in
  with an explicit ceiling, and abort automatically on a temperature bound
  rather than relying on the operator noticing.

### First step

Item 1 (the collector), because 2–4 are all downstream of it and the throttle
log is currently living in `/tmp` where a reboot erases the only real dataset
on this machine.

### 011a — the enforcer must not override the control surface (operator's words: "a major design flaw")

- **status:** `open` · **severity:** `high` · **date:** 2026-09-30
- **tags:** architecture, authority, control-loop

**The flaw.** `fan_enforcer.py` was given two jobs that look alike and are not:
fighting the EC (legitimate — that is what makes a "hard off" stick), and
overriding the operator's own writes (not legitimate). Because both live in the
same 1.5 s loop with the same authority, the operator cannot win. Observed on
2026-09-30: a manual EC restore to level 2 was reverted to level 0 within 1.5 s
and could only be made to stick by stopping the service outright. The operator
has no way to act on the machine in front of them.

Worse, the loop makes the refusal *invisible*: it looks like success, because
the write is accepted and then silently undone.

**Consequences beyond the machine.** A control loop that cannot be overridden by
the operator is not a control loop, it is a fight it wins by cadence. It makes
`fanctl`/GUI/TUI decorative: they can render a state the hardware will not hold.

**Potential fix.**
1. Separate the two authorities explicitly. The enforcer reconciles the EC to
   *intent*; it must never reconcile intent itself. Intent changes are the
   control surface's job, and they are durable because they go through
   `intent.save()`.
2. Make a same-process override cheap and honest: a control-surface write stamps
   intent with a monotonic generation, and the enforcer treats a newer
   generation as authoritative rather than re-deriving it. No polling fight.
3. Fail loudly, not silently. If the EC disagrees with intent for more than N
   ticks, log the divergence with both values. The silent-revert failure mode is
   the one that cost hours tonight.
4. While ISS-011 is open, at minimum document that `systemctl stop fan-enforcer`
   is the operator's escape hatch, and that the service must not be the only
   way to change cooling.

**Verify.** An integration test: write intent from one process, assert the
enforcer tick does not revert it, and assert a deliberate EC override *is*
corrected. Both directions, so neither authority is silently dropped.

**related:** ISS-010, ISS-011

### 012a — the guard log is a FEEDBACK TRACE, not an experiment: do not use it as level→temp ground truth

- **status:** `open` · **severity:** `high` · **date:** 2026-09-30

**The trap.** `/tmp/thermal_guard.log` looks like a ready-made thermal dataset
and is the obvious thing to reach for. Grouping its 133 observations by the level
recorded on each line gives a beautifully clean table:

| level | n | mean pkg | peak pkg |
|---|---|---|---|
| 0 | 67 | 59.8 °C | 86 °C |
| 1 | 26 | 91.8 °C | 94 °C |
| 2 | 6 | 95.7 °C | 96 °C |
| 3 | 8 | 97.4 °C | 98 °C |
| 4 | 26 | 99.7 °C | 100 °C |

It reads as "faster fans, hotter CPU", which is backwards and wrong.

**Why.** The level on each line is the level the guard *just applied in response
to* the temperature on that line. Level is a function of temperature, not an
independent variable, so the table is reverse causation. The monotonically
rising means are the guard's own thresholds (warn 90 / hot 95 / crit 97 /
emg 99) being written back into the data as if they were measurements. A
correlation computed on it lands outside [-1, 1] (r = -194), which is the tell
that the variables are not independent samples at all.

**Consequence.** Using this as the empirical response curve would teach a model
that raising the fan speed raises CPU temperature — actively dangerous advice
for a cooling system, and it would be learned from 133 rows of the guard doing
its job correctly.

**Fix / correct method.** A response curve needs the fan level set
*independently* of temperature and the load held fixed, which means an
experiment, not a log:

- For each level 0/1/2, write the level, apply a **fixed** synthetic load, and
  record steady-state package temp and settle time via `fan_control.collect`.
- N repetitions per level with a manifest per run; randomise order to avoid
  drift masquerading as a level effect.
- Record ambient and starting temp so runs are comparable or discardable.
- Note the ceiling honestly: level 0 has no steady state under load — it climbs
  until the guard intervenes, which is itself the result.

**Also.** `/tmp/thermal_guard.log` is in tmpfs and is the only real series on
this machine; it must be copied to `data/` before a reboot or it is gone. Its
throttle counters remain the best available ground truth for "this machine was
too hot" — that is a legitimate use, unlike the level→temp inference.

**Progress (2026-10-22).** The durability half is fixed: the guard's event log
now goes to `/var/log/fan-control/thermal-guard.log` (outside tmpfs; override
with `FAN_GUARD_LOG_DIR`, with `/tmp` as the fallback for a run that cannot
create the directory), and each log line carries an **ISO date** as well as a
time — a time without a date cannot be placed on a timeline that crosses
midnight, which is exactly when a long night of throttling ends.

The log also now records the throttle counters themselves
(`THROTTLE pkg=… core=…`) whenever they move, so the series is the legitimate
use rather than the invalid one: the counters are the kernel's own record of
"this machine was throttling", stamped with the time they were observed.

**The invalid use stays invalid.** The level→temp table above is still
reverse causation and must not be used as a response curve. Moving the log
does not change what it is.

**related:** ISS-012, CHG-007

### 012b — first acoustic evidence from the live profile, and one methodological trap already caught

- **status:** `open` · **severity:** `info` · **date:** 2026-09-30

**Profile used for sampling.** CPU fan at level 2 / ~7100-7200 rpm, GPU fan at
the floor / ~700 rpm (intent `pwm1=255, pwm3=0`, `off=false` for both). This is
the differential state — see 012c for the correction on how it is expressed.

**What the collector sees at a constant fan speed.** Two runs,
`data/collect_20260930T081856Z_cpumax_gpufloor.csv` and
`data/collect_20260930T081925Z_crestprobe.csv`:

| t | rms | crest | rpm1 | rpm3 | pkg |
|---|---|---|---|---|---|
| 0 | 0.154 | **12.9** | 7200 | 700 | 74 °C |
| 1 | 0.515 | 1.93 | 7100 | 700 | 59 °C |
| 2–13 | 0.508–0.520 | 1.95–1.97 | 7100–7200 | 700 | 56–69 °C |

So at *constant* RPM the broadband level moves 3.2x and crest factor moves 6x.
Fan speed alone does not explain the acoustics; the content does.

**Two candidate explanations, both still open.**
1. **Transient event.** Crest ≈ 12 vs ≈ 1.95 for every other sample is a
   click/pop signature — an intermittent contact, which is exactly what a
   degrading bearing or a loose harness sounds like. If it recurs
   irregularly, that is the precursor worth chasing.
2. **Capture warm-up — CONFIRMED, transient ruled out.** The dip sat at index 0
   of both runs, which smells like an `arecord` start-up artifact. Decisive
   test: 10 captures taken back-to-back with **no idle gap**, and the high-crest
   sample was *still* at index 0 only (crest 12.6 at i=0; 1.92-2.21 for i=1..9).
   A real mechanical transient would land at random indices under continuous
   sampling. Sample count was separately confirmed equal (32000 bytes each), so
   it is not a truncated buffer. **Conclusion: discard or flag the first sample
   after any capture gap** — it is an instrument artifact, and treating it as a
   precursor would have been a false positive from day one.

**Trap caught, worth keeping in the notes.** `r(pkg, rms) = -0.568` over 14
samples looks like a real thermal/acoustic coupling. Excluding sample 0 — which
is the outlier on *both* axes — gives `r = +0.011`. The entire "effect" was one
point. With n=14 and one systematically-placed outlier (always index 0, always
after a period of no capture) any correlation is an artifact of run structure,
not physics. **Consequence for the study:** the collector should discard or
flag the first sample after a capture gap, and every reported correlation needs
its n and its outlier sensitivity stated. This is the same failure mode as
012a (the guard log) in a different costume: structure mistaken for signal.

**Not yet established.** No grinding label exists for any of these samples — the
fan was quiet throughout. These runs establish the *quiet baseline* and the
capture methodology, nothing about degradation. Positive examples require either
catching a real grind or the simulation path.

### 012c — publish datasets to Drive/Colab for third-party reproduction (operator's intent)

- **status:** `open` · **severity:** `low` · **date:** 2026-09-30
- **tags:** publishing, reproduction, gdrive, colab, third-party

**Intent.** After a multi-day run accumulates a real dataset, publish it so
other people can do the science on it and attempt to reproduce our results.
Operator named Google Drive as the vehicle and has previously used pandas /
scipy / numpy / Jupyter locally, plus Colab TPU for Stable Diffusion 1.4
training. Not yet actioned — recorded so the intent survives the session.

**Decisions deliberately left open** (need operator input, not defaults):
- **Where the dataset lands.** Drive vs a real git host (the mirror from CHG-009)
  vs an object store. Note Drive is *not* a good fit for versioned data: it
  makes "which version was this?" unanswerable, which is exactly the question
  the manifest exists to answer.
- **Privacy tier of what ships.** This is the real question, and it is not
  symmetric. A `light`-tier dataset is temperatures, fan RPM, EC level,
  throttle counters, load and scalar acoustic features — no camera, no audio
  PCM, no identifiers. `full` adds camera-derived covariates, and even with no
  frames retained those are derived from images of a person's space. **Default
  to publishing `light` only.** Publishing `full` is a separate, explicit
  decision, per CONSENT.md §2, and should be re-read before it is made.
- **Whether to publish at all.** A dataset about one machine's failing fan is
  interesting but low-impact; the *methodology* (consent gate, provenance
  manifest, declared splits) is the part worth circulating. Consider publishing
  the tooling and a redacted sample ahead of the raw series.

**What a published dataset must carry** (all already produced, per CHG-008):
`manifest.json` (commit, kernel, machine, tier, consent flags, full source list
with units, absent paths and absent tools), `rows.csv` with the declared header,
and the `CONSENT.md` + `README.md` methodology. A dataset without the manifest
is not analysable — `validate_dataset()` refuses it, and so should any consumer.

**related:** ISS-012, CHG-008, CHG-009
---

## ISS-013 — the enforcer was re-enabled over a deliberate workaround, nothing re-raised it, and the status surface hid both

- **status:** `open` (the reporting half is fixed in CHG-013; the posture half is blocked on the hardware)
- **severity:** `high`
- **date:** 2026-10-01
- **tags:** dell-smm, ec, fan-control, systemd, silent-failure, shared-level

**What.** Three things compounded while the machine sat in a known-bad fan posture.

1. **The workaround was silently undone.** ISS-010's remedy was *enforcer stopped,
   shared EC level driven directly to 1*, and it noted "a fix is needed before the
   next reboot". The journal shows `fan-enforcer` started at 04:08, 04:17 and
   finally 05:11:54 on 2026-09-30 — roughly 90 minutes after the workaround was
   applied — and it has run since. Nothing recorded the reversal, so the ISS-010
   note read as current when it had not been true for a day and a half. The
   posture had silently returned to shared level 2, i.e. the dying GPU fan pinned
   to full speed, which is the worst duty for a failing bearing.

2. **The status surface named a file that was not in force.** `ctl._desired_candidates()`
   was a second copy of the intent candidate list, ordered *legacy-home first*
   while the unit pins `FAN_DESIRED_STATE=/etc/fan-control/desired.json`.
   `fanctl status` therefore reported
   `desired=/home/user/.config/fan_control/desired.json` — a file nothing writes
   any more. It looked like evidence of where intent came from. `intent.py`
   already had the order right, so there were two lists and only one was correct
   (the duplication ISS-011 names). **A third copy was then found in
   `panel_state.py`**, which hardcoded the legacy path for the Cinnamon panel's
   display — so the panel showed intent the enforcer was not holding. All three
   now resolve through `intent`.

3. **An impossible rpm was reported as health.** `fan1_input` reads 7100-7300 rpm
   against a `fan1_max` of 3900; `fan3_input` has been observed above its own
   maximum too. `status` printed those numbers as speeds, and `triage` — the
   emergency-debugging entry point — scored "spinning" from them. A tachometer
   cannot outrun the fan it measures, so a reading above the fan's own maximum is
   evidence that the register pair is untrustworthy, never evidence of health.

Additionally, `resolve_intents()` wrote its degraded-intent warning on *every*
1.5 s pass, roughly 57,600 identical lines a day. The ISS-010 signal was present
the whole time and buried in itself.

**Why the grinding could not be confirmed from sensors.** `fan3_input` is not
trustworthy (above its own maximum at times) and `HARDWARE_NOTES.md` records
that grinding is tach-blind — RPM variance cannot catch it, early detection
needs acoustics, and the acoustic path returns zero features (ISS-006). So the
only valid instrument for this fault is the operator's ears; no amount of sensor
work can close the loop.

**Potential fix.** Reporting half is done (CHG-013). What remains:

1. Decide the posture question the schema cannot answer: `off: true` on one fan
   is not expressible, and the intent has no way to say "quiet". The choices are
   a first-class shared-level field, or refusing single-fan off at apply time —
   the latter breaks the contract `test_safety_accepts_broken_gpu_profile`
   asserts, so it is a product decision, not a mechanical fix.
2. Degrading an unachievable mixed request to level 1 rather than 2 (ISS-010's
   own prescription) trades CPU headroom for GPU-fan quietness. Under the
   concurrent `opencode` load observed this session the package sat 79-83 °C at
   level 1 versus 68-75 °C at level 2, with `thermal-guard` carrying the peaks.
   That trade needs an explicit decision, not a default.
3. Record posture changes somewhere durable, so a workaround cannot be silently
   reversed. Host `ISS-078` is the same defect class — a safety net removed by
   desktop state, silent by design.
4. Replace the GPU fan. No software change fixes a worn sleeve bearing;
   `HARDWARE_NOTES.md` is explicit that a grinding fan contributes no cooling.
   ISS-011 already orders the enforcer merge behind this.

---

## ISS-014 — Thermal tab needs a clearer view of throttling and processor-related controls

- **status:** `open` · **severity:** `medium` · **date:** 2026-11-15
- **tags:** gui, thermal, ux, throttling, cpu

**What.** The Thermal tab/view in the GTK surface does not present thermal
throttling state and processor-related options clearly enough for quick
assessment and control. Operators need a better at-a-glance view of whether the
system is throttling (and why/at what level) alongside the relevant CPU/thermal
controls and status in that tab.

**Potential fix.** Redesign the Thermal tab to surface throttling indicators and
processor-related controls/status more explicitly (e.g. current throttle/guard
level, recent throttle events or cause signals where available, CPU
performance/turbo/power-related controls and their effective state), with clear
labels and grouping so the thermal/throttling posture is readable without
cross-referencing other tabs or raw logs.
