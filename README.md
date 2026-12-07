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

- **Primary VCS: Git**, `master` is the working branch. Commit here with
  `git add` / `git commit`; the full fossil history was replayed into git with
  `Fossil-Origin:` trailers, and the pre-migration git history is preserved on
  `pre-fossil-migration/*` branches.
- **Fossil is preserved, rollback-only**: `fan_control.fossil` and `.fslckout`
  remain in the checkout, and `fossil status`/`fossil timeline` still read the
  old history. Do **not** commit to fossil — doing so would split history again.
- `scripts/git-mirror.sh` is a legacy fossil-export helper kept for rollback
  scenarios; it is not part of the normal workflow.
- Rollback artifacts (home folder): the pre-migration source tarball, the old
  git-history bundle, and the preserved `fan-control-pre-migration/` directory.

### Venv caveat (post-migration)

The three virtualenvs in this checkout (`.venv`, `.venv-gui`, `.venv-sci`) are
**self-contained local directories**. Immediately after the migration they were
symlinks into `fan-control-pre-migration/`; they were materialized as real
copies so the checkout no longer depends on that directory. If you ever see them
as symlinks again, recreate them (`scripts/dev-setup.sh`) rather than relying on
the preserved copy, which may be removed during cleanup.

## Install from the built Debian package

```bash
sudo apt update
sudo apt install ./dist/fan-control_0.1.0_all.deb
```

`scripts/install.sh` installs the headless CLI on PATH under **three names** —
`fanctl` (canonical), `fan` (short) and `fan-control` (friendly) — all pointing
at `scripts/fanctl`. The GUI has its own name, `fan-control-gui`, so a CLI alias
never shadows the tray launcher. The same installer adds a **start-menu entry**
(`~/.local/share/applications/fan-control.desktop`) and a **Desktop shortcut**
(`~/Desktop/fan-control.desktop`), both from the single
`packages/fan-control/assets/fan-control.desktop` asset; `scripts/uninstall.sh`
removes everything. The shortcut's `Exec` is the absolute GUI launcher path, so
it works even when a GUI session's `PATH` lacks `/usr/local/bin`.

```bash
fan triage                       # same as `fanctl triage` and `fan-control triage`
fan-control status --json
fan-control-gui --panel          # GTK tray + control window
```

First use:

```bash
fan triage                              # or fanctl / fan-control
fan status --json
fan safety --profile "Broken GPU Fan"
sudo fan apply --profile "Broken GPU Fan" --execute
fanctl enforcer status
fan-control-gui --panel
fan-control-tui
```

## Safe working examples

```bash
# Inspect without touching hardware
fanctl triage --json
fanctl status --json
fanctl safety --profile "Broken GPU Fan"
fanctl safety --fans '{"1":255,"3":0}'

# Apply the supported low-noise posture (CPU full, GPU fan at EC floor)
sudo fanctl apply --profile "Broken GPU Fan" --execute

# Emergency full cooling for a hot machine
sudo fanctl max all --execute
fanctl hold --seconds 12 --interval 1.5

# Return control to the BIOS
sudo fanctl auto all --execute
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
fan-control-gui --panel  # GTK tray/panel with discrete-state sliders and profile CRUD
fan-control-tui         # Textual TUI
fanctl profiles --json

# Tray icon can optionally show package temperature on the panel.
# Toggle: right-click tray > "Show temperature on panel" (default: on).
# Persisted in ~/.config/fan_control/ui.json: tray_show_temperature (bool),
# tray_temperature_unit ("c" or "f").
```

The sliders are state sliders, not PWM sliders.  The hardware only honours
Off, Low, Full and Auto, so a 0-255 dial would move and change nothing.

## Host installation state (2026-11-17)

The system-wide install of this project was removed from this machine: services,
udev/D-Bus/sudoers files, launchers and autostart entries are gone. The source
checkout, tests, data and documentation are preserved, so the virtualenv
workflows above still work. See `CHANGES.md` CHG-021 for the exact host changes,
why they were made, and how to reverse them.
