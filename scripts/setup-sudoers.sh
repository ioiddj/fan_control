#!/bin/bash
# Install NOPASSWD sudoers rule for dell_smm_hwmon module loading.
# Run once: sudo ./scripts/setup-sudoers.sh
set -euo pipefail

RULE="%sudo ALL=(root) NOPASSWD: /sbin/modprobe dell_smm_hwmon force=1"
FILE="/etc/sudoers.d/fan-control-modprobe"

echo "$RULE" > "$FILE"
chmod 440 "$FILE"

echo "OK: $FILE installed"
echo "Verify: sudo -n modprobe dell_smm_hwmon force=1"
