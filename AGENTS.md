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

**One command runs everything:**

```bash
./scripts/check.sh            # pytest, flake8 (whole package), import check,
                              # mypy (headless core), shellcheck + bash -n
./scripts/check.sh --quick    # skip the slow gates
```

The gate is `scripts/check.sh` because the old list named specific files, and
37 findings accumulated in everything it did not mention — including a
`NameError` in a shipped entry point that only fired at startup. It lints the
whole package every time.

Requirements: pytest in `.venv`; flake8/mypy in the sibling
`verizon-router/.venv` (override with `TOOLS_VENV=`); `python3-cairo` for the
GUI charts. The import check runs each module under the system interpreter
(the GUI needs PyGObject from apt) and retries failures in `.venv` (the TUI
needs the pip deps) — so the two interpreters are a documented split, not an
accident.

```bash
fossil commit -m "subject" -- path/to/file ...
```

**Two interpreters, on purpose:** the tray/control window runs on the system
`python3` (PyGObject, XApp and cairo are apt packages, not pip). The TUI runs
from `.venv` (textual, pyfiglet). Do not add a pip-only import to `fan_control/gui/`
or a system-only import to `fan_control/app.py`.

**Fossil footgun:** open with `fossil open --force`, **never** `--empty`
(unlinked checkout → commit fails with “open branch named trunk already exists”).

## Ignore (`.fossil-settings/ignore-glob`)

`.venv/` `build/` `dist/` `*.egg-info/` `fanviz/` caches `*.fossil`
`.fslckout` `.env*` `*.enc` `*.key` `*.pem` `nuitka-crash-report.xml`

## Project logs

- `./CHANGES.md` — schema `changes/v1` (project scope only)
- `./ISSUES.md` — schema `issues/v2`
- Host copies (`~/CHANGES.md`, `~/ISSUES.md`) stay host-only.
