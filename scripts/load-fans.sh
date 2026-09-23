#!/bin/bash
# Load dell_smm_hwmon and configure fans.
# Run once after setup-sudoers.sh: sudo ./scripts/load-fans.sh
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "ERROR: must run as root (sudo ./scripts/load-fans.sh)"
  exit 1
fi

modprobe dell_smm_hwmon force=1
sleep 1

HWMON=""
for dir in /sys/class/hwmon/hwmon*; do
  [ -f "$dir/name" ] && grep -q "dell_smm" "$dir/name" 2>/dev/null && HWMON="$dir" && break
done

if [ -z "$HWMON" ]; then
  echo "ERROR: dell_smm_hwmon not loaded"
  exit 1
fi

echo "Found hwmon: $HWMON"

# Show current state
echo "Before:"
for f in fan*_label fan*_input pwm*; do
  [ -f "$HWMON/$f" ] && echo "  $f: $(cat "$HWMON/$f")"
done

# Use Python for sysfs writes (bash echo doesn't work with sysfs)
python3 -c "
from pathlib import Path
hwmon = Path('$HWMON')

# Find available fans
fans = {}
for p in sorted(hwmon.glob('fan*_label')):
    num = p.name.split('_')[0]  # fan1, fan3, etc.
    fans[num] = p.read_text().strip()

print(f'Fans found: {fans}')

# GOOD config (m15 R2 with grinding GPU/video fan): CPU fan MAX to
# compensate, GPU fan OFF. NEVER turn all fans off — the CPU overheats
# within minutes with zero airflow. The fan-enforcer service holds this
# state against EC reverts; this script only sets the initial state.
import glob as _glob
def _cooling_level(idx):
    for d in sorted(_glob.glob('/sys/class/thermal/cooling_device*')):
        try:
            if (Path(d) / 'type').read_text().strip() == f'dell-smm-fan{idx}':
                return Path(d) / 'cur_state'
        except OSError:
            pass
    return None

GOOD = {'1': 255, '3': 0}  # fan1=CPU MAX, fan3=GPU OFF
for fan_num in fans.keys():
    fan_index = fan_num.replace('fan', '')
    pwm_path = hwmon / f'pwm{fan_index}'
    enable_path = hwmon / f'pwm{fan_index}_enable'

    # Set to manual mode (1) then set duty cycle
    target = GOOD.get(fan_index, 255)  # unknown fans default to MAX (safe)
    enable_path.write_text('1')
    pwm_path.write_text(str(target))
    lvl = _cooling_level(fan_index)
    if lvl is not None:
        lvl.write_text('2' if target >= 255 else '0')
    print(f'{fan_num} ({fans[fan_num]}): pwm={target}')
"

echo ""
echo "After:"
for f in fan*_input; do
  [ -f "$HWMON/$f" ] && echo "  $f: $(cat "$HWMON/$f") RPM"
done
