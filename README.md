# fan_control — Alienware m15 R2 fan control

Single project, not a monorepo. One Python package (`fan-control`) owns the
headless CLI, hardware/EC primitives, GUI/TUI and shared state. The scientific
study (`analysis/`, `.venv-sci`) is a separate stack using the same repository,
but it is not a separate published package.

`fanviz/` is an intentionally excluded sibling (`docs/spec` notes this); it has
its own `pyproject.toml` and is git/fossil-ignored. Runtime data and build
artifacts are not part of the project source.

## Core safety rule

This machine has one shared cooling register behind both fans. It cannot
express “left (CPU) off + right (GPU) max.” Any attempt to command fan 1 off is
refused (`fanctl` exits 3). The supported target is the
**Broken GPU Fan** profile: CPU fan maximum, GPU fan held at its EC floor
(~500 RPM). See `HARDWARE_NOTES.md`.

## Directory map

| Path | Role |
|---|---|
| `fan_control/` | Python package: CLI, hardware/EC, intent state, TUI, GTK surfaces |
| `scripts/` | Executables + zero-install wrappers (`fanctl`, enforcer unit, helpers) |
| `tests/` | Unit and CLI contract tests |
| `docs/` | Manual, specs and research notes |
| `analysis/` | Importable science stack + executed notebook |
| `data_collect/` | Consent-gated thermal/perf collector and its Cinnamon applet |
| `assets/` | Desktop entry, icons, Cinnamon applet, screenshots |
| `data/` | Runtime/collected data (mostly ignored/extras) |
| `build/`, `dist/` | Local packaging artifacts (not source) |
| `fanviz/` | Ignored sibling project, not part of this repo |

## Common commands

```bash
./scripts/check.sh            # whole gate (tests, lint, imports, types, shell)
./scripts/check.sh --quick    # faster gates only
.venv-gui/bin/pytest tests/ -q -m "not gui"
fanctl triage
fanctl status --json
fanctl safety --profile "Broken GPU Fan"
fanctl apply --profile "Broken GPU Fan" --execute
```

## Version control

- Primary VCS: Fossil (`fan_control.fossil`).
- Read-only mirror for git users: `scripts/git-mirror.sh`, producing a clone at
  `/home/user/fan_control.git`.
- Treat mirrors/worktrees outside this checkout as the git entry point; do not
  create `.git` inside the Fossil checkout.
