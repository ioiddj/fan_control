# Contributing / Developer Guide

Practical notes for working on the `fan-control` monorepo.

## Layout

- `packages/fan-control` — CLI, hardware/EC, intent state, TUI, GTK surfaces (`fan_control`)
- `packages/fanviz` — fan visualization widget library (`fanviz`)
- `packages/fanlab` — analysis/study stack and notebook (`fanlab`)
- `packages/data-collect` — thermal/perf collector (`data_collect`)
- `scripts/` — entry wrappers, installer, build/check helpers
- `tests/` — repo-level tests (installer contract, git mirror)
- `CHANGES.md` / `ISSUES.md` — project logs (schema-versioned)

## Dev environment

The repo uses **split venvs** for a real reason:

- `.venv-gui` is created with `--system-site-packages` because PyGObject/XApp/cairo come from apt (system GTK). It runs `fan-control`, `fanviz`, and `data-collect` tests/dev flows.
- `.venv-sci` is separate because the system scipy is numpy-1.x-compiled and cannot coexist with numpy 2.x; it runs `fanlab`.

Bootstrap both:

```bash
bash scripts/dev-setup.sh
# or
make dev-setup
```

## Common tasks

```bash
make help
make test            # headless tests in .venv-gui
make test-gui        # GUI tests under private Xvfb (never touches live display)
make test-fanlab     # fanlab tests in .venv-sci
make lint            # flake8 (TOOLS_VENV or system flake8)
make typecheck       # mypy (best-effort dev check)
make check-quick     # ./scripts/check.sh --quick
make check           # full gate (run before commit)
```

Run from source:

```bash
make run-gui
make run-tui
make fanctl ARGS='status --json'
PYTHONPATH=packages/fan-control .venv-gui/bin/python -m fan_control.ctl triage
```

## Testing notes

- GUI tests run on a **private Xvfb** display and must never touch the live session. Do not verify GUI behavior by driving the real desktop; assert behavior in tests.
- Fixtures inject fake samplers/temp intent/lock paths; tests must not reach real hardware/EC.
- Targeted runs: `env -u DISPLAY .venv-gui/bin/python -m pytest packages/fan-control/tests/test_intent.py -q`

## Debugging / instrumentation

- `FAN_CONTROL_DEBUG=1` enables verbose debug logging for fan-control modules that use the debug helper (stderr). `fanctl --debug ...` also enables it for CLI runs.
- `fanctl` logs to `FANCTL_LOG` or `~/.config/fan_control/logs/fanctl.log`.

## VCS and commit workflow

- Primary VCS is **Fossil** (`fan_control.fossil`). Use path-limited commits after green gates:
  - `./scripts/check.sh --quick` (or `./scripts/check.sh`)
  - `fossil commit -m "..." -- path/to/file ...`
- Open checkout with `fossil open --force` (not `--empty`).
- Keep `.git` out of the Fossil checkout; git mirror/worktrees live elsewhere.

## Safety

This machine has a **shared EC cooling register** (Dell/Alienware m15 R2). CPU fan off while another fan must stay on is unsafe and refused by policy. Preserve intent/SSOT behavior and validate against safety semantics, not just assumed savings.
