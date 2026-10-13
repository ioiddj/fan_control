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

## Install from the built Debian package

```bash
sudo apt update
sudo apt install ./dist/fan-control_0.1.0_all.deb
```

First use:

```bash
fan-ctl triage
fan-ctl status --json
fan-ctl safety --profile "Broken GPU Fan"
sudo fan-ctl apply --profile "Broken GPU Fan" --execute
fan-ctl enforcer status
fan-control --panel
fan-control-tui
```

## Safe working examples

```bash
# Inspect without touching hardware
fan-ctl triage --json
fan-ctl status --json
fan-ctl safety --profile "Broken GPU Fan"
fan-ctl safety --fans '{"1":255,"3":0}'

# Apply the supported low-noise posture (CPU full, GPU fan at EC floor)
sudo fan-ctl apply --profile "Broken GPU Fan" --execute

# Emergency full cooling for a hot machine
sudo fan-ctl max all --execute
fan-ctl hold --seconds 12 --interval 1.5

# Return control to the BIOS
sudo fan-ctl auto all --execute
sudo systemctl stop fan-enforcer.service
```

## Build from source

```bash
.venv-gui/bin/pip install -e ".[dev]" pytest-asyncio
.venv-gui/bin/pytest tests/ -q
.venv-gui/bin/python -m build
sudo scripts/install.sh --dry-run
sudo scripts/install.sh
```

See `INSTALL.md` for a short installer-first version.

## Profile and slider examples

```bash
# Save the posture currently on disk as a named profile
fanctl profile create "Night" --from-current --description "Current safe posture"
# Repoint an existing profile at a new fan posture
fanctl profile update "Night" --cpu-state full --gpu-state off
fanctl profile rename "Night" "Night Safe"
fanctl profile duplicate "Night Safe" "Night Backup"
fanctl profile delete "Night Backup"

# Control surfaces
fan-control --panel      # GTK panel with discrete-state sliders and profile CRUD
fan-control-tui         # Textual TUI
fanctl profiles --json
```

The sliders are state sliders, not PWM sliders.  The hardware only honours
Off, Low, Full and Auto, so a 0-255 dial would move and change nothing.
