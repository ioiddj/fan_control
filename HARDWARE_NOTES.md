# Hardware Notes — Alienware m15 R2

## Fan Layout
- **fan1** = "Processor Fan" = LEFT fan = CPU heatsink
- **fan3** = "Video Fan" = RIGHT fan = GPU heatsink

## CRITICAL: Grinding Fan Behavior

**A grinding fan does ZERO cooling.** When the bearing catches and grinds, the fan
blade is not moving air. It's spinning but producing no airflow. This means:

- Grinding = immediate thermal danger (CPU heat has nowhere to go)
- Slow ramp-down during grinding is WRONG — temps keep rising while fan is useless
- Correct response: STOP the fan immediately, let bearing settle, then slow restart

### Circuit Breaker Pattern
1. Detect grinding (high RPM variance, RPM/PWM mismatch)
2. **STOP fan immediately** (not ramp — STOP)
3. Throttle CPU to protect from heat while fan is off
4. Wait for bearing to settle (~3s)
5. Cooldown period (progressive: 10s → 30s → 60s → 120s)
6. Slow restart (PWM 10 → 255 in steps of 5, every 2s)
7. If grinding returns at any point → back to step 2 with longer backoff

## Tested Configurations

### GOOD: CPU max, GPU off
```bash
sudo python3 scripts/fan_daemon.py --cpu-max --gpu-off
# or: fanctl apply --profile "Broken GPU Fan" --execute
# tray: "GPU Fan OFF (hold)"
```
- fan1 (CPU/LEFT): ~7200–7400 rpm, package 80–91°C under load
- fan3 (GPU/RIGHT): ~500 rpm EC floor (pwm reads 0) — grinding fan held off
- **Write order matters:** on-fans first, off-fans last (same as fan_daemon).
- fan-enforcer must be the sole holder (do not also run fan_daemon).
- User intent file: `~/.config/fan_control/desired.json` (enforcer loads it first).

### BAD: CPU off, GPU max
```bash
sudo python3 scripts/fan_daemon.py --cpu-off --gpu-max
```
- fan1 (CPU/LEFT): turns off — CPU overheats
- fan3 (GPU/RIGHT): grinds on max — makes noise, doesn't help CPU
- **DO NOT USE**

## EC Quirks
- Dell EC periodically reverts fans to auto mode — daemon re-applies every 1.5s
- EC floor for fan3 off: ~500 rpm (never absolute zero in software)
- PWM duty register is shared-looking, but **order sticks**: write on-fans
  first (fan1 last), then off-fans (pwm=0 + cooling level 0)
- Discrete levels (via cooling device) are more reliable than raw PWM
- `dell_smm_hwmon force=1` required to load module
- Sudden PWM changes can trigger bearing catch — all transitions must be smooth
- **One holder only:** fan-enforcer *or* fan_daemon — never both (they fight)

## Available Tools

### fan_daemon.py — Simple fan speed enforcement
```bash
sudo python3 scripts/fan_daemon.py --cpu-max --gpu-off   # good config
sudo python3 scripts/fan_daemon.py --status               # check state
sudo python3 scripts/fan_daemon.py --auto                 # stop, restore BIOS
```

### fan_adaptive.py — Circuit breaker with grinding detection
```bash
sudo python3 scripts/fan_adaptive.py --fan 1 --target-pwm 255
sudo python3 scripts/fan_adaptive.py --status
sudo python3 scripts/fan_adaptive.py --stop
```

### fanctl — Emergency triage + headless control CLI (agents + humans)
```bash
# One-shot health check (exit 0 healthy, 4 unhealthy, 3 safety-refused)
fanctl triage
fanctl triage --json

# Read-only snapshot (fans, package temp, enforcer, desired.json)
fanctl status --json

# Safety-check before any write (shared-PWM plan, no hardware touch)
fanctl safety --profile "Broken GPU Fan"
fanctl safety --fans '{"1":255,"3":0}' --json
fanctl safety --fans '{"1":0,"3":255}'   # exit 3 (CPU off refused)

# Apply is dry-run by default; --execute writes
fanctl apply --profile "Broken GPU Fan"
fanctl apply --profile "Broken GPU Fan" --execute
fanctl apply --fans '{"1":255,"3":0}' --execute

# Enforcer + hold verification (the emergency workflow)
fanctl enforcer status --json
fanctl enforcer once --execute          # needs root
fanctl hold --seconds 12 --interval 1.5 # fail if duty collapses

fanctl profiles
fanctl max all --execute                # emergency cooling
fanctl auto all --execute               # hand back to BIOS when done
```

Bootstrap (no install): `./scripts/fanctl …` from the repo, or `fan-ctl`
once the package entry point is installed. `--help` documents exit codes,
shared-PWM rules, and examples (GNU-style).

## Findings 2026-09-21 (grinding GPU fan investigation)

### EC floor: true zero is not achievable in software
- `pwm3=0` + cooling-device level 0 gets the Video fan down to an EC
  floor of ~500–1700 rpm, never a sustained 0. The EC owns the final
  drive; sysfs reads report the EC's live state, not the last write.
- Single writes decay within ~30 s (fan1 6800 → 3800 after one pass).
  The 1.5 s enforcement loop (fan_enforcer) is REQUIRED, not optional.

### i8kmon fights this app — disabled
- `i8kmon.service` (Dell thermal monitor) was active and overwrote both
  fans on its own state machine, including a both-fans-off state that
  left the CPU uncooled. Stopped + disabled 2026-09-21. Do not re-enable
  while fan-enforcer holds the GOOD config. `thermald` left running
  (CPU-side protection only, complementary).

### Grinding is tach-blind — RPM variance cannot catch it early
- 60 s spin-up trace (fan3 commanded max): 4600–4800 rpm rock-stable,
  stdev 50, zero jumps ≥300 rpm — while the fan audibly growled.
  tach + 100 rpm SMM quantization cannot see bearing rattle.
- The existing adaptive variance detector (threshold 150000 ≈ stdev 387)
  only fires on late-stage stalls, never on early grind.
- Implication: early warning needs acoustics (mic), not tach.

### Bearing diagnosis (from sensors + sound, no teardown)
- Stable tach + progressive audible growl + intermittent (50–70%) +
  worse at speed + resets after rest = classic worn sleeve bearing, NOT
  blade rub (rub would show rpm dips/stalls) and NOT hard seizure
  (it still reaches 4800). Shaft rattles until the oil film builds;
  rest lets oil redistribute and clearances reset with temperature.
- Vibration force scales with rpm² — this is why slow restarts and
  speed caps head off the catch.

### Acoustic detection plan (mic present: ALC289 via PipeWire)
- Band-energy detector on the grind band vs. a healthy baseline; on
  rising envelope: step the target down progressively (head off the
  catch); on persistence: stop + cooldown via the existing circuit
  breaker. Tach variance stays as the late-stage backstop.
