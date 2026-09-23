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
