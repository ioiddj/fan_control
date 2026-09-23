# AGENTS.md — fan_control

Dell/Alienware m15 R2 fan control: TUI + GTK GUI + headless **fanctl**.
**VCS:** fossil (`fan_control.fossil` in repo root). Green work = path-limited
fossil commit in-session (see global AGENTS “Version control”).

## Layout

| Path | Role |
|------|------|
| `fan_control/ctl.py` | headless fanctl core (≤1000 lines, GNU-style CLI) |
| `scripts/fanctl` | zero-install bootstrap → `fan_control.ctl:main` |
| `scripts/fan_enforcer.py` | root enforcer (systemd `fan-enforcer.service`) |
| `scripts/fan_{daemon,adaptive}.py` | older / circuit-breaker helpers |
| `tests/` | pytest (unit + CLI contract) |
| `HARDWARE_NOTES.md` | shared-PWM quirks + emergency workflow |
| `fanviz/` | **ignored sibling** — own pyproject, not in this repo |

## Fanctl (agent + human)

```bash
fanctl triage              # exit 0 healthy · 3 safety-refused · 4 unhealthy
fanctl status --json
fanctl safety --profile "Broken GPU Fan"   # never writes
fanctl apply  --profile "Broken GPU Fan"   # dry-run; --execute to write
fanctl hold --seconds 12 --interval 1.5
fanctl enforcer status|once|restart
```

- **Dry-run default** for all mutations; `--execute` required.
- **Shared PWM:** duty = max(on fans); never write 0 unless all off;
  GPU-off intent holds CPU duty when shared ≥255.
- Safety refuses CPU fan off (exit 3). Logs: `FANCTL_LOG` or
  `~/.config/fan_control/logs/fanctl.log`.

## Gates before fossil commit

```bash
.venv/bin/pytest tests/ -q
# linters live in verizon-router venv (fan_control has no flake8/mypy):
/home/user/workspace/verizon-router/.venv/bin/flake8 fan_control/ctl.py scripts/fanctl tests/test_ctl.py --max-line-length=120
/home/user/workspace/verizon-router/.venv/bin/mypy fan_control/ctl.py --ignore-missing-imports
# runtime: fanctl triage → HEALTHY (or document why not)
fossil commit -m "subject" -- path/to/file ...
```

**Fossil footgun:** open with `fossil open --force`, **never** `--empty`
(unlinked checkout → commit fails with “open branch named trunk already exists”).

## Ignore (`.fossil-settings/ignore-glob`)

`.venv/` `build/` `dist/` `*.egg-info/` `fanviz/` caches `*.fossil`
`.fslckout` `.env*` `*.enc` `*.key` `*.pem` `nuitka-crash-report.xml`

## Project logs

- `./CHANGES.md` — schema `changes/v1` (project scope only)
- `./ISSUES.md` — schema `issues/v2`
- Host copies (`~/CHANGES.md`, `~/ISSUES.md`) stay host-only.
