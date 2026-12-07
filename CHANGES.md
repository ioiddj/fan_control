# CHANGES.md — fan_control (project)

**Format version:** `changes/v1`  
**Scope:** `project` only — host changes go to `~/CHANGES.md`.  
**Machine parse:** `node --experimental-strip-types ~/.config/opencode/scripts/md-logs.ts changes` (host tool; project entries are not auto-audited with host).  
**VCS:** Git on `master` — commit after green gates. Fossil (`fan_control.fossil`) is preserved rollback-only; do not commit to it. See CHG-025 for the migration.

| Field | Values |
|-------|--------|
| `id` | `CHG-NNN` stable (project-local numbering) |
| `status` | `applied` \| `pending` \| `reverted` \| `abandoned` |
| `kind` | `config` \| `unit` \| `package` \| `desktop` \| `script` \| `policy` \| `security` \| `network` \| `docs` |
| `how` / `reverse` / `verify` | required when `applied` |
| `side_effects` | required always |

---

## CHG-001 — fossil VCS bootstrap + ignore-glob

- **scope:** `project` · **status:** `applied` · **kind:** `config` · **date:** 2026-09-23
- **subject:** `chore(fan_control): fossil init; ignore venv/build/fanviz/secrets`
- **how:** `fossil init --project-name fan-control fan_control.fossil`; `fossil open --force` (**not** `--empty` — checkout must link the initial check-in); `.fossil-settings/ignore-glob` (+ `.no-warn`); `fossil addremove`; path-limited initial content commit.
- **reverse:** `fossil close` (keep repo); or move/remove `fan_control.fossil` + `.fslckout` (checkout disconnects; files remain on disk).
- **verify:** `fossil status` clean after commit; `fossil extras` empty of venv/build/fanviz; `.venv/bin/pytest tests/` 55 passed; `fanctl triage` exit 0.
- **side_effects:** Admin password printed once at `fossil init` (operator-only; rotate via `fossil user password user` if needed). Sibling `fanviz/` intentionally untracked. Do **not** `fossil open --empty` here (commit fails with trunk-branch error).

---

## CHG-002 — RPM-aware triage + fan-sample + GPU-off hold + tray

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-09-23
- **subject:** `feat(fan_control): RPM-aware triage, fan-sample CSV, GPU-off helpers, tray surface`
- **how:**
  - `fan_control/sample.py` + `scripts/fan-sample`: reusable CSV/JSONL sampler (ts,pkg,rpm,pwm,lvl,load,label).
  - `fan_control/ctl.py` triage: RPM ground-truth for safety/shared_pwm/desired (shared-PWM zero-read is not CPU death); desired-off accepts EC floor ≤1500 rpm.
  - `scripts/fan_enforcer.py`: root-safe user intent path (`FAN_USER_DESIRED` / `/home/user/.config/...`).
  - `scripts/fan-gpu-off` + `fan-gpu-on` (installed `~/.local/bin`): write desired, `enforcer --once`, ensure sole holder; `timeout` on sudo/systemctl.
  - `fan_control/gui/tray.py`: GPU OFF/ON menu; themed icon `indicator-sensors-fan`.
  - Desktop entries: Fan Control, Fan Control Tray, Fan Control Sliders + autostart.
  - Tests: 57 pass (added shared-pwm-zero-rpm case; fixed cpu-zero-mixed).
- **reverse:** remove `fan_control/sample.py`, `scripts/fan-sample`, `scripts/fan-gpu-{off,on}`, desktop/autostart entries; restore prior `ctl.py`/`tray.py`/`enforcer.py`; `systemctl disable --now fan-enforcer.service`.
- **verify:** `.venv/bin/pytest tests/` 57 passed; flake8+mypy on touched files exit 0; shellcheck helpers exit 0; live `fanctl triage` safety/shared/desired/enforcer OK (temp fail only — see A/B); `fan-sample --json` returns rows; tray+slider PIDs alive; A/B CSV `data/exp_20260923_ab.csv`.
- **side_effects:** Tray/slider autostart two processes. `fan-sample` reads sensors (no writes). Triage still fails `temp` when package ≥95°C (real under load ~3.5). Sole holder remains `fan-enforcer.service`. Shared PWM often reads 0 while fans spin — use RPM for health.

---

## CHG-003 — Experiment baselines (GPU-off vs both-max)

- **scope:** `project` · **status:** `applied` · **kind:** `docs` · **date:** 2026-09-23
- **subject:** `data(fan_control): tabular A/B baselines for thermal attribution`
- **how:** `fan-sample --label … --out data/exp_20260923_{gpuoff,ab}.csv --loop 10-15 --interval 1`.
- **reverse:** delete `data/exp_20260923_*.csv`.
- **verify:** CSV headers stable; medians: both_max pkg=99.5 load=3.91; gpu_off pkg=100 load=3.68 → heat tracks load not fan mode.
- **side_effects:** None (read-only sampling). Insight: GPU-off hold is thermally neutral vs both-max at comparable load; package 100°C is workload-driven (opencode load1≈3.2–3.9).

---

## CHG-004 — thermal-guard + grind detect + Cinnamon applet

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-09-23
- **subject:** `feat(fan_control): thermal_guard throttle daemon; grind acoustic+RPM; fan-control@local panel applet`
- **how:**
  - `fan_control/thermal_guard.py`: temp→clock policy (warn/hot/crit/emg; hysteresis exit); intel_pstate max_perf/no_turbo + nvidia-smi clock/power; systemd `thermal-guard.service` (root).
  - `fan_control/grind_detect.py`: RPM variance + acoustic features (crest, 1–2k/2–4k bands, flatness); `grind-sample` CLI; `refine()` F1 threshold sweep; optional fan-floor offset on grind.
  - `scripts/thermal-guard`, `scripts/grind-sample` (readlink -f PYTHONPATH); PATH symlinks.
  - Cinnamon applet `assets/cinnamon/fan-control@local` installed + `enabled-applets`; tray icon `set_icon_name("fan-control")` + hicolor SVG (XApp has no set_icon).
- **reverse:** `systemctl disable --now thermal-guard.service`; remove `/etc/systemd/system/thermal-guard.service`; remove applet from `enabled-applets` and `~/.local/share/cinnamon/applets/fan-control@local`; restore `tray.py` icon name; `thermal-guard --restore`.
- **verify:** pytest **65 passed**; flake8/mypy/shellcheck 0; `thermal-guard` active and applied (observed level 4→1, max_perf 25→85, pkg 100→90°C); `grind-sample --once` JSON with rpm3=600; enforcer still active; applet files + enabled-applets entry present; tray process may need panel-side visibility check (ISS-004).
- **side_effects:** CPU/GPU clocks capped when hot (performance drop intentional). Root service writes intel_pstate + nvidia-smi. Mic capture via arecord (user). Package can still hit 97–100 under multi-agent load before throttle catches up (2s interval).

---

## CHG-005 — Panel surface: template/units, health meters, GPU switch, elevation

- **scope:** `project` · **status:** `applied` · **kind:** `desktop` · **date:** 2026-09-23
- **subject:** `feat(fan_control): applet label template + °C/°F, health/meter popover, GPU switch, thermal-guard-once`
- **how:**
  - Spec pipeline G1–G5 in `docs/spec/{requirements,research,tech-spec,review}.md` (DECISION: build).
  - `fan_control/label_format.py`: SSOT for units, whitelist `{token}` templates, trend deadband, R/Y/G health, speed-meter segments.
  - `fan_control/panel_state.py`: merges thermal-guard JSON + hwmon RPM + `desired.json` → `PanelState` with pre-rendered `label`; ring-buffer trend history `/tmp/fan_control_trend.json`; CLI `--template/--unit/--json`.
  - `scripts/thermal-guard-once`: fixed-argv `sudo -n` elevation (no pkexec password).
  - Applet `assets/cinnamon/fan-control@local/applet.js`: XletSettings binds, Configure schema (`settings-schema.json`: unit/template/icon/CLI/GUI/grind/refresh), popover health+guard+clock+trend rows, inline 5-segment meters, `PopupSwitchMenuItem` GPU fan, menu uses `thermal-guard-once`.
  - Installed copy under `~/.local/share/cinnamon/applets/fan-control@local/`.
- **reverse:** delete new modules/schema/helper/tests/spec docs; restore prior `applet.js`; remove installed `settings-schema.json` + applet UUID from `enabled-applets`.
- **verify:** `.venv/bin/pytest tests/` **77 passed**; flake8+mypy on new modules 0; `shellcheck -x scripts/thermal-guard-once` 0; live `python3 -m fan_control.panel_state --json` returns label/health/trend/fans; `scripts/thermal-guard-once` exit 0 **without password prompt** (`apply_ok` true, level applied); applet still in `gsettings enabled-applets`.
- **side_effects:** Applet spawns collector every `refresh_secs` (default 3s, read-only sensors). Thermal-guard-once can change clock caps for one evaluation (same as service). Configure dialog available after Cinnamon reloads applet JS (panel restart may be required — ISS-007). GPU switch writes desired.json via existing helpers. Full icon-theme browser deferred (OOS).

## CHG-006 — shared EC cooling level: "CPU on + GPU off" was turning the CPU fan off

- **scope:** `project`
- **status:** `applied`
- **date:** 2026-09-30
- **kind:** `script`
- **Subject:** fix(enforcer) — treat the dell_smm cooling level as one shared register
- **how:** `resolve_intents()` added to `scripts/fan_enforcer.py`; it decides
  before any write whether a mixed on+off intent is achievable. It is not — the
  m15 R2 exposes one cooling register through two per-fan `cooling_device*`
  views. A mixed request now drops the "off" want, keeps every fan that asked
  for duty (seeding fan1 if absent) and logs the refusal each loop. The level is
  written once per pass instead of per fan, so no later off-fan write can
  clobber an on-fan. Explicit all-off is unchanged.
- **reverse:** `fossil revert 7fefdd5d` then
  `sudo install -m 0755 scripts/fan_enforcer.py /usr/local/lib/fan-control/` and
  `sudo systemctl restart fan-enforcer`. Previous live copy is also saved as
  `/usr/local/lib/fan-control/fan_enforcer.py.bak-<HHMMSS>`.
- **verify:** `fanctl status` shows the EC level; or read
  `/sys/class/thermal/cooling_device23/cur_state`. Write the old-fatal intent
  (`1` pwm 255 + `3` off) and confirm fan1 stays at level 2 with
  `shared EC cooling level cannot hold [3] off` in
  `journalctl -u fan-enforcer`.
- **side_effects:** the "Broken GPU Fan" profile can no longer hold the GPU fan
  off on this hardware — it degrades to the shared level with both fans
  running, and says so. Standing posture is level 1 (both pwm 128): CPU fan
  ~4100 rpm, GPU ~2900 rpm, package 55-59 °C idle. The GPU fan is never truly
  silent now, which is the cost of the CPU fan staying alive.
- **related:** ISS-010

## CHG-007 — sensor collector for the grind/thermal study (read-only, manifest-backed)

- **scope:** `project`
- **status:** `applied`
- **date:** 2026-09-30
- **kind:** `script`
- **Subject:** feat(collect) — one row per tick: EC level, pwm, both fans, temps, throttle delta, guard level, acoustics
- **how:** `fan_control/collect.py`. Extends the existing `data/exp_*.csv` schema
  (so older runs stay comparable) with `audio_ok`, `rms`, `crest`, band powers,
  `spec_flat`, `rpm3_implausible`, `lvl_shared`, `gpu_util_pct`, `gpu_power_w`,
  `guard_level`, `throttle_pkg_delta`, `note`. Every run writes a manifest
  beside its CSV: fossil trunk, kernel, machine, ambient, and the schema.
  Read-only by construction — it samples and writes files, never hwmon, the EC
  level, or the intent store, so it is safe beside the live enforcer/guard.
  Two correctness traps it encodes, both found the hard way tonight:
  EC level `0` is a real and critical reading (an `or ""` idiom erased it, now
  a pinned test), and tachometer values above a fan's own declared max are a
  known sensor fault, flagged per-row rather than laundered as data.
- **reverse:** delete `fan_control/collect.py` and `tests/test_collect.py`;
  nothing else depends on them. Collected CSVs are append-only artifacts.
- **verify:** `.venv/bin/python -m fan_control.collect --label baseline --count 5`
  then read the CSV. `tests/test_collect.py` (10 tests) covers the schema
  extension, the zero-level trap, implausible-RPM flagging, missing hwmon,
  manifest contents, and real throttle deltas. Fault injection (reinstating the
  `or ""` coercion) turns `test_zero_level_is_recorded_not_blanked` red;
  restoring returns it green. `./scripts/check.sh` all 6 gates pass (194 tests).
- **side_effects:** none on the machine — read-only. Captures 0.5 s of audio per
  tick, so keep `--interval` above a couple of seconds to avoid feeding back
  into the noise being measured.
- **related:** ISS-012

## CHG-008 — data_collect: tiered, consent-gated, provenance-carrying collection

- **scope:** `project`
- **status:** `applied`
- **date:** 2026-09-30
- **kind:** `script`
- **Subject:** feat(data_collect) — clonable collection method + Mint applet + declared methodology
- **how:** `data_collect/` (consent.py, sources.py, readers.py, runner.py,
  CONSENT.md, README.md, Cinnamon applet under `assets/cinnamon/`).
  - **Consent enforced in code.** Collection needs `--tier`, `--i-have-permission`
    AND `DATA_COLLECT_CONSENT=1`; tier `full` additionally needs `--camera-ok`,
    which no env var can supply. Refusal prints exactly what the tier would
    collect, so the refusal is informative. No `--yes`/`--force` exists.
  - **Tiers** light/medium/full, cumulative, from a closed registry — a source
    that is not declared cannot run. Each source declares kind, unit, tier and
    sample rate in code, and that single declaration produces the CSV header,
    the manifest and the docs, so they cannot drift.
  - **Provenance is mandatory.** Every run writes `manifest.json` (commit,
    kernel, machine, tier, consent, source list with units, absent paths) before
    the first row. `validate_dataset()` refuses a dataset without one, or with a
    header that disagrees with the manifest.
  - **Row semantics enforced**: absent is empty, never zero; hwmon millidegrees
    are converted to degC; the faulty fan tachometers are flagged `rpm_fault=1`
    rather than cleaned; the shared EC level is declared, not hidden.
  - **Acoustic features delegate to the validated implementation** in
    `grind_detect` after a divergent reimplementation disagreed by 4 orders of
    magnitude in RMS (double Goertzel normalisation). PCM is never written.
  - **Mint applet** shows collection state, tier, source count and cadence. Its
    hazard-stripe animation period is the real sample interval from
    `status.json`, so the pulse is the sampling rate rather than a taste value;
    glyph shape encodes data category; banner text is customisable. It reads
    `status.json` only, never `rows.csv`.
  - **Methodology declared in README before results**: split by `run_id` and
    forward-in-time (never random rows — adjacent ticks are autocorrelated),
    drop the first sample after a capture gap (the `arecord` warm-up artifact,
    ISS-012b), drop rows with `audio_ok=0`, keep `rpm_fault` rows but exclude
    them from speed-derived features, do not impute by default.
- **reverse:** `rm -rf data_collect/ tests/test_data_collect.py`; nothing else
  imports it. Consent gate and applet are additive and touch no cooling state.
- **verify:** `.venv/bin/python -m pytest tests/test_data_collect.py` (23 tests:
  every consent refusal path, including that no env var unlocks the camera;
  absent-is-not-zero; millidegree conversion; declared units; glyph/category per
  source; dataset gate for missing manifest, header mismatch and unknown schema
  version). `./scripts/check.sh` all 6 gates green (217 tests). End-to-end run
  produces rows + manifest and `validate_dataset()` accepts it.
- **side_effects:** none on the machine — read-only, no sockets, no
  acknowledgement frames. Tier `full` activates `/dev/video0`; that is the one
  capability that touches hardware beyond reading, and it is separately gated.
  `nvidia-smi` and `arecord` are spawned per tick (fixed argv, no shell).
- **related:** ISS-012, ISS-012b

## CHG-009 — git mirror: fossil stays ours, git is offered to everyone else

- **scope:** `project`
- **status:** `applied`
- **date:** 2026-09-30
- **kind:** `script`
- **Subject:** feat(scripts) — `git-mirror.sh` exports the fossil history to a clonable git repo
- **how:** `scripts/git-mirror.sh` runs `fossil git export <MIRROR>`, populates a
  worktree, and reports the commit count. The mirror is written **outside** the
  fossil checkout by construction: the script refuses a path inside the repo and
  explains why. README now leads with `git clone` and documents the mirror as
  the bridge for people who have never heard of fossil.
- **Why outside:** a `.git` beside `.fslckout` is a dual-VCS tree. History then
  splits silently between the two depending on which tool ran last — the exact
  failure `vcs doctor` flags as `dual-vcs`.
- **reverse:** `rm -rf <mirror>`; nothing in the working tree depends on it. The
  script is additive.
- **verify:** `tests/test_git_mirror.py` (5 tests): refuses an inside-the-repo
  mirror, exports full history, commit count matches fossil exactly, and a
  git-only user can `git clone` the result and find the collector plus
  `CONSENT.md`. Fault injection (removing the dual-VCS guard) turns the refusal
  test red; restoring returns it green. `./scripts/check.sh` all 6 gates green
  (229 tests).
- **side_effects:** none on the working tree. The mirror directory is a separate
  artifact; pushing it anywhere is opt-in via `--publish`/`PUBLISH_URL` and is
  never automatic.
- **related:** ISS-011

## CHG-010 — analysis stack: importable library + executed notebook, two bugs the run exposed

- **scope:** `project`
- **status:** `applied`
- **date:** 2026-09-30
- **kind:** `script`
- **Subject:** feat(analysis) — `fanlab.py` + `fan_study.ipynb` in a separate `.venv-sci`
- **how:** `analysis/fanlab.py` holds the logic (provenance-gated loading,
  capture-artifact removal, sensor-trust mask, speed normalisation,
  bearing-defect frequencies, peak-ratio features, Spearman drift test, robust
  outlier fraction) so it is testable; `analysis/fan_study.ipynb` walks through
  it. The notebook **executes in `check.sh`**, because a notebook that has never
  run is not a result.
  - **The venv is separate and `numpy<2` is mandatory**: system scipy 1.11.4 is
    compiled against numpy 1.x and cannot import against the installed numpy
    2.5.3. So analysis tests run in `.venv-sci` and are `--ignore`d by the main
    suite, rather than silently skipped or run on a broken interpreter.
- **reverse:** `rm -rf analysis/ tests/test_fanlab.py .venv-sci`; the main suite
  no longer references them. `scripts/run_notebook.py` is additive.
- **verify:** 20 analysis tests plus a notebook-execution gate. Fault injection
  on `outlier_fraction` turns the test red; restoring returns it green.
  `./scripts/check.sh` 8 gates green (205 headless + 19 GUI + 20 analysis).
- **side_effects:** none on the machine — analysis is read-only over collected
  data. The notebook rewrites its own outputs when the gate runs it, so the
  committed notebook always reflects a real execution.
- **Bugs the notebook run exposed (both would have been false claims):**
  1. A band-**energy** fraction does not localise a bearing tone. The notebook
     claimed it "localises a known injected fault"; execution showed the
     injected band at 0.141 vs an empty band at 0.263. Replaced with a
     peak-to-median ratio (~34x separation) and narrowed the band from 40% to 5%
     so BPFO and BPFI stop overlapping.
  2. `outlier_fraction` used MAD, which collapses to 0 when >50% of samples are
     identical — the normal case for a steady digital sensor — so its early
     return hid the very transient it exists to catch. Now falls back to IQR,
     then to "differs from median".
- **Honest limitation recorded:** `rpm1` reads 7100 against a declared 3900 max
  on every row of this dataset, so the sensor-trust mask yields 0 usable rows
  and speed normalisation cannot run here. The notebook reports that rather than
  implying the step was demonstrated. No grind labels exist yet; the dataset is
  a quiet baseline and the notebook claims only methodology.
- **related:** ISS-012, ISS-012b

## CHG-011 — supervised long-run collection: posture in the manifest, SIGTERM-safe

- **scope:** `project`
- **status:** `applied`
- **date:** 2026-09-30
- **kind:** `script`
- **Subject:** feat(collect-long) — start/stop/status for multi-day runs, with fan-control posture recorded
- **how:** `scripts/collect-long.sh` (start|stop|status) wrapping the collector.
  Three things a bare `--duration` did not do:
  - **Preflight refusal is fatal.** Proves the consent gate refuses *before*
    starting a long run; if the gate stops refusing, the run does not proceed.
  - **SIGTERM is handled in the runner.** Python does not convert SIGTERM to
    `KeyboardInterrupt`, so the old `finally` never ran and a supervised stop
    left `status.json` claiming `active=true` — a phantom COLLECTING banner in
    the panel applet until the next run. Verified: status now ends
    `active=false, message='complete: N ticks'`.
  - **Fan-control posture is part of the condition and is recorded.**
    `manifest.json` gains `fan_control_posture` (enforcer/guard state, EC level,
    held intent). The enforcer writes the EC every 1.5 s, which is both the
    fan's operating point and potentially audible in the acoustic channel, so a
    dataset that omits it cannot be interpreted later.
- **Design decision worth flagging:** the enforcer is **left running by
  default**. It was briefly the opposite, and that was wrong: the CPU fan on
  this machine has hit 100 °C repeatedly, so disabling its cooling for a
  cleaner acoustic channel is a bad trade over a long unattended run. Stopping
  it is now opt-in (`--stop-fan-control`) and documented as a short-supervised-
  run-only choice.
- **reverse:** `scripts/collect-long.sh stop`; delete the script. The runner
  changes are additive (a signal handler and one manifest field).
- **verify:** shellcheck + `bash -n` clean. Exercised start → status → stop on
  this host: collects at the requested cadence, records posture
  (`enforcer=active guard=active ec_level=2`), and finalises status on stop.
  Refuses to start without `DATA_COLLECT_CONSENT=1`. `./scripts/check.sh` 8
  gates green.
- **side_effects:** none beyond the collection itself. Data volume ~3 MB/day.
  Leaves cooling exactly as found; restores the enforcer if it stopped it.
- **related:** ISS-012

## CHG-012 — long-run supervision moves to Python (python-first), bash script removed

- **scope:** `project`
- **status:** `applied`
- **date:** 2026-09-30
- **kind:** `script`
- **Subject:** refactor(data_collect) — `long_run.py` replaces `scripts/collect-long.sh`
- **how:** Rewrote the 172-line shell supervisor as
  `data_collect/long_run.py` and deleted `scripts/collect-long.sh`. Same
  behaviour — consent required, preflight refusal is fatal, fan-control
  posture explicit, SIGTERM reaches the collector so `status.json` finalises
  — with `argparse` (self-documenting `--help`), a frozen `Options` record,
  and a supervisor that restores the fan-control posture in a `finally`.
- **Why:** the operator's rule is python-first, and the netwatch AGENTS.md
  already states it ("Prefer Python modules over new bash business logic").
  The shell version had produced two real bugs in one afternoon: it invoked
  the runner by file path (fails on relative imports) and its argument
  handling produced a misleading error. Neither was obvious at the call
  site. Shell string assembly is where those failures live.
- **reverse:** restore `scripts/collect-long.sh` from
  `f9aad9028e43bc622b9584933abbfaa685c8dbab4a635fe5fc8457484d6b4216` and
  delete `data_collect/long_run.py` + `tests/test_long_run.py`. Nothing else
  imports either.
- **verify:** 16 tests in `tests/test_long_run.py` — argument parsing, the
  consent refusals, preflight-aborts-on-broken-gate, the enforcer-runs-by-
  default invariant, posture restoration, and stale/corrupt pidfile handling.
  Two fault injections turn tests red: ignoring `--stop-fan-control` (unsafe
  default) and removing posture restoration. `./scripts/check.sh` 8 gates
  green.
- **side_effects:** none on the machine. `start` now runs in the foreground
  and supervises, so Ctrl-C stops it and always restores the posture; use `&`
  or a unit to background it. The README shows the new invocation.
- **related:** ISS-012
---

## CHG-013 — status stops naming a file that is not in force and stops reporting an impossible rpm as health

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-10-01
- **subject:** `fix(fan_control): report the in-force intent path, flag implausible rpm, stop the 1.5s warning flood`
- **how:**
  - `hardware.FanState` gains `rpm_max` (read from `fanN_max` in `discover()`) and
    an `rpm_implausible` property: true when `rpm > rpm_max`, with `rpm_max == 0`
    meaning "not reported" and `rpm == 0` being a real reading, so absence never
    trips the flag.
  - `ctl._desired_candidates()` delegates to `intent.candidates()` instead of
    keeping a second, inversely-ordered copy. `status` therefore names
    `/etc/fan-control/desired.json`, the file the unit pins. A **third** copy in
    `panel_state.py`, which hardcoded the legacy path for the Cinnamon panel's
    display, is replaced by `panel_state.desired_path()`.
  - `cmd_status` carries `rpm_max` / `rpm_implausible` per fan plus a top-level
    `rpm_unreliable`, prints `IMPLAUSIBLE` in place of a bare number, and emits an
    explicit warning pointing at `cooling_device cur_state` as the trustworthy
    signal. The duplicated `payload` assignment in `cmd_status` is gone.
  - `fan_enforcer.resolve_intents()` routes its degraded-intent warning through
    `_warn_once()`, keyed by condition signature: stated on change, re-stated at
    most every `WARNING_REPEAT_SECONDS` (900), and forgotten when it clears so a
    recurrence is not suppressed forever.
  - `tests/test_install_contract.py` gains a gate asserting the installed
    `/usr/local` enforcer is byte-identical to the checkout, resolving the path
    from the unit's `ExecStart` rather than hardcoding it. This is ISS-011 item 4.
- **reverse:**
  `fossil revert` this check-in, then
  `sudo ./scripts/install.sh` to redeploy the previous enforcer, and
  `sudo systemctl restart fan-enforcer.service`. This check-in does not touch the
  intent file; the live posture change made in the same session is recorded in the
  **host** log as `~/CHANGES.md` **CHG-152**, which carries its own revert steps.
- **verify:**
  - `./scripts/check.sh` → **all gates passed (8 checked), exit 0** — 235 headless +
    19 GUI + 20 analysis + notebook + flake8 + 39-module import check + mypy +
    shellcheck.
  - New: `tests/test_status_honesty.py` (15 tests) and 3 rate-limit tests in
    `tests/test_shared_level.py`. Both were red before implementation — verified
    via `pytest` (`10 failed, 1 passed`) and via the editor's type checker, which
    rejected `rpm_max` / `rpm_implausible` as unknown attributes.
  - The install-contract gate earned its place immediately: it failed on first run
    against the pre-reinstall tree, then passed after `install.sh`.
  - **Mutation checks** (a gate that cannot fail is not a gate). Reintroducing the
    inverted candidate list in `ctl` → 3 named failures. Pointing
    `panel_state.collect_panel_state` back at the legacy home file → 1 named
    failure. `WARNING_REPEAT_SECONDS = 0` → 2 named failures. Dropping
    `rpm_implausible` → 4 named failures.
  - Two earlier drafts of the panel check were unfalsifiable and were replaced:
    one asserted `desired_path()` in isolation (the call-site mutation stayed
    green), the other asserted a derived value and stayed green because the
    mutation read the *real* `~/.config` file, whose contents happened to agree
    with the fixture. The shipped test spies on `_read_json` and asserts which
    path is consulted, which is hermetic.
  - Runtime, measured this session: `fanctl status` prints
    `fan1 4300 rpm IMPLAUSIBLE (rpm_max=3900)` plus the warning, and
    `desired=/etc/fan-control/desired.json`.
  - Runtime, journal: after restart the new enforcer PID emitted the degraded-intent
    warning **once** and stayed silent for 1m33s; the previous PID emitted ~39/min.
- **side_effects:** `status` now shows `IMPLAUSIBLE` where it previously showed a
  confident number, which may look like a regression to anyone reading only the
  RPM column — it is the correction. Any script parsing `fanctl status --json`
  should read the new `rpm_unreliable` flag rather than inferring health from
  `rpm`. `_desired_candidates()` order changed, so anything that depended on the
  legacy copy winning now reads the SSOT.
- **related:** ISS-013, ISS-010, ISS-011

## CHG-014 — a fanctl write the enforcer will not undo (ISS-011 item 2)

- **scope:** `project` · **status:** `applied` · **kind:** `package` · **date:** 2026-10-01
- **subject:** `fix(fan_control): every fanctl mutation records intent before it touches the EC`
- **how:**
  - All six `fanctl` mutation surfaces (`apply`, `off`, `max`, `auto`, `set`,
    `level`) wrote sysfs and recorded nothing, while `fan-enforcer.service`
    re-applied the recorded intent every 1.5 s. Every one of them reported
    success and the machine was back to the previous posture before the next
    shell prompt — including `max all`, which `HARDWARE_NOTES.md` documents as
    emergency cooling. Measured this session:
    `apply --profile "Broken GPU Fan" --execute` → `applied: fan1 pwm=0
    rpm=4500` exit 0; 1.5 s later `status` → `fan1 pwm=128` (the recorded
    intent, not the profile).
  - `ctl._record_intent()` records via `intent.commit()` **before** the hardware
    write. If the record fails the EC is not touched and the command does not
    claim it was (`EX_RUNTIME`). The recorded map is the *compensated* one, so
    what is persisted is what the enforcer will hold.
  - `_recorded_base()` replaces the live-pwm base in `_cmd_lowlevel`. The pwm
    register is shared, so fan3 reads 128 on the bus while recorded off;
    persisting a live read would have commanded the grinding GPU fan back on
    for a fan the command never touched.
  - Three tests close a coverage gap a mutation audit found in the *existing*
    net: `hardware.apply_fans` write order had one test and could not tell
    "fan1 last among on-fans" from "index order" (with fans 1 and 3 both
    readings agree). Added fan1-last, all-on-precede-all-off, and the CPU-off
    coercion backstop at the hardware layer.
- **verify:**
  - `./scripts/check.sh` → **all 8 gates passed, exit 0** (249 headless + 19 GUI
    + 20 analysis + notebook + flake8 + 39 imports + mypy + shellcheck).
  - **Mutation checks**, each turning the suite red with a named failure:
    `_recorded_base` falls back to live pwm → 1; `apply` records intent after the
    hw write → 1; dry-run also records intent → 1; low-level path drops the
    intent record → 3; drop the "fan1 last" ordering key → 1 (with the *old*
    order test still green, which is why the new ones were needed); zero
    off-fans before on-fans → 2; drop the CPU-off coercion backstop → 1.
  - A separate audit ran 5 further mutations over the EC write path (CPU-off
    refusal, GPU-off compensation, enforcer on-set drop, `cur_state` ordering,
    `apply_fans` order): all 5 red.
  - Runtime, real module against a real file, no mocks: record writes the
    enforcer's format; `{1:100,3:0}` records as `1=255`; CPU-off still refused;
    a dry-run creates no intent file.
- **reverse:** `fossil revert 136397ee` (or `fossil update` to the parent).
  Reverting restores the old behaviour, in which a fanctl mutation is reverted
  by the enforcer within 1.5 s. No host state changed by this commit.
- **side_effects:** `fanctl apply --execute` now **requires write access to the
  intent file** (root on this host, `/etc/fan-control/desired.json`). A caller
  with hardware write access but not intent write access now gets exit 1
  instead of a transient success — intended, but it is a new failure mode for
  any script that ran `fanctl … --execute` unprivileged. Payloads gain
  `intent_path`; dry-run is unchanged and still writes nothing. The low-level
  commands now base untouched fans on recorded intent, so a fan with no recorded
  intent still falls back to its live pwm.
- **related:** ISS-011, ISS-010, ISS-013

---

## CHG-015 — monorepo: four member projects under packages/

- **scope:** `project` · **status:** `applied` · **kind:** `package` · **date:** 2026-10-21
- **subject:** `refactor(fan_control): consolidate the fan projects into a uv workspace monorepo`
- **how:**
  - The repository root became a **uv workspace root** (`[tool.uv.workspace]
    members = ["packages/*"]`) with no distribution of its own, and one
    `uv.lock` covering all four members. Four member projects now live under
    `packages/`:
    | Member | Distribution | Import | Was |
    |---|---|---|---|
    | `packages/fan-control` | `fan-control` | `fan_control` | repo root |
    | `packages/fanviz` | `fanviz` | `fanviz` | excluded sibling, git-only |
    | `packages/fanlab` | `fanlab` | `fanlab` | `analysis/fanlab.py` |
    | `packages/data-collect` | `fan-control-data-collect` | `data_collect` | repo root |
  - Each member carries its own `pyproject.toml`, its own tests
    (`packages/<member>/tests/`) and its own assets. The import names are
    unchanged (`fan_control`, `fanviz`, `data_collect`), so the live entry
    points, the systemd unit and the deb keep working.
  - `fanviz` is now a **tracked workspace member** rather than an excluded
    sibling: removed `fanviz/*` from `.fossil-settings/ignore-glob`.
  - The duplicated fan-visualisation widget was collapsed. `fan_control/gui/
    fan_viz.py` (249 lines) was a near-copy of `fanviz/fan_widget.py` behind
    an `ImportError` fallback; the fallback is gone, `fan-control` depends on
    `fanviz`, and `fan_control/gui/fan_viz.py` is deleted. The dashboard now
    renders `fanviz.fan_widget.FanWidget` — verified by importing the module
    and asserting `FanViz.__module__ == "fanviz.fan_widget"`.
  - `fanviz` no longer depends back on `fan_control`: `fanviz/fan_card.py`
    imported `fan_control.gui.require_gtk`, which would have made a
    standalone component library uninstallable on its own. It now uses
    `fanviz/gtk.py`, a small local loader.
  - The **two venvs stay split**, because the split is measured rather than
    stylistic: the GUI stack needs apt PyGObject (`--system-site-packages`)
    and the study stack needs `numpy<2`, which the system scipy 1.11.4
    (numpy-1.x-compiled) cannot coexist with. The workspace declares the
    members and pins the versions; the environments that run them stay
    separate.
  - `scripts/check.sh` now runs each member's suite in the venv that can run
    it, and lints the whole workspace. `fanviz` was previously **excluded
    from flake8** (`--extend-exclude=...,fanviz`), which hid ~86 findings of
    pre-existing lint debt; all of it is fixed and the exclusion is gone.
  - The version is now read from the package manifest in one place. It was
    duplicated in `__init__.py` (`0.1.0`) and `ctl.py` (`0.2.0`) and had
    drifted; both read `importlib.metadata` now.
  - Added `scripts/build-deb.sh`: the deb ships the repository tree and
    installs from it, so the layout is part of the package contract, and there
    was no script in the repo to build it. It installs the three runtime
    members together, because `fan-control` depends on `fanviz` and neither is
    published to PyPI.
- **reverse:** `fossil revert <this commit>` restores the previous layout.
  The installed system is unaffected until the deb is reinstalled: the live
  enforcer runs from `/usr/local/lib/fan-control/fan_enforcer.py` and the
  installed tray runs from `/opt/fan-control`, neither of which this change
  touches.
- **verify:**
  - `./scripts/check.sh` → **all 8 gates passed, exit 0** — 276 headless + 19
    GUI + 20 analysis + notebook executes + flake8 + 59 module imports +
    mypy + shellcheck. Nothing skipped: `.venv-sci` was built for the science
    stack and `TOOLS_VENV` points at the venv carrying flake8 and mypy.
  - Packaging: `scripts/build-deb.sh` produces a deb; extracted and installed
    into a fresh venv, `fan-ctl --version` → `fanctl 0.1.0`, and `fan_control`,
    `fanviz` and `data_collect` all import from the installed environment.
  - The wheel contains 40 `fan_control` modules and `ui/styles.tcss`, and
    declares `Requires-Dist: fanviz` rather than vendoring it.
- **side_effects:**
  - **The live install is not updated by this change.** The running enforcer
    and the installed tray keep using `/usr/local/lib` and `/opt/fan-control`
    respectively; the layout change lands on the next deb install. Reinstalling
    it is a separate, deliberate step.
  - The import root for the app moved from the repository root to
    `packages/fan-control`. Anything that ran `python -m fan_control.*` with
    `PYTHONPATH=$REPO` must use `packages/fan-control` instead; the in-repo
    wrappers (`scripts/fanctl`, `scripts/grind-sample`, `scripts/fan-sample`,
    `scripts/thermal-guard*`) were updated, and `scripts/install.sh` now
    writes the new path into the autostart entry.
  - `fan_control.gui.fan_viz` no longer exists. It was importable from the
    installed package before; anything importing it directly must use
    `fanviz.fan_widget.FanWidget` instead.
  - `pip install .` at the repository root no longer installs anything: the
    root is a virtual workspace. Install a member by path
    (`pip install packages/fan-control`) or use `uv sync`.
  - The `.venv`/`.venv-gui` console scripts had shebangs pointing at the
    previous checkout path (`/home/user/fan_control`) and did not run. They
    were repaired in place, and the editable installs were re-pointed at the
    new member directories.
- **related:** ISS-011, ISS-015

## CHG-016 — one EC write path: the daemon is a package module

- **scope:** `project` · **status:** `applied` · **kind:** `package` · **date:** 2026-10-22
- **subject:** `refactor(fan_control): fold the daemon into the package; one writer of the shared cooling register`
- **how:**
  - New `packages/fan-control/fan_control/ec.py` owns the shared EC cooling
    register: the sysfs primitives, the shared-level planner (`plan`) and the
    write sequence (`apply_plan`). The rule it encodes: **a level write of 0
    is never allowed while any fan wants duty**, because the register is
    shared and the CPU fan dies with it.
  - New `packages/fan-control/fan_control/enforce.py` is the daemon: hwmon
    discovery, intent reading through `fan_control.intent` (the single
    precedence, so the legacy `~/.config` copy cannot win again), the
    planner, and the 1.5 s loop.
  - `fan_control.hardware.apply_fans` now delegates to `ec.apply_plan`. It
    used to have its own copy, and **its copy was the one that stopped the
    CPU fan**: it wrote the off-fan's `cur_state=0` after the on-fan's duty,
    so `fanctl apply --profile "Broken GPU Fan"` zeroed the CPU fan on the
    shared register until the daemon's next tick. The daemon refused exactly
    that, and each copy was tested against itself.
  - `packages/fan-control/fan_control/gui/slider_tray.py` no longer writes
    `cur_state` itself; dragging the GPU slider to 0 used to write level 0
    and stop the CPU fan. It now goes through the planner, which drops the
    request the register cannot express and says so.
  - `scripts/fan_daemon.py` and `scripts/fan_adaptive.py` route their level
    write through `fan_control.ec` instead of their own copies.
  - `scripts/fan_enforcer.py` is now a shim that delegates and holds no
    logic. `scripts/fan-enforcer.service` runs
    `/opt/fan-control/.venv/bin/python -m fan_control.enforce` — outside the
    encrypted home, as the boot-time constraint requires.
  - `scripts/install.sh` **removes** the vendored copy at
    `/usr/local/lib/fan-control/fan_enforcer.py` rather than refreshing it,
    and the health check now compares the *installed package module* with the
    working copy.
  - New gate `scripts/check_ec_path.py`, wired into `scripts/check.sh`:
    exactly one module may write the register, the shim must hold no logic,
    and the unit must run the package module and pin `FAN_DESIRED_STATE`. It
    parses the AST, so a `cur_state` mention in a docstring is not a write
    while a path bound to a name and written later is.
- **verify:**
  - `./scripts/check.sh` → **9 gates passed**, nothing skipped (was 8): the
    new EC-write-path gate is included.
  - The new gate was shown able to fail: a second writer injected into
    `slider_tray.py` (both the direct-path and the bound-name form) turned
    it red, naming the file; reverting turned it green.
  - `packages/fan-control/tests/test_ec.py` — 19 tests, including one that
    asserts the control surface and the daemon produce **the same write
    sequence** for the same intent. They did not before.
  - Two existing tests in `test_profiles.py` asserted the old behaviour
    ("off-fan written last", "level 0 for the off fan") and were rewritten
    against the corrected invariant, with the supersession recorded in the
    docstrings.
- **reverse:** revert this commit; restore the vendored script in
  `install.sh`, the old unit `ExecStart`, and `hardware.apply_fans`' own
  body. The **live** system is untouched by this change: the deb install
  that performs the cutover was deliberately not run (it restarts the
  enforcer), so the running unit still executes the old vendored copy.
- **side_effects:** `fanctl apply` with a GPU-off profile no longer zeroes
  the CPU fan — the off request is dropped at the write path and reported
  instead. The GPU slider at 0 is therefore inert while the CPU fan runs,
  which is the hardware's limit (ISS-009), not a new bug; the honest UI is a
  state selector, not a dial. `scripts/fan-gpu-off` and the slider tray
  still write the legacy `~/.config` intent copy, which the daemon does not
  read when `FAN_DESIRED_STATE` is pinned — a follow-up, not a change here.
- **related:** ISS-010, ISS-011, ISS-009

## CHG-017 — the throttle event series is durable, and sampled as deltas

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-10-22
- **subject:** `feat(fan_control): persist the throttle counters outside tmpfs; record them as deltas`
- **how:**
  - The thermal guard's event log moved from `/tmp/thermal_guard.log` to
    `/var/log/fan-control/thermal-guard.log` (`FAN_GUARD_LOG_DIR` overrides
    the directory). `/tmp` is a tmpfs on this host, so the log — the
    machine's only durable record of "it was too hot" — died with every
    reboot, without an error. `/tmp` remains the fallback for a run that
    cannot create the directory, and the file the line lands in says which.
  - Log lines now carry an **ISO date** as well as a time. A time without a
    date cannot be placed on a timeline that crosses midnight, which is
    exactly when a night of throttling ends.
  - The guard now records the throttle counters when they move:
    `THROTTLE pkg=<n> core=<n>`. The per-core total is new; the package
    counter alone answers "was the package throttled", not "how much of the
    machine was".
  - The collector samples both counters and writes a `*_delta` column for
    every counter. The raw value says "how many since boot"; the delta says
    "how many during this run", which is the quantity the study asks for and
    the one that stays meaningful across a reboot in the middle of a run. A
    counter that goes backwards contributes 0, never a negative number: the
    events before the reboot are already in the earlier row.
  - The collector's `SCHEMA_VERSION` went to 2 and `SUPPORTED_SCHEMA_VERSIONS`
    is `(1, 2)`, so the datasets collected before this change are still
    readable — they simply have no delta columns.
  - `scripts/thermal-guard.service` now runs the installed package
    (`/opt/fan-control/.venv/bin/python -m fan_control.thermal_guard`).
    Its `ExecStart` pointed at `/home/user/fan_control/scripts/thermal-guard.py`,
    a path that has not existed since the tree moved, and it was inside the
    encrypted home, which is unreadable at boot.
- **verify:**
  - `packages/data-collect/tests/test_throttle_deltas.py` — 10 tests: the
    delta column exists for every counter, the delta is the difference
    between ticks, a reset gives 0, an absent counter leaves the cell empty
    (absent is not zero), a version-1 dataset is still readable, the guard's
    log path is outside tmpfs, and the log line carries a date.
  - `./scripts/check.sh` → all gates passed.
- **reverse:** revert this commit. The guard's log returns to `/tmp` and the
  collector loses the delta columns.
- **side_effects:** the guard now writes to `/var/log/fan-control`, which
  did not exist before; it is created on first use and holds an append-only
  log that grows without bound. It is not tracked by either VCS and not
  rotated — a follow-up, not a change here. The live guard is **not**
  running on this machine and its unit is not installed by `install.sh`, so
  nothing about the running system changed.
- **related:** ISS-012, ISS-012a

## CHG-018 — GTK3 tray/runtime refactor, GUI/TUI fixes, thermal-guard service/status fixes, 0.1.1

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-11-15
- **subject:** `feat(gui,tui,ctl): centralize GTK3 runtime/tray, fix profile/TUI jank and thermal status, bump 0.1.1`
- **how:**
  - `gui/runtime.py` + `gui/tray_icon.py`: centralized GTK3 bootstrap (Gtk/Gdk/GLib/GIO 3.0) and unified tray abstraction (XApp preferred on Cinnamon/Mint for left-click-open/right-click-menu UX, AyatanaAppIndicator3 fallback), removing deprecated Gtk.StatusIcon usage from the primary surface.
  - `gui/surface.py`: migrated to runtime/tray abstraction; profiles moved to a dedicated notebook tab; footer Save/Close actions; manual/help opens via `Gtk.show_uri_on_window`; thermal status reads daemon state directly (`/tmp/thermal_guard_state.json`) and reports “not running”/unavailable clearly instead of “not reachable”.
  - `gui/app.py`, `gui/__init__.py`, `gui/async_util.py`, `gui/css.py`, `gui/keys.py`, `gui/charts.py`, `gui/pages/dashboard.py`: migrated to centralized GTK/runtime patterns and unified tray where applicable; HelpOverlay API kept compatible.
  - `app.py` (TUI): sticky action status so refresh no longer clobbers “loaded/saved” feedback; profile load paths persist intent and surface intent-save/refusal errors; safer fan/profile action intent handling.
  - `ctl.py`: added `fanctl gui` (detached GUI launch) and `fanctl tui` commands.
  - `intent.py`, `ec.py`, `hardware.py`, `sample.py`, `enforce.py`, `grind_detect.py`, `thermal_guard.py`: caching/lookup and polling-path optimizations (intent parse/layout/cooling/temp/nvidia/capture caches, batched chart updates, etc.) with freshness/revalidation guards.
  - Desktop/start-menu consolidation: single `Fan Control` launcher (`assets/fan-control.desktop`, `scripts/fan-control` now launches GUI surface), `scripts/install.sh` removes legacy tray/sliders menu entries.
  - Version bumped 0.1.0 → 0.1.1 across member packages and Cinnamon applet metadata.
  - Installed system service fixed during rollout: `/etc/systemd/system/thermal-guard.service` replaced with shipped unit and enabled/started (active); package rebuilt/reinstalled.
- **reverse:** revert this commit; reinstall previous package/service state; restore prior desktop entries and version strings.
- **verify:** `python3 -m py_compile` on modified modules passed; `packages/fan-control/tests/test_intent.py test_ec.py` 37 passed; `packages/fan-control/tests -m "not gui"` 206 passed, 19 deselected; `packages/fan-control/tests -m gui` 19 passed, 206 deselected; `test_app.py` 14 passed in-session (later run showed pytest-twisted environment failures unrelated to logic changes). Rebuilt/reinstalled deb; installer health OK; `thermal-guard.service` active.
- **side_effects:** `surface.py` and `app.py` remain parallel GUI surfaces (entry point still `surface:main`); Ayatana-only hosts have menu-centric tray UX vs XApp click semantics; GUI restore-clocks still uses `sudo -n` thermal_guard `--restore`; running GUI/TUI sessions must restart to pick up installed updates.

## CHG-019 — 0.1.2: perf/QoL follow-ups and minimal app icon

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-11-15
- **subject:** `chore: bump 0.1.2, optimize hot paths, add dev tooling/debug, refresh app icon`
- **how:**
  - Follow-up perf/QoL commits on top of 0.1.1: trimmed redundant collector/thermal/GUI sensor work, cached nvidia-smi in collector, added in-place sensor row updates, and improved dev ergonomics.
  - Added `.editorconfig`, `Makefile`, `scripts/dev-setup.sh`, `CONTRIBUTING.md`, root black/mypy tool config, `fan_control.debug`, and `fanctl --debug`.
  - Replaced the app icon with a minimal flat fan SVG and aligned desktop/install icon naming to `fan-control`.
  - Bumped workspace/package/applet metadata versions 0.1.1 → 0.1.2 and rebuilt/repacked/reinstalled the Debian package.
- **reverse:** revert this commit and reinstall the previous package/version.
- **verify:** `python3 -m py_compile` on modified modules; targeted tests (`test_intent.py`, `test_ec.py`, 37 passed) after perf edits; `scripts/build-deb.sh` produced `dist/fan-control_0.1.2_all.deb`; reinstall via `dpkg -i` completed (installer postinst/health as reported).
- **side_effects:** running GUI/TUI sessions must restart to pick up installed changes; custom icon visibility depends on icon-theme installation/lookup in the target environment.

## CHG-020 — clock control surfaces (D-Bus service + GUI), private-bus verified; system install pending

- **scope:** `project` · **status:** `pending` · **kind:** `script` · **date:** 2026-11-17
- **subject:** `feat(clock): expose clock/thermal writers as reversible surfaces over D-Bus`
- **how:**
  - `fan_control/clock_surfaces.py`: named surfaces (turbo, max_perf, governor, EPP, freq cap, power profile, thermal-guard/thermald units, GPU power, throttle counters) with current vs baseline, owner attribution, durable baseline + bounded undo history. Read/write interop goes through `clock_interop` (systemd D-Bus, PowerProfiles D-Bus); no subprocess in the read/write path.
  - `fan_control/clock_interop.py`: D-Bus adapters for systemd unit state/enable-disable and `net.hadess.PowerProfiles`; NVIDIA still isolated in one function (no NVML bindings installed).
  - `fan_control/clock_dbus.py`: root-owned D-Bus service `org.fancontrol.ClockSurfaces` exposing Status/History/Baseline/Restore/Undo/Set.
  - `fan_control/clock_client.py`: no-subprocess D-Bus client used by the GUI.
  - `gui/pages/cpugpu.py` + `gui/app.py`: new "Clock & thermal control surfaces" page section; per-surface Restore, Restore-all, Undo, and clock actions now call the D-Bus service (the old `sudo -n python -m ...` subprocess path is gone).
  - `gui/surface.py`: thermal tab Restore and status readout moved to `clock_client` (D-Bus); the `sudo -n thermal_guard --restore/--status` subprocess commands were removed. Readout now shows which surfaces are off baseline.
  - `fan_control/surface.py`: `_enforcer_state()` now reads the fan-enforcer unit over D-Bus via `clock_interop.systemd_active_state()` (raw ActiveState) instead of a `systemctl is-active` subprocess. Unavailable bus or any exception is a soft `{"active": None}` with an opt-in `debug()` line, matching the old systemctl failure contract; states such as `failed`/`activating` pass through unchanged instead of being folded to `inactive`. Added 9 parametrized/unit tests in `test_surface.py`.
  - `gui/app.py`: fixed the refresh path to actually pass the sampled `surfaces` into `update_cpugpu_page` (the control-surface rows were otherwise never populated).
  - Removed stale installed `gui/tray.py` and `gui/slider_tray.py` (pre-CHG-026 dead code with `fan-gpu-off/on` + `systemctl` subprocess calls; nothing imports them — both surfaces use `tray_icon.py`). Backups in `/tmp/fan-activation-backup-20261117`.
  - `scripts/clock-dbus.conf`, `scripts/fan-clock-dbus.service`, `scripts/org.fancontrol.ClockSurfaces.service`: D-Bus policy, systemd unit, activation file (repo only, NOT installed).
  - `scripts/clock-surfaces`: CLI helper retained for direct/fallback use.
- **root cause of the earlier outage (recorded so it is not repeated):**
  - The first policy draft used `interface="..."` on `<allow>`; the valid D-Bus attribute is **`send_interface`**. `dbus-daemon` rejected the whole config ("Attribute \"interface\" is invalid on <allow> element in this context"), so the policy was never loaded. The default `<deny own="*"/>` therefore caused the `AccessDenied` on bus-name ownership.
  - Restarting `dbus.service` with that invalid file made dbus-daemon fail to start; logind/lightdm lost the bus and logged out session c3. A later power-key press rebooted the machine. Fix: the corrected policy, plus a rule that config validity is proven on a private bus before any system-bus restart.
- **reverse:** `sudo systemctl disable --now fan-clock-dbus.service`; remove `/etc/dbus-1/system.d/org.fancontrol.ClockSurfaces.conf`, `/etc/systemd/system/fan-clock-dbus.service`, `/usr/share/dbus-1/system-services/org.fancontrol.ClockSurfaces.service` and reload the D-Bus config (never restart the daemon on a live desktop); restore the four backed-up GUI/clock modules in site-packages from `/tmp/fan-activation-backup-20261117`; delete the new modules and the baseline/history in `/var/lib/fan-control`.
- **verify:** private `dbus-daemon` with a system-like policy (deny-own + include of the repo policy) starts cleanly; the service owns `org.fancontrol.ClockSurfaces` as root; Status/History/Baseline/Restore/Set/Undo all return expected JSON; D-Bus client calls produce no introspection errors; `py_compile` passes on all six touched modules. Activated on the real system: policy/unit/activation installed, D-Bus config reloaded via org.freedesktop.DBus.ReloadConfig (daemon PID unchanged, no restart), service active and owning the bus name. Real-bus Status/History/Baseline/Restore/Set/Undo verified; no-op Set->Undo round-trip left history unchanged; clocks and thermal-guard unchanged after restore.
- **side_effects:** "unavailable" readings (bus/service down) are no longer reported as tweaks or restored; baseline capture preserves the previous value for unavailable surfaces. `scripts/clock-surfaces` still invokes `clock_surfaces` directly (with elevation) and works without the bus service. GUI clock actions report "clock service unavailable" if the privileged service is stopped or uninstalled. All active GUI/headless-surface code is subprocess-free; the only remaining subprocess calls are the two isolated `nvidia-smi` calls inside `clock_interop` (privileged service side), which need pynvml to remove.

## CHG-021 — host uninstall of fan-control (project preserved)

- **scope:** `project` + `host` · **status:** `applied` · **kind:** `policy` · **date:** 2026-11-17
- **subject:** `revert(host): uninstall fan-control services and startup artifacts; keep the project checkout intact`
- **how:**
  - Stopped and disabled `fan-enforcer.service`, `fan-clock-dbus.service` and `thermal-guard.service`; purged the `fan-control` 0.1.2 Debian package.
  - Removed the system artifacts: `/etc/systemd/system/{fan-enforcer,fan-clock-dbus,thermal-guard}.service` (plus backups and wants symlinks), `/etc/udev/rules.d/*fan-control*.rules` and its `.bak` files, `/etc/dbus-1/system.d/org.fancontrol.ClockSurfaces.conf`, `/usr/share/dbus-1/system-services/org.fancontrol.ClockSurfaces.service`, `/etc/sudoers.d/fan-control-modprobe`, `/etc/fan-control`, `/var/lib/fan-control`, `/usr/local/lib/fan-control`, `/opt/fan-control`, `/var/log/fan-control`.
  - Removed user launchers and state: `~/.local/bin/fan-control*`, `fan-gpu-{on,off}`, autostart/desktop entries, `~/.config/fan_control`, and the flatpak app cache under `~/.var/app/io.github.wiiznokes.fan-control`.
  - Reloaded systemd and the D-Bus config with `org.freedesktop.DBus.ReloadConfig`; deliberately did **not** restart `dbus.service` (see the outage root cause in CHG-020).
  - Copied every removed system artifact to `~/Documents/diagnostic-dump-2026-11-17/configs/fan-control/` before removal.
- **reverse:** reinstall `dist/fan-control_0.1.2_all.deb`, then restore files from that dump; validate any D-Bus policy on a private bus before re-enabling `fan-clock-dbus.service`.
- **verify:** `dpkg -l | grep fan-control` empty; `systemctl list-unit-files | grep -E 'fan-enforcer|fan-clock|thermal-guard'` empty; no fan-control processes; no `fan-control`/`fan-gpu-*` binaries on PATH; no fan-control system or user files left; `git status` in `/mnt/data/workspace/fan-control` clean before these doc edits.
- **side_effects:** fan enforcement is released to the EC/BIOS; sysfs permissions set by the udev rule persist until reboot; the clock/thermal D-Bus surface and GUI/TUI launchers are unavailable. Project source, data and docs were untouched. `/usr/sbin/fanctl` was **kept**: `dpkg -S` attributes it to the distro package `ubuntu-fan` and its md5 matches that package's md5sum; this project's `fanctl` was shipped at `/opt/fan-control/scripts/fanctl` and was removed with `/opt`. `i8kutils` and `ubuntu-fan.service` were also kept (distro packages, unrelated to this project). The D-Bus policy failure recorded in CHG-020 is the likely trigger for the observed desktop logout/reboot churn.

## CHG-022 — fanviz animation: stop the 20fps timer when hidden; 30→20fps while spinning

- **scope:** `project` · **status:** `applied` · **kind:** `package` · **date:** 2026-11-19
- **subject:** `perf(fanviz): self-stopping animation timer + lower redraw rate`
- **how:**
  - Audited every long-running surface for the reported "+100% CPU": enforcer daemon (0.0% CPU, 1.5s sleep), `intent`/`hardware`/`clock_interop`/`clock_surfaces` hot paths (all TTL-cached), TUI (2s timer), Cinnamon applet (async `Gio.Subprocess`, 3s timer, removed on unload), `thermal_guard`/`grind_detect` (sleep-bounded loops). None of these spins. The one genuine continuous consumer was the fanviz shared animation engine: `needs_animation()` stayed True whenever `_display_rpm > 0.5`, so a spinning fan kept the 30fps timer and Cairo `queue_draw()` running forever, even while the dashboard tab was hidden.
  - `fanviz/animations.py`: `FPS` 30→20 (`TICK_MS` 33→50ms) — sufficient for a ~200px decorative fan, a third fewer redraws; documented the CPU budget in the class docstring.
  - `fanviz/fan_widget.py`: added `_is_visible()` (safe `get_mapped()` probe); `needs_animation()` now returns False when the widget is unmapped (hidden tab), so the engine's `_tick` stops itself. `update()`/`attach()` already call `ensure_running()`, so the timer restarts when the dashboard becomes visible and receives a fresh RPM reading.
  - Added `packages/fanviz/tests/test_animations.py` (6 tests: idle/hidden stop, gone-widget stop, no-hook widget, restart, frame-rate cap) and `test_fan_visibility.py` (4 tests: visible vs hidden spinning fan, hidden-only engine stop, streaming selection effect).
  - Added `packages/fan-control/tests/test_gui_animation.py`: end-to-end test on the private Xvfb display — builds the real dashboard page and fan card, feeds a simulated 6000-rpm fan through `update_fan_card`, and observes the shared engine across visible → hidden → visible. Asserts ~20fps while visible, self-stop with 0 draws while hidden, and restart at ~20fps on return.
- **reverse:** revert the two source files; delete the three new test files and this CHANGES entry. No system/installed artifacts were changed (the installed package is separate).
- **verify:** `./scripts/check.sh --quick` all 7 gates green (333 headless + 20 GUI + 20 analysis, flake8, imports, one-EC-path). New fanviz tests: 37 pass. End-to-end GUI probe (real GTK dashboard under Xvfb, 2s windows): visible 40 ticks/40 draws @ 19.9/s; hidden 1 tick/0 draws; back-visible 39 ticks/39 draws @ 19.4/s. Simulator (60-tick window, dashboard hidden): before 60 timer ticks + 60 Cairo draws, after 1 tick + 0 draws. No regression observed.
- **investigation — the single residual tick after hiding (documented, not changed):** the engine's self-stop tail leaves exactly one GLib callback wakeup after a tab switch: the timeout source was already scheduled when the widget became unmapped, and a self-stopping timer can only notice that state when its next callback fires. That callback issues **0** `queue_draw()` calls (the widget is unmapped) and removes the source, so there is no rendering or ongoing CPU cost. Options considered and rejected as not low-risk / not clean: (a) hooking the GTK `unmap` signal to cancel the source — verified experimentally that it does not fire for a `Gtk.Stack` page change, and stopping a shared engine from one widget's unmap would break other still-visible widgets; (b) checking `needs_animation()` at the top of `_tick()` — cannot reduce the GLib wakeup count and only skips a few float ops. Rationale recorded in `animations.py::_tick`, the GUI test, and here. No code change for this item.
- **side_effects:** blade rotation on a visible fan is now capped at 20fps (visually indistinguishable at this widget size); while the dashboard tab is hidden the fan artwork is not repainted, and resumes on the next refresh once visible. No control/safety logic touched — `ec.py`/`enforce.py`/intent unchanged.

## CHG-023 — performance review of the remaining fan-control apps (no code change)

- **scope:** `project` · **status:** `applied` · **kind:** `docs` · **date:** 2026-11-20
- **subject:** `docs(perf): audit the other fan apps; document why repeated writes are load-bearing`
- **how:** Reviewed every remaining long-running app/timer found by grep (`while True`, `sleep`, `timeout_add`, `Mainloop.timeout_add_seconds`) and measured the hot paths with `cProfile` rather than guessing. Findings:
  - **enforcer daemon** (`enforce.py`): 1.5s sleep, 0.0% CPU, intent parse + layout cached; write dedupe (`_LAST_APPLIED`) already present.
  - **TUI** (`app.py`): 2s `set_interval`, chart rebuilds 60 points/tick; `hardware.discover` TTL-cached, nvidia TTL-cached; `get_cpu_state` uncached but ~0.5ms, not worth a cache.
  - **GTK GUI** (`gui/app.py`, `gui/surface.py`): 2s timers, in-flight/queued guards, D-Bus instead of subprocess, caches; already optimized in CHG-018/019/020.
  - **Cinnamon applet** (`applet.js` + `panel_state.py`): `Gio.Subprocess` async at 3s, timer removed on unload; `panel_state` reads only the needed sysfs nodes. Measured 6.7ms/call, dominated by two EC fan reads (~2.6ms each) — hardware-bound, and each invocation is a fresh process, so an in-process cache cannot help. Converting to a persistent sampler is an architectural change, not a low-risk one.
  - **`fan_adaptive.py` watchdog**: re-applies `ec.apply_plan` every 1.5s **by design** — that repetition is what defeats the EC's periodic revert to auto mode. Dedupe would break the watchdog; kept as-is.
  - **`thermal_guard.py`**: CPU `max_perf_pct`/`no_turbo` rewritten every 2s. A dedupe/reassert prototype was implemented, measured, then **reverted**: the writes cost ~0 CPU, while a 30s reassert window could leave a hot machine unthrottled if thermald or a GUI clock action resets a knob. A comment in `apply()` now records why these are deliberately not deduped (unlike the GPU path, whose expensive nvidia-smi subprocesses justify a 30s reassert). Throttle-counter CPU glob is 16 dirs / ~0.1ms per tick — not worth caching.
  - **`slider_tray.py`**: standalone legacy app with a 2s EC-read tooltip thread, but the installer actively **removes** its desktop entries (`remove_legacy_desktop_entries`) and nothing imports it — dead code; optimizing it adds risk with no benefit.
  - **`grind_detect.py`**: `arecord` per tick at 1.5s is intentional audio capture; device list is 30s-cached.
- **reverse:** delete this entry and restore the explanatory comment in `thermal_guard.apply()`. No behavioural code changes remain from this review.
- **verify:** `cProfile` of `hardware.discover` (0.15ms/call), `get_cpu_state` (0.5ms), `panel_state.collect` (6.7ms, EC-bound), throttle glob (0.1ms); `./scripts/check.sh --quick` all 7 gates green (333 headless + 20 GUI + 20 analysis, flake8, imports, one-EC-path); `test_thermal_grind.py` 8 pass.
- **side_effects:** none behavioural. The only source change is a documentation comment in `thermal_guard.apply()` explaining why the throttle writes are intentionally repeated; all prototype code and tests for that item were reverted.
- **finding from the independent review — PRE-EXISTING, NOT from this perf work (now fixed, see CHG-024):** `enforce.py:184-186` deduped on `signature = tuple(sorted(scoped.items()))` and returned early when the intent was unchanged, relying on the comment that "the EC holds the last written duty until another plan arrives." That assumption contradicts both this module's own docstring (`:19-21`, "the repetition is the point: the Dell EC periodically reverts fans to automatic mode") and `HARDWARE_NOTES.md:48` ("Dell EC periodically reverts fans to auto mode — daemon re-applies every 1.5s"). If the EC reverted while the intent was unchanged, `_LAST_APPLIED` prevented the rewrite, silently losing the hold. The dedupe predated the performance work (introduced in `d1c09c7`, 2026-11-17); option (a) from this finding was approved and implemented in CHG-024.

## CHG-024 — enforcer re-applies the EC plan every pass (option (a) of the CHG-023 finding)

- **scope:** `project` · **status:** `applied` · **kind:** `package` · **date:** 2026-11-20
- **subject:** `fix(enforce): remove unchanged-intent early return so EC auto-revert is always corrected`
- **how:**
  - `enforce.py`: removed the `if signature == _LAST_APPLIED.get(): return False` early return in `apply_once`. Every pass now calls `ec.apply_plan`, matching the module docstring (`:19-21`), `HARDWARE_NOTES.md:48`, and the `fan_adaptive` watchdog (`scripts/fan_adaptive.py:599`), which never deduped.
  - Preserved the `_LAST_APPLIED` `ContextVar` (still per-thread/context, still `.set()` after each write) so daemon and GTK GUI callbacks remain isolated; it is now recorded state, not a write gate. Timer paths unchanged: the daemon still sleeps `INTERVAL = 1.5s` (`enforce.py:236-241`), and the 2s GUI/thermal timers are untouched.
  - Updated the `_LAST_APPLIED` comment and `apply_once` docstring to state why the repetition is deliberate.
  - Added `test_daemon_rewrites_after_an_ec_revert_on_unchanged_intent` in `tests/test_ec.py`: after the first apply, simulates the EC reverting the shared level and PWM registers to auto, then feeds the *same* intent on the next pass and asserts the daemon rewrites (level non-zero, PWM + `cur_state` writes present).
- **reverse:** restore the `if signature == _LAST_APPLIED.get(): return False` branch and its old comment in `apply_once`; remove the new test and this entry.
- **verify:** `pytest packages/fan-control/tests/test_ec.py -q` → 21 pass. Mutation-style proof: with the old dedupe restored in-process, the simulated EC-revert pass would be skipped (`True`); the new code performs 5 hardware writes and restores the posture. `./scripts/check.sh --quick` all 7 gates green. `scripts/check_ec_path.py` still reports the single EC write path.
- **side_effects:** the enforcer now performs ~57,600 more identical sysfs write-sets/day (one per 1.5s pass) — deliberate: it is the only active defence against the EC reverting fans to auto (`fanctl hold` only samples). Writes remain idempotent and ordered through the single `ec.apply_plan` path, so no change to the shared-register safety rules (ISS-010). No timer cadence changed.

## CHG-025 — fossil→git migration; Git is primary, fossil preserved rollback-only

- **scope:** `project` + `host` · **status:** `applied` · **kind:** `policy` · **date:** 2026-11-20
- **subject:** `chore(vcs): migrate fossil history to git; document rollback + venv caveat`
- **how:**
  - Backed up before touching anything: `/home/user/fan-control-backup-20261120T074413Z.tar.gz` (source tree incl. both VCS markers, SHA-256 `ae12e283…bad33f`) and `/home/user/fan-control-git-history-20261120.bundle` (`git bundle verify`: complete history, 6 refs). A fresh post-migration tarball followed: `/home/user/fan-control-postmigration-20261120T075030Z.tar.gz` (SHA-256 `a06617c0…ef15ec`), whose fossil file hash-matches the live one.
  - Ran `/mnt/data/workspace/fossil2git/fossil2git.py` on a **copy** — the tool refuses an in-place migration when `.git` exists, and deleting `.git` would have destroyed history. Result: 77 fossil check-ins → 77 git commits, all 182 fossil-tracked files present in git (196 total), plus a rescue commit for 40 uncommitted entries. `fossil-migration-kit verify` (with an explicit `--fossil2git` path, since its default is stale) passed the set-difference gate.
  - Swapped the migrated copy into place; renamed the original to `/mnt/data/workspace/fan-control-pre-migration` (unchanged: fossil head `61d9f2eba3`, git head `537f87f`). Imported the old git history as preserved branches `pre-fossil-migration/master` (`537f87f`), `pre-fossil-migration/forgejo-main` (`d1c09c7`) and `pre-fossil-migration/backup/pre-merge` (`a0db89e`).
  - `fan_control.fossil` and `.fslckout` remain in the checkout as **rollback-only**; docs and this log now say git/`master` is primary and warn against committing to fossil.
  - Venv caveat: immediately after the swap the three venvs were symlinks into `fan-control-pre-migration/`. They were materialized as real, self-contained directories (`cp -a` from the preserved originals, then the symlinks removed). The `.gitignore` entries that ignored those symlinks are kept harmlessly.
  - Updated `README.md` and `CONTRIBUTING.md` (git workflow, fossil rollback-only, venv caveat); this log header now names git as primary; `scripts/git-mirror.sh` and its test are legacy rollback helpers, not the normal workflow.
- **reverse:** swap `fan-control` and `fan-control-pre-migration` back (both are intact), or extract the pre-migration tarball; the git bundle restores the old history.
- **verify:** independent audit confirmed 78 commits on `master` at `eaad15b`, clean tree, all three preserved refs resolve, all 182 fossil-tracked files in git (14 extra files are legitimate git-only additions), bundle verifies, pre-migration dir intact, git identity is `opencode` (not `fossil2git`). `./scripts/check.sh --quick` green after materializing the venvs (333 headless + 20 GUI + 20 analysis, flake8, imports, one-EC-path).
- **side_effects:** git is now the single commit target; `fossil commit` is obsolete for this checkout. The `.venv*` directories are real copies (~700 MB total) rather than symlinks, so they no longer depend on `fan-control-pre-migration/`. A post-migration fossil DB read can change its mtime/hash via SQLite metadata churn without changing the check-in history (`61d9f2eba3` is unchanged) — the post-migration tarball was taken when the hash matched exactly.
- **follow-up (both audit risks resolved):** (1) `scripts/run_notebook.py` gained `--no-write`, and `scripts/check.sh` now passes it, so the notebook gate no longer dirties `fan_study.ipynb`; `tests/test_run_notebook.py` pins the flag, the default write-back, and the gate wiring. (2) The sibling `fossil-migration-kit` had a stale default engine path (`/home/user/projects/fossil2git/...`) that made `migrate` fail unless `--fossil2git` was passed; its default now points at `/mnt/data/workspace/fossil2git/fossil2git.py` and an end-to-end `migrate` with no explicit flag passes with `failures: 0`.

## CHG-026 — installer adds a start-menu entry and Desktop shortcut

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-11-20
- **subject:** `feat(install): install GUI launcher, start-menu entry and Desktop shortcut`
- **how:**
  - `packages/fan-control/assets/fan-control.desktop`: `Exec`/`TryExec` now use the absolute `/usr/local/bin/fan-control` so a double-clicked launcher works even when the GUI session's PATH lacks `/usr/local/bin`.
  - `scripts/install.sh`: added `GUI_LINK`, `MENU_ENTRY` and `DESKTOP_SHORTCUT`; new `install_launchers()` symlinks `scripts/fan-control` to `/usr/local/bin/fan-control`, then installs the one `.desktop` asset to both `~/.local/share/applications/` (start menu) and `~/Desktop/` (executable shortcut), backing up any prior file and honouring `--dry-run`. Refreshes the applications menu database when available. Removed the old passive "fix Icon if the menu entry already exists" logic — the entry is now installed from the asset, so it cannot drift.
  - `scripts/uninstall.sh`: removes all three new artifacts.
  - `health` checks the launcher, menu entry and Desktop shortcut; the install manifest records their paths.
  - `tests/test_install_contract.py`: four new tests pin the absolute Exec, the three install destinations from one source asset, the uninstall reversal, and the health/manifest wiring.
  - `README.md`: documents the two shortcuts and how they are removed.
- **reverse:** revert these five files; the entries are removed by the updated uninstaller.
- **verify:** `pytest tests/test_install_contract.py` → 12 pass (2 host-dependent skips). `bash -n` on both scripts clean; `shellcheck -S warning` clean; `desktop-file-validate` passes. `./scripts/check.sh --quick` all 7 gates green. A real root dry-run was not possible on this host (`sudo` needs a password), so the dry-run paths are covered by the contract tests and static checks rather than an end-to-run install.
- **side_effects:** installing now creates a symlink in `/usr/local/bin` and two user-owned `.desktop` files; uninstalling removes them. No system service, intent file or hardware behaviour changed. The Desktop entry appears only if a `~/Desktop` directory exists (it is created if absent).

## CHG-027 — parallel swarm perf pass over all four member projects

- **scope:** `project` · **status:** `applied` · **kind:** `package` · **date:** 2026-11-20
- **subject:** `perf: hoist fanlab median, dedupe camera probe, cut duplicate sysfs reads and applet widget churn`
- **how:** Four independent read-only audit agents ran in parallel (core, GUI surfaces, fanviz+fanlab, data-collect), each asked for measured evidence and a KEEP / SAFE-WIN / RISKY verdict. Only the four measured SAFE-WINs were applied; everything else was explicitly KEEP (load-bearing reassertion, already-cached paths, or sub-microsecond savings not worth the risk). Changes:
  - `packages/fanlab/fanlab.py`: `band_peak_ratio` takes an optional precomputed `floor`; `defect_feature_frame` computes `np.median(spec)` once per spectrum instead of 8× (median was 67% of frame time). Local measurement: 4-band sample 47.5 ms → 8.1 ms (5.84×); agent's 400-row frame 395 ms → 109 ms (3.63×); output numerically identical. Test added.
  - `packages/data-collect/data_collect/readers.py`: `read_all` computes `camera_probe()` once per tick and derives both `camera_present` and `ambient_lux` from it (FULL tier) — removes one ffmpeg spawn and one camera open per tick (~76 ms). Test added.
  - `packages/fan-control/fan_control/clock_surfaces.py`: compute `owner_for_clock()` once per `read_surfaces()` instead of twice — removes two redundant sysfs reads per uncached sample.
  - `packages/fan-control/assets/cinnamon/fan-control@local/applet.js`: cache each row's last `segments` and rebuild the 5 meter widgets only when the count changes — removes ~10 widget destroys/creates and ~200 CSS recomputes/min in the Cinnamon shell.
- **reverse:** revert these four source files and remove the two new tests; all changes are additive/behavior-preserving.
- **verify:** `pytest packages/fanlab/tests` 21 pass, `pytest packages/data-collect/tests` 52 pass, `pytest packages/fan-control/tests/test_clock_surfaces.py` 14 pass; `./scripts/check.sh --quick` all 7 gates green. Numeric equivalence of the fanlab change asserted by `test_band_peak_ratio_cached_floor_matches_default`.
- **side_effects:** no behavioural changes. The applet meter now updates only on a segment-count change rather than every 3s, which is the same visible result. Camera columns still come from one consistent probe. No EC write path, thermal reassertion, timer cadence or consent semantics touched. Agents found no unbounded caches/lists in production code and confirmed all load-bearing repetition (enforcer 1.5s, thermal guard 2s) is intact.
- **not changed (agent KEEP/RISKY, recorded so it is not re-litigated):** `hardware.discover` glob (~0.15ms), `get_cpu_state` (~0.5ms), throttle-counter glob (~0.1ms), `panel_state` subprocess (architectural), chart redraws (throttled to ≤1/4s), `grind_detect` Goertzel (numpy would alter study features), blade-path geometry (visual risk): none has a favorable CPU/risk ratio.
- **benchmark (parent `77de503` vs head `778b72b`, isolated git worktrees, cleaned up afterwards):** table —
  | Path | Parent | Head | Ratio | Regression? |
  |---|---|---|---|---|
  | fanlab 400-row × 4001-bin frame (10 warm runs) | median 0.252 s | median 0.084 s | 3.0× faster | No — outputs identical (max abs diff 0.0, allclose True) |
  | data-collect FULL tick, `camera_probe` calls/tick | 2 | 1 | 2× fewer | No — both columns identical |
  | clock `read_surfaces(force=True)` sysfs reads (guard inactive) | 11 | 9 | 2 fewer | No — 11 surfaces both; 20-sample median 7.9 ms → 6.6 ms |
  | Cinnamon meter widgets rebuilt per 3 s tick (static count) | 10 | 0 when segments unchanged | — | No — only the rebuild condition changed |
- **benchmark evidence quality:** fanlab timings had high cold-run variance; the quoted medians are warm (one warmup + 10 runs) and stable. data-collect wall time used a fake probe (~0.2 ms/100 ticks in both) so the real saving is the removed ffmpeg spawn (~76 ms/tick), evidenced by the 2→1 call count. Clock reads: an initial run with the thermal guard stubbed `active` masked the difference (7 vs 7) because `owner_for_clock` short-circuits; the valid comparison stubs the guard `inactive` and exercises the hoisted path (11→9). GUI meter figures are a static code count, not a GJS wall-time measurement — no Cinnamon/GJS harness is available here. **Conclusion: no regressions on any of the four optimized paths; the intended speedups are measured, not assumed.**

## CHG-028 — headless CLI available globally as `fan`, `fanctl` and `fan-control`

- **scope:** `project` + `host` · **status:** `applied` · **kind:** `script` · **date:** 2026-11-20
- **subject:** `feat(cli): expose fanctl as fan and fan-control; GUI renamed fan-control-gui`
- **how:**
  - `scripts/install.sh`: `install_cli()` now symlinks `/usr/local/bin/fanctl`, `/usr/local/bin/fan` and `/usr/local/bin/fan-control` to `scripts/fanctl`. The GUI launcher moves to `GUI_LINK=/usr/local/bin/fan-control-gui` so a CLI alias never shadows the tray launcher. `require_sources`, health checks and the install manifest were updated; `scripts/uninstall.sh` removes all five links.
  - `packages/fan-control/assets/fan-control.desktop`: `Exec`/`TryExec` now point at `/usr/local/bin/fan-control-gui`.
  - `fan_control/ctl.py`: `cmd_gui` resolves `shutil.which("fan-control-gui")`, not `"fan-control"` (which would now launch the CLI).
  - Cinnamon applet: "Open Fan Control GUI" spawns `/usr/local/bin/fan-control-gui` with a legacy user-local fallback.
  - Docs: `README.md`, `INSTALL.md` and the offline manual use the new names.
  - Tests: contract tests pin the three CLI links, the GUI name, the desktop Exec, and the uninstaller/health/manifest wiring; `test_ctl.py` pins `cmd_gui` using `fan-control-gui`.
- **reverse:** revert these files; the installer/uninstaller handle the links on a normal install cycle.
- **verify:** `pytest tests/test_install_contract.py packages/fan-control/tests/test_ctl.py` → 49 pass (2 host-dependent skips); `./scripts/check.sh --quick` all 7 gates green. On this host `/usr/local/bin` is root-owned and no passwordless sudo is available, so the system links could not be created here; equivalent user-local links in `~/.local/bin` were smoke-tested: `fan triage` → HEALTHY, `fan-control status --json` → valid JSON.
- **side_effects:** `fan-control` now runs the headless CLI, not the GUI — anyone invoking the old GUI command must use `fan-control-gui` (documented in README/INSTALL/manual). The system-wide install (when run as root) creates two additional symlinks in `/usr/local/bin`. No hardware, intent or service behavior changed.

## CHG-029 — resolve command-name inconsistencies left by CHG-028

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-11-20
- **subject:** `fix(cli): GUI wrappers/docs use fan-control-gui; behavioral name tests`
- **how:** A repository-wide audit found seven inconsistencies from the CHG-028 alias change; all fixed:
  - `scripts/launch.sh` resolved the GUI via `/usr/local/bin/fan-control` (now the CLI) — changed to `fan-control-gui` in all three candidates, plus the comment and error string.
  - `packages/fan-control/pyproject.toml` still declared a pip console script `fan-control = fan_control.gui.surface:main` (a GUI binary under the new CLI name) — renamed to `fan-control-gui`.
  - `README.md` "First use" and "Safe working examples" blocks still used the legacy `fan-ctl` command — normalized to the canonical `fanctl`, with `fan`/`fan-control` aliases shown once.
  - `CHANGES.md` CHG-028 "verify" claim of 47 passing tests was a copy-paste from a broader run — corrected to the actual 49 pass + 2 skips of the two named test files.
  - `test_ctl.py`: replaced the source-text grep for `cmd_gui` with a behavioural test (stubbed `shutil.which`/`Popen`) asserting the spawned command is built from `fan-control-gui`, never `fan-control`.
  - Added contract tests pinning `scripts/launch.sh` and the `pyproject.toml` console script to `fan-control-gui`, and docs (README/INSTALL/manual) to the new names with no stale `fan-ctl` in README.
  - `scripts/fan-control` comment no longer presents `~/.local/bin/fan-control` as a GUI symlink.
- **reverse:** revert these six files; each change is additive/behaviour-preserving with respect to the intended CHG-028 semantics.
- **verify:** `pytest tests/test_install_contract.py packages/fan-control/tests/test_ctl.py` → 49 pass (2 host-dependent skips); `./scripts/check.sh --quick` all 7 gates green (346 headless + 20 GUI + 21 analysis, flake8, imports, one-EC-path).
- **side_effects:** `pip install -e` now creates a `fan-control-gui` console script instead of `fan-control` — the old GUI command name is intentionally gone (CHG-028). No hardware, intent or service behavior changed.

## CHG-030 — installer heals stale installed code; health detects link/module drift

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-11-20
- **subject:** `fix(install): refresh installed venv modules and flag stale symlink targets`
- **how:** A read-only audit compared the checkout with `/opt/fan-control`, `/usr/local/bin`, system config and launchers. Findings and fixes:
  - Idempotence gap: `install_daemon_source()` only *removed* the legacy vendored copy; `--health` reported `DRIFT` for the installed `enforce.py` and said "fix: sudo scripts/install.sh" — but a rerun never healed it. It now refreshes `enforce.py` **and** `ctl.py` in the installed venv from the checkout (with backup, dry-run guard, and a service restart only when the daemon changed). The two modules the PATH bootstrap and the unit actually run can no longer stay stale across a reinstall.
  - `installed_daemon_module()` generalized to `installed_module NAME`, shared by health and refresh so they inspect the same paths.
  - `health()` now checks symlink **targets** (`readlink -f`) against `$REPO/scripts/fanctl` and `$REPO/scripts/fan-control`, not just `-L` existence, and checks the installed `ctl.py` for drift. Verified on this host: health now reports the stale `/opt` link, stale `enforce.py` and stale `ctl.py` — previously it caught only the enforcer.
  - `uninstall.sh` now removes the user-local `fan`/`fan-control`/`fan-control-gui` aliases created by early CHG-028 smoke tests, the installed hicolor icon copies, and the timestamped `.bak.*` files that accumulate across reinstalls.
  - Added contract tests for module refresh, link-drift checks and uninstall cleanup.
- **reverse:** revert `scripts/install.sh`, `scripts/uninstall.sh` and the test; no system state was changed by this work.
- **verify:** `bash -n` on both scripts clean; `pytest tests/test_install_contract.py` 17 pass (2 skips); `./scripts/check.sh --quick` all 7 gates green. `scripts/install.sh --health` on this host now reports the three real DRIFT conditions (was silent on two of them).
- **side_effects:** none on the installed system — the fixes only change what a future root run of `install.sh`/`uninstall.sh` does. The audit's P0/P1 findings (stale installed `enforce.py` still lacking the CHG-024 fix, stale `ctl.py` GUI name, missing system links, stale autostart/manifest) remain live on this host until a root install is performed; this host has no passwordless sudo. The `.venv` package refresh is a targeted file copy, not a full `pip install` — it updates the two behaviour-bearing modules the project actually executes.

## CHG-031 — optional temperature label on tray/panel icon

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-11-26
- **subject:** `feat(gui): optionally show package temperature on the tray icon`
- **how:**
  - `fan_control/gui/tray_icon.py`: added `set_label(text)`; XApp uses `set_label`, Ayatana uses best-effort `set_label` (no-op where unsupported).
  - `fan_control/config.py`: added `UI_SETTINGS_FILE`, `UI_DEFAULTS` (`tray_show_temperature: True`), and `load_ui_settings`/`save_ui_settings`/`get_ui_setting`/`set_ui_setting` for small persisted UI display options.
  - `fan_control/surface.py`: menu model includes a checked `toggle-temp-label` command (“Show temperature on panel”) backed by `config.get_ui_setting("tray_show_temperature")`.
  - `fan_control/gui/surface.py`: handles `toggle-temp-label`, persists the setting, and applies a tray label (`{pkg:.0f}°C` or `--°C` when unavailable; empty when disabled) on every snapshot refresh.
  - `fan_control/gui/app.py`: the full GUI app tray icon also applies the same optional temperature label from `hw.temperatures` on refresh.
  - `assets/cinnamon/fan-control@local/settings-schema.json`: clarified `show_icon` description to “Show temperature label on panel” (the applet already displayed the temperature label; description was misleading).
  - `tests/test_surface.py`: isolated UI settings in the `ctl` fixture; updated checked-menu assertion and added `test_menu_has_optional_temperature_display_toggle`.
- **reverse:** revert the listed files; remove `UI_SETTINGS_FILE` (`~/.config/fan_control/ui.json`) if present. No hardware/intent/service behavior changes.
- **verify:** `.venv-gui/bin/pytest packages/fan-control/tests/test_surface.py packages/fan-control/tests/test_gui_surface.py -q` → 61 passed (includes new toggle test). `./scripts/check.sh --quick` → all 7 gates green (349 headless + 2 skipped, 20 GUI, 21 analysis, notebook, flake8, imports, single EC write path).
- **side_effects:** Default is on — existing tray users will see package temperature next to the tray icon after update; can be disabled from the tray menu “Show temperature on panel”. Ayatana backend label support is best-effort; XApp (preferred on Cinnamon/Mint) shows the label. No fan control, intent, enforcer, or hardware write behavior changed.

## CHG-032 — stop tray idle spin; audit one-shot scheduling; reduce GUI redraws

- **scope:** `project` · **status:** `applied` · **kind:** `package` · **date:** 2026-11-27
- **subject:** `perf(gui): eliminate tray busy loop and cut menu/animation churn`
- **how:**
  - `fan_control/gui/surface.py`: the startup sample was passed directly to `GLib.idle_add` while `_tick()` returned `True` for its recurring timeout role. GLib therefore reran it continuously at idle priority. Startup now uses a one-shot adapter; all Python idle callbacks in the monorepo route through `fan_control/gui/async_util.py:run_idle_once`, which discards callback return values and always returns `False`.
  - `fan_control/gui/async_util.py`: added a lazy, single-worker **daemon** executor with idempotent non-blocking shutdown. `SurfaceApp` and the full dashboard use it so a blocked hardware/D-Bus read cannot keep the process alive after the UI quits.
  - `fan_control/gui/surface.py`: one-shot source IDs are tracked and cancelled on shutdown; worker-delivered callbacks recheck shutdown state. UI settings are read on a five-second cache in the sampler worker, not parsed on every GTK repaint. Unchanged slider adjustments are not reset.
  - Taskbar menu rows are built once and updated in place; status/checkmark changes no longer destroy and recreate the whole `Gtk.Menu`. A menu refresh now reuses the existing backend proxy.
  - `packages/fanviz/fanviz/animations.py`: visible fan redraws capped at 12fps instead of 20fps (40% fewer redraws; 60% below the original 30fps loop). Hidden-tab self-stop behavior is unchanged.
  - `scripts/bench_gui.py`: repeatable private-Xvfb benchmark with fake hardware, temporary intent/lock/settings files, its own authenticated X server, process-CPU/context-switch counts, menu allocation counts, and actual Cairo render counts.
  - Regression coverage: `tests/test_idle_scheduling.py` pins one-shot return semantics, daemon shutdown, the single direct `idle_add` call, and GJS timer cleanup. `test_gui_surface.py` covers startup cancellation, menu reuse, settings caching, unchanged sliders, and the real open-panel → change both fan intents → close/reopen → quit workflow on private Xvfb.
- **reverse:** revert the listed source/test files; delete `scripts/bench_gui.py`, `tests/test_idle_scheduling.py`, and this entry. Reinstall/restart the previous package to restore running processes. No on-disk intent, hardware, service, or clock state needs migration.
- **verify:** Baseline cProfile of the broken tray: 6,286 `_apply_snapshot` calls in 3.001s, approximately 99% CPU, and 14,302 context switches in 3s. Fixed private-Xvfb benchmark: 3 samples in 6.001s (30/min), 0.809% CPU, 53 context switches, 1 unique menu across 200 refreshes (22.114ms), 12.0 animation fps with 73 actual renders. A safety run with `DISPLAY=:0` still created its own private display and completed without hardware access. Focused regression suite: 46 passed. Full gate: 356 headless passed + 2 skipped, 29 GUI passed, 21 analysis passed, notebook/flake8/imports/single-EC-path/shell checks passed; mypy unavailable.
- **side_effects:** Visible decorative fan rotation is now 12fps. Menu status text updates in place. Background GUI workers are daemon threads and stop accepting work at shutdown. No fan intent, EC write path, thermal policy, timer cadence, consent behavior, or tray backend selection changed. Running GUI processes must restart to pick up the fix.

## CHG-033 — the Thermal tab becomes a real control surface for the thermal guard

- **scope:** `project` · **status:** `applied` · **kind:** `package` · **date:** 2026-11-27
- **subject:** `feat(gui): thermal tab shows live guard state, levels, throttling counters, event log, and working start/restore/undo controls`
- **how:**
  - New module `fan_control/gui/thermal_page.py` builds the Thermal tab once and renders one `ThermalView` per sample. The tab now shows: guard level/package/GPU temps, the action applied (with a red "WRITE FAILED" when a sysfs write failed), the cooldown hold countdown, the kernel throttle counters, the level ladder with the thresholds actually in force, every clock surface (current vs stock, owner), the event-log tail, and inline feedback for the last control action.
  - Controls: Start/Stop the guard service (follows the service's own enabled/disabled state), Restore full clocks, Undo last clock change, and manual turbo / max-perf / power-profile Set buttons. A manual control the guard would overwrite every sample (turbo / max-perf while running) is disabled with the reason in its tooltip instead of failing silently.
  - `fan_control/thermal_guard.py`: `ThermalGuard.snapshot()` now also writes the thresholds in force (`"thresholds": asdict(self.th)`) so the panel describes the policy the unit actually runs, falling back to `Thresholds()` defaults when absent.
  - `fan_control/gui/surface.py`: `_thermal_page()` returns `ThermalPage.build()`. The sampler reads `read_view()` off the main loop (guard state every 2 s tick; surfaces/history/log on the 15 s clock, re-read after any control action), `_apply_snapshot` renders into the tab, and every action's result is written inline — no blocking `Gtk.MessageDialog.run()`, since that would freeze a surface that keeps sampling.
  - Tests: `tests/test_thermal_panel.py` (headless, 28 tests on `read_view`/`tail_lines`/`level_rows`/thresholds) and `tests/test_gui_thermal.py` (GUI, private Xvfb, 25 tests on wiring/effect, asserting behaviour not pixels).
- **reverse:** revert `thermal_page.py`, `thermal_guard.py`, `surface.py`, and delete the two new test files plus this entry. The tray falls back to no Thermal tab rendering (the old thin label/button were removed). No migration of intent/hardware/service state.
- **verify:** `.venv-gui/bin/pytest packages/fan-control/tests/test_thermal_panel.py packages/fan-control/tests/test_gui_thermal.py packages/fan-control/tests/test_gui_surface.py` → 88 passed; full `./scripts/check.sh --quick` → all 7 gates green (386 headless + 2 skipped, 55 GUI, 21 analysis, notebook, flake8, imports, single EC write path).
- **side_effects:** Reads `/var/log/fan-control/thermal-guard.log` (mode 644, world-readable) from the end (~16 KB / ~40 lines) on the slow clock — never writes it. Style classes (`thermal-*`) live in `gui/css.py` but the tray window does not load that CSS today, so they are cosmetic only. Existing tray users see the same tab title; opening the window now shows the control surface instead of a single label and button. The guard daemon itself is unchanged.
