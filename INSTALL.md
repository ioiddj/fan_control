# Install: fan-control

Fan Control for the Alienware m15 R2. The control package installs the shared
EC-safe cooldown profile, `fanctl`, the GTK control surface, and the TUI.

## Debian / Ubuntu package

```bash
sudo apt update
sudo apt install ./dist/fan-control_0.1.0_all.deb
```

The package's post-install script:

- creates a TUI virtual environment and installs the Python wheel
- copies the enforcer to `/usr/local/lib/fan-control/`
- installs and enables `fan-enforcer.service`
- installs the scoped `dell_smm` udev rule
- writes `/etc/fan-control/desired.json`
- places autostart entries for the tray/control window where possible

After install:

```bash
fanctl triage                    # also available as `fan` and `fan-control`
fanctl status --json
sudo fanctl apply --profile "Broken GPU Fan" --execute
fan-control-gui --panel          # GTK tray + control window
fan-control-tui                  # Textual TUI
```

## Safety note

This machine has one shared cooling register behind both fans. It cannot express
"left (CPU) fan off + right (GPU) fan max". The supported safe posture is
"Broken GPU Fan": CPU fan at full speed with the GPU fan held at its EC floor
(~500 rpm). Any command that asks to turn the CPU fan off is refused, including
through `fanctl` where it exits with status 3.

## Virtualenv development path

```bash
python3 -m venv --system-site-packages .venv-gui
.venv-gui/bin/pip install -e "packages/fan-control[dev]" pytest-asyncio
.venv-gui/bin/pytest packages/fan-control/tests -q -m "not gui"
```

## Verify the installation

```bash
fanctl triage
sudo scripts/install.sh --health
```

`fanctl triage` exits 0 for healthy, 3 when a safety rule blocks a requested
posture, and 4 when there is an unhealthy reading.
