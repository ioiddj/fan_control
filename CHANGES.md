# CHANGES.md — fan_control (project)

**Format version:** `changes/v1`  
**Scope:** `project` only — host changes go to `~/CHANGES.md`.  
**Machine parse:** `node --experimental-strip-types ~/.config/opencode/scripts/md-logs.ts changes` (host tool; project entries are not auto-audited with host).  
**VCS:** fossil `fan_control.fossil` — commit path-limited after green gates.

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
- **reverse:** remove `fan_control/sample.py`, `scripts/fan-sample`, `scripts/fan-gpu-{off,on}`, desktop/autostart entries; `git checkout` prior `ctl.py`/`tray.py`/`enforcer.py`; `systemctl disable --now fan-enforcer.service`.
- **verify:** `.venv/bin/pytest tests/` 57 passed; flake8+mypy on touched files exit 0; shellcheck helpers exit 0; live `fanctl triage` safety/shared/desired/enforcer OK (temp fail only — see A/B); `fan-sample --json` returns rows; tray+slider PIDs alive; A/B CSV `data/exp_20260923_ab.csv`.
- **side_effects:** Tray/slider autostart two processes. `fan-sample` reads sensors (no writes). Triage still fails `temp` when package ≥95°C (real under load ~3.5). Sole holder remains `fan-enforcer.service`.

---

## CHG-003 — Experiment baselines (GPU-off vs both-max)

- **scope:** `project` · **status:** `applied` · **kind:** `docs` · **date:** 2026-09-23
- **subject:** `data(fan_control): tabular A/B baselines for thermal attribution`
- **how:** `fan-sample --label … --out data/exp_20260923_{gpuoff,ab}.csv --loop 10-15 --interval 1`.
- **reverse:** delete `data/exp_20260923_*.csv`.
- **verify:** CSV headers stable; medians: both_max pkg=99.5 load=3.91; gpu_off pkg=100 load=3.68 → heat tracks load not fan mode.
- **side_effects:** None (read-only sampling). Insight: GPU-off hold is thermally neutral vs both-max at comparable load; package 100°C is workload-driven (opencode load1≈3.2–3.9).

---

## CHG-002 — GPU-off hold + tray control surface + fan-sample

- **scope:** `project` · **status:** `applied` · **kind:** `script` · **date:** 2026-09-23
- **subject:** `feat(fan_control): enforcer GPU-off hold; XApp tray/slider; RPM-aware triage; fan-sample CSV`
- **how:**
  - `scripts/fan_enforcer.py`: user intent `~/.config/fan_control/desired.json` wins; root-safe `_user_state_file()`; on-then-off write order (fan1 last among on).
  - `scripts/fan-gpu-off` / `fan-gpu-on` (+ `~/.local/bin`): write intent, `enforcer --once`, ensure `fan-enforcer.service` sole holder; `timeout` on sudo/systemctl.
  - `fan_control/ctl.py` triage: RPM ground truth when shared PWM reads 0; desired-off accepts EC floor ≤1500 rpm; safety maps spinning CPU → on.
  - `fan_control/sample.py` + `scripts/fan-sample`: CSV/JSONL sampler (`ts,pkg_c,rpm*,pwm*,lvl*,load1`).
  - Tray (`fan_control/gui.tray`) menu: GPU Fan OFF/ON hold; desktop + autostart entries; system Python (gi).
  - Slider tray autostart: presets including CPU Max/GPU Off.
  - Tests rewritten for on-then-off + RPM-aware triage; data/experiments CSV under `data/`.
- **reverse:** stop tray/slider autostart; `systemctl disable --now fan-enforcer.service`; restore `desired.json` both-max; remove `scripts/fan-gpu-*`, `fan_control/sample.py`, desktop entries.
- **verify:** `.venv/bin/pytest tests/` **57 passed**; flake8/mypy on touched files **0**; `shellcheck` on helpers **0**; live `fanctl triage` → safety/shared/desired/enforcer **OK** (temp fail under load ~3.3 is environmental — A/B both_max pkg_med 99.5 vs gpu_off 100 at similar load); hold sample: rpm1 med 7400, rpm3 0–600 floor, n=15.
- **side_effects:** Sole holder must remain fan-enforcer (not fan_daemon). Shared PWM register often reads 0 for both fans while fan1 spins — use RPM/`fan-sample`, not pwm, for health. Package ≥95°C under multi-opencode load with **either** profile.

---

## CHG-003 — experiment CSV artifacts

- **scope:** `project` · **status:** `applied` · **kind:** `docs` · **date:** 2026-09-23
- **subject:** `data(fan_control): baseline + A/B sample CSVs (gpu_off vs both_max)`
- **how:** `scripts/fan-sample --label … --out data/exp_20260923_*.csv --loop 15 --interval 1`.
- **reverse:** `rm data/exp_20260923_*.csv`.
- **verify:** CSV headers stable; summary shows rpm1/rpm3/pkg/load medians per label.
- **side_effects:** None (read-only measurements appended under repo `data/`).
