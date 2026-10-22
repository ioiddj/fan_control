# fan_control — Alienware m15 R2 fan control

A monorepo. Four projects share one repository, one `uv.lock` and one gate:

| Member | Distribution | Import | Role |
|---|---|---|---|
| `packages/fan-control` | `fan-control` | `fan_control` | headless CLI, hardware/EC, intent state, TUI, GTK surfaces |
| `packages/fanviz` | `fanviz` | `fanviz` | standalone fan-visualisation component library (GTK3/Cairo) |
| `packages/fanlab` | `fanlab` | `fanlab` | the study stack: dataset loading, cleaning, bearing-defect features |
| `packages/data-collect` | `fan-control-data-collect` | `data_collect` | consent-gated thermal/perf collector and its Cinnamon applet |

The venvs stay split, because the split is measured, not stylistic: the GUI
stack needs apt PyGObject (`--system-site-packages`), and the study stack needs
`numpy<2`, which the system scipy cannot coexist with. The workspace declares
the members and pins their versions; the environments that run them stay
separate. See `packages/fanlab/README.md`.

Runtime data and build artifacts are not part of the project source.

## Core safety rule

This machine has one shared cooling register behind both fans. It cannot
express “left (CPU) off + right (GPU) max.” Any attempt to command fan 1 off is
refused (`fanctl` exits 3). The supported target is the
**Broken GPU Fan** profile: CPU fan maximum, GPU fan held at its EC floor
(~500 RPM). See `HARDWARE_NOTES.md`.

## Directory map

| Path | Role |
|---|---|
| `packages/` | The four member projects (source, tests and assets for each) |
| `scripts/` | Executables + zero-install wrappers (`fanctl`, enforcer unit, helpers) |
| `tests/` | Repo-level tests: the installer contract and the git mirror |
| `docs/` | Manual, specs and research notes |
| `data/` | Runtime/collected data (mostly ignored/extras) |
| `build/`, `dist/` | Local packaging artifacts (not source) |

## Common commands

```bash
./scripts/check.sh            # whole gate (tests, lint, imports, types, shell)
./scripts/check.sh --quick    # faster gates only
.venv-gui/bin/pytest packages/fan-control/tests -q -m "not gui"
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
.venv-gui/bin/pip install -e "packages/fan-control[dev]" pytest-asyncio
.venv-gui/bin/pytest packages/fan-control/tests -q
.venv-gui/bin/python -m build packages/fan-control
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
