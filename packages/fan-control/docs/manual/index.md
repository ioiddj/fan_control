# Fan Control — Manual

Offline manual for the fan control tray icon and control window.
Everything here works with no network access.

Machine-specific: written for the **Alienware m15 R2** (`dell_smm_hwmon`).
Fan 1 is the CPU fan, fan 3 is the GPU fan.

---

## 1. The one thing to understand first

**A grinding fan does no cooling.** When the bearing catches, the blade stops
moving air. The fan is spinning but pushing nothing, so heat has nowhere to go.
Grinding is a thermal emergency, not a noise complaint.

This machine's GPU fan (fan 3) has a worn sleeve bearing. It grinds at high
speed, and it contributes nothing useful even when it runs smoothly. **Holding
it off is the correct setting for this machine** — it stops the grinding and it
does not cost you CPU cooling.

**Holding the GPU fan off forces the CPU fan to Full.** That is a safety rule,
not a quirk: the CPU then relies on its own fan alone, so the CPU fan is not
allowed to be anything less than maximum. This is why the CPU fan has no *Off*
button. It is a real hardware state, but the safety policy refuses CPU-off
unconditionally, so the panel does not offer you a control that can only fail.

---

## 2. The four states, and what they actually do

The fan does **not** have 256 speeds. It has four states. Every number below was
measured on this machine, not taken from a datasheet.

| State | CPU fan | GPU fan | Settles in |
|---|---|---|---|
| **Off** | *(not offered — unsafe)* | ~500–700 rpm (EC floor) | ~6 s |
| **Low** | ~4200–4400 rpm | ~4200–4400 rpm | ~6 s |
| **Full** | ~7100–7400 rpm | ~7100–7400 rpm | ~7 s |
| **Auto** | EC decides | EC decides | — |

Two consequences worth internalising:

- **"Off" never means 0 rpm.** The embedded controller owns the final drive, so
  software zero is not reachable. The floor is roughly 500–700 rpm. A panel
  showing 0 % on a fan that is at 700 rpm is lying to you.
- **Changes are not instant.** A fan takes 5–7 seconds to reach its new speed.
  The panel shows *(settling)* for that period rather than snapping the readout
  to a speed the fan has not reached yet.

### Why there is no 0–100 % slider

The raw PWM register on this EC does not control the fan. Writing any duty from
1 to 254 leaves the fan at full speed — measured 7300 rpm at duty 255, 128 and 1
alike. The fan is actually driven by a separate discrete *cooling level*, which
is what the daemon sets. A slider would have moved, displayed a duty, and
changed nothing at all.

---

## 3. The tray icon

Click the tray icon to open the control window. Right-click for the quick menu,
which is enough for day-to-day use without opening anything:

- **CPU fan** — Low / Full / Auto, with a tick on the current state
- **GPU fan** — held off, or auto
- **Profiles** — one-click presets
- **Control Panel…** — opens the window
- **Show temperature on panel** — checked toggle; shows/hides package temperature next to the tray icon
- **Help / Manual…** — opens this document
- **Quit** — closes the tray and window

The tray icon can optionally show the current package temperature on the
panel/taskbar (default: on), the same way a panel temperature applet does. When
temperature is unavailable it shows `--°C` (or `--°F`).

The first line of the menu is a live status: both fan speeds, the package
temperature, and whether the system is actually being held. If it says
**NOT HELD**, the background service is not running and your setting is not being
enforced — see section 6.

The display toggle is persisted in `~/.config/fan_control/ui.json` as
`tray_show_temperature` (`true`/`false`). `tray_temperature_unit` (`"c"` or
`"f"`) controls the tray label unit.

### Keyboard shortcuts

Valid while the control window has focus:

| Key | Action |
|---|---|
| `1` | CPU fan → Low |
| `2` | CPU fan → Full |
| `3` | CPU fan → Auto |
| `g` | Toggle the GPU fan between held-off and auto |
| `r` | Refresh now |
| `h` | Open this manual |
| `q` | Quit |

---

## 4. The control window

Four tabs.

**Fans** — one card per fan: current speed, the state it is in, the measured
speed range to expect for that state, and buttons for each state that fan can
actually be commanded to. The active state is highlighted, so you can see what
you already chose:

![Fans tab, with the active states highlighted](img/fans-active.png)

Here the CPU fan is at **Full** (7200 rpm) and the GPU fan is **Off** (700 rpm,
its EC floor).

**Thermal** — the state of the thermal guard: current throttle level, package
and GPU temperature, the clock limits it has applied, and a button to restore
full clocks immediately. The guard is a separate service and keeps working when
this window is closed.

![Thermal tab, guard at level 1 with turbo disabled](img/thermal-tab.png)

This capture shows the guard actively throttling — level 1, turbo off, CPU
capped at 85% — because the package had reached 94 °C under load. That is the
guard doing its job, and it is why the readout is here rather than hidden in a
log.

**Sensors** — every temperature sensor the kernel exposes, sorted by name. This
includes CPU cores and package, the Dell SMM board sensors, GPU, memory, Wi-Fi,
NVMe and the PCH. Only sensors that actually report a value are listed.

**Help** — the path to this manual and a button to open it.

---

## 5. Closing the window does not stop the fans

This is deliberate and it is the most important behaviour to understand.

Closing the window — or choosing **Quit** — stops the *interface*. It does not
stop cooling and it does not discard your settings. Your choice is written to
disk, and a background service keeps enforcing it for as long as the machine is
on.

The reason: a stopped interface must never mean stopped fans. If closing a panel
could leave the CPU uncooled, the panel would be a hazard rather than a tool.

---

## 6. When something is wrong

**The status line says NOT HELD.** The enforcement service is not running, so
your setting is not being applied. Check it:

```bash
systemctl status fan-enforcer.service
sudo systemctl restart fan-enforcer.service
```

**The tray icon is gone.** It starts with your session. Restart it:

```bash
fan-control-gui --panel
```

**Settings are not sticking.** There is exactly one source of truth:

```bash
cat /etc/fan-control/desired.json
```

If that file does not match what the panel shows, the panel is lying or the
service is reading something else. `fanctl triage` will say so.

**A one-shot health check, any time:**

```bash
fanctl triage          # exit 0 healthy, 3 refused, 4 unhealthy
fanctl status --json   # read-only snapshot
fanctl hold --seconds 12
```

Note that `fanctl hold` currently reports a false failure on a healthy
machine, because it trusts the PWM register that does not reflect reality on
this hardware. Trust the RPM figures.

**Hand everything back to the BIOS:**

```bash
fanctl auto all --execute
sudo systemctl stop fan-enforcer.service
```

---

## 7. Reference

| Path | What it is |
|---|---|
| `/etc/fan-control/desired.json` | The one source of truth for desired fan state |
| `fan-enforcer.service` | The service that holds the hardware to that file |
| `/usr/local/lib/fan-control/fan_enforcer.py` | The running copy of the enforcer |
| `fanctl` | Headless control, for scripts and for when there is no display |

Anything you change through the tray, the window, or `fanctl apply` lands in that
one file. If you ever find yourself editing it by hand, something has gone wrong
upstream — prefer changing it through a tool so the safety rules still apply.
