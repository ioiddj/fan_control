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

## Backlog / parked

| id | note |
|----|------|
| — | fanviz remains a separate untracked sibling until promoted into this repo |
