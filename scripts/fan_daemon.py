#!/usr/bin/env python3
"""fan_daemon — watchdog that continuously enforces fan speeds against EC override.

The Dell m15 R2 EC firmware periodically reverts fans to automatic mode.
This daemon re-applies the desired settings every INTERVAL seconds.

Usage:
  sudo python3 fan_daemon.py --cpu-max --gpu-off     # broken GPU fan mode
  sudo python3 fan_daemon.py --cpu-max --gpu-max     # emergency cooling
  sudo python3 fan_daemon.py --cpu-off --gpu-off      # panic off
  sudo python3 fan_daemon.py --auto                    # stop daemon, return to BIOS
  sudo python3 fan_daemon.py --status                  # show daemon state

The daemon writes a PID file to /tmp/fan_daemon.pid so only one instance runs.
Send SIGTERM or SIGINT to stop it (it will restore fans to auto before exiting).
"""

from __future__ import annotations

import argparse
import glob
import os
import signal
import sys
import time
from pathlib import Path

PID_FILE = Path("/tmp/fan_daemon.pid")
STATE_FILE = Path("/tmp/fan_daemon_state")
INTERVAL = 1.5  # seconds between enforcement passes

COOLING_DEVICE_GLOB = "/sys/class/thermal/cooling_device*"
HWMON_GLOB = "/sys/class/hwmon/hwmon*"


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def _write_int(path: Path, value: int) -> bool:
    try:
        path.write_text(str(value))
        return True
    except (OSError, PermissionError):
        return False


def find_hwmon() -> Path | None:
    for d in sorted(glob.glob(HWMON_GLOB)):
        name_file = Path(d) / "name"
        if name_file.exists():
            try:
                name = name_file.read_text().strip()
            except OSError:
                continue
            if "dell_smm" in name or "i8k" in name:
                return Path(d)
    return None


def _ec():
    """The package's EC write path — the one implementation of it.

    These legacy helpers used to write ``cur_state`` themselves, which is how
    a second copy of the shared-register write path came to exist (ISS-010,
    ISS-011). They now use the package's, so there is one place that knows the
    register is shared.

    Failing loudly is the point: a silent fallback to a local implementation
    would recreate the defect.
    """
    member = Path(__file__).resolve().parent.parent / "packages" / "fan-control"
    if member.is_dir() and str(member) not in sys.path:
        sys.path.insert(0, str(member))
    try:
        from fan_control import ec
    except ImportError as exc:
        raise SystemExit(
            f"cannot import fan_control.ec ({exc}); run this from the "
            f"repository so the package is importable"
        )
    return ec


def find_cooling_device(fan_index: int) -> Path | None:
    for d in sorted(glob.glob(COOLING_DEVICE_GLOB)):
        type_file = Path(d) / "type"
        try:
            dev_type = type_file.read_text().strip()
        except OSError:
            continue
        if dev_type == f"dell-smm-fan{fan_index}":
            return Path(d)
    return None


def set_manual(hwmon: Path, fan_index: int) -> None:
    _write_int(hwmon / f"pwm{fan_index}_enable", 1)


def set_pwm(hwmon: Path, fan_index: int, value: int) -> None:
    set_manual(hwmon, fan_index)
    _write_int(hwmon / f"pwm{fan_index}", value)


def set_auto(hwmon: Path, fan_index: int) -> None:
    _write_int(hwmon / f"pwm{fan_index}_enable", 2)


def set_level(fan_index: int, level: int) -> None:
    """Drive the shared EC level through the package's single write path."""
    _ec().set_level(fan_index, level)


def get_rpm(hwmon: Path, fan_index: int) -> int:
    return _read_int(hwmon / f"fan{fan_index}_input") or 0


def get_pwm(hwmon: Path, fan_index: int) -> int:
    return _read_int(hwmon / f"pwm{fan_index}") or 0


def get_enable(hwmon: Path, fan_index: int) -> int:
    return _read_int(hwmon / f"pwm{fan_index}_enable") or 0


def discover_fans(hwmon: Path) -> list[int]:
    fans = []
    for i in range(1, 9):
        if (hwmon / f"fan{i}_input").exists():
            fans.append(i)
    return fans


class FanDaemon:
    def __init__(self, targets: dict[int, int | None], interval: float = INTERVAL):
        """
        targets: dict of fan_index -> pwm value (0-255), or None for auto
        """
        self.targets = targets
        self.interval = interval
        self.running = True
        self.hwmon = None

    def start(self):
        signal.signal(signal.SIGTERM, self._handle_signal)
        signal.signal(signal.SIGINT, self._handle_signal)

        # Write PID
        PID_FILE.write_text(str(os.getpid()))

        self.hwmon = find_hwmon()
        if self.hwmon is None:
            print("ERROR: dell_smm_hwmon not loaded", file=sys.stderr)
            sys.exit(1)

        fans = discover_fans(self.hwmon)
        print(f"fan_daemon started (pid={os.getpid()}, hwmon={self.hwmon})")
        print(f"fans found: {fans}")
        print(f"targets: {self.targets}")
        print(f"interval: {self.interval}s")
        print()

        # Write state
        self._write_state("running")

        # Initial apply
        self._apply()

        # Enforcement loop
        while self.running:
            time.sleep(self.interval)
            if self.running:
                self._check_and_enforce()

        # Cleanup
        self._restore_auto()
        self._write_state("stopped")
        PID_FILE.unlink(missing_ok=True)
        print("\nfan_daemon stopped, fans restored to auto")

    def _apply(self):
        hwmon = self.hwmon
        for fan_idx, pwm_val in self.targets.items():
            if pwm_val is None:
                set_auto(hwmon, fan_idx)
                print(f"  fan{fan_idx}: AUTO")
            else:
                # Also set EC level for reliability
                if pwm_val == 0:
                    set_level(fan_idx, 0)
                    set_pwm(hwmon, fan_idx, 0)
                    print(f"  fan{fan_idx}: OFF (pwm=0, level=0)")
                elif pwm_val >= 255:
                    set_level(fan_idx, 2)
                    set_pwm(hwmon, fan_idx, 255)
                    print(f"  fan{fan_idx}: MAX (pwm=255, level=2)")
                else:
                    set_pwm(hwmon, fan_idx, pwm_val)
                    print(f"  fan{fan_idx}: pwm={pwm_val}")

    def _check_and_enforce(self):
        hwmon = self.hwmon
        reapply = False
        for fan_idx, target_pwm in self.targets.items():
            if target_pwm is None:
                continue
            current_enable = get_enable(hwmon, fan_idx)
            current_pwm = get_pwm(hwmon, fan_idx)
            rpm = get_rpm(hwmon, fan_idx)

            # Check if EC reverted to auto or changed pwm
            if current_enable != 1 or abs(current_pwm - target_pwm) > 5:
                reapply = True
                print(f"  fan{fan_idx}: EC override detected "
                      f"(enable={current_enable}, pwm={current_pwm}, rpm={rpm}) "
                      f"— re-applying")
                break

        if reapply:
            self._apply()

    def _restore_auto(self):
        if self.hwmon is None:
            return
        for fan_idx in self.targets:
            set_auto(self.hwmon, fan_idx)
            print(f"  fan{fan_idx}: restored to AUTO")

    def _handle_signal(self, signum, frame):
        sig_name = signal.Signals(signum).name
        print(f"\nReceived {sig_name}, stopping...")
        self.running = False

    def _write_state(self, state: str):
        targets_str = ",".join(
            f"{k}={'auto' if v is None else v}" for k, v in self.targets.items()
        )
        STATE_FILE.write_text(f"{state}|{targets_str}|pid={os.getpid()}\n")


def stop_daemon():
    if not PID_FILE.exists():
        print("No fan_daemon running (no PID file)")
        return
    pid = int(PID_FILE.read_text().strip())
    try:
        os.kill(pid, signal.SIGTERM)
        print(f"Sent SIGTERM to fan_daemon (pid={pid})")
        # Wait for it to exit
        for _ in range(10):
            time.sleep(0.5)
            if not PID_FILE.exists():
                print("Daemon stopped cleanly")
                return
        print("Daemon may still be stopping...")
    except ProcessLookupError:
        print(f"PID {pid} not running, cleaning up")
        PID_FILE.unlink(missing_ok=True)


def show_status():
    if not PID_FILE.exists():
        print("fan_daemon: not running")
        return
    pid = int(PID_FILE.read_text().strip())
    state = STATE_FILE.read_text().strip() if STATE_FILE.exists() else "unknown"
    print(f"fan_daemon: running (pid={pid})")
    print(f"state: {state}")

    hwmon = find_hwmon()
    if hwmon:
        for i in range(1, 9):
            inp = hwmon / f"fan{i}_input"
            if inp.exists():
                rpm = _read_int(inp) or 0
                pwm = _read_int(hwmon / f"pwm{i}") or 0
                en = _read_int(hwmon / f"pwm{i}_enable") or 0
                label_file = hwmon / f"fan{i}_label"
                label = label_file.read_text().strip() if label_file.exists() else f"Fan {i}"
                mode = {0: "OFF", 1: "MANUAL", 2: "AUTO"}.get(en, "?")
                print(f"  fan{i} ({label}): {rpm:>5d} rpm  pwm={pwm:>3d}  mode={mode}")


def main():
    parser = argparse.ArgumentParser(
        description="Fan watchdog daemon for Dell m15 R2 — fights EC override"
    )
    parser.add_argument("--cpu-max", action="store_true",
                        help="CPU/processor fan at maximum")
    parser.add_argument("--cpu-off", action="store_true",
                        help="CPU/processor fan off")
    parser.add_argument("--gpu-max", action="store_true",
                        help="GPU/video fan at maximum")
    parser.add_argument("--gpu-off", action="store_true",
                        help="GPU/video fan off")
    parser.add_argument("--auto", action="store_true",
                        help="Stop daemon, restore fans to BIOS auto")
    parser.add_argument("--status", action="store_true",
                        help="Show daemon status")
    parser.add_argument("--interval", type=float, default=INTERVAL,
                        help=f"Enforcement interval in seconds (default: {INTERVAL})")

    args = parser.parse_args()

    if args.status:
        show_status()
        return

    if args.auto:
        stop_daemon()
        return

    # Build targets
    if not any([args.cpu_max, args.cpu_off, args.gpu_max, args.gpu_off]):
        parser.error("Specify at least one of --cpu-max, --cpu-off, --gpu-max, --gpu-off")

    # Map fan indices: fan1=Processor/CPU, fan3=Video/GPU (m15 R2 layout)
    targets: dict[int, int | None] = {}

    if args.cpu_max:
        targets[1] = 255
    elif args.cpu_off:
        targets[1] = 0

    if args.gpu_max:
        targets[3] = 255
    elif args.gpu_off:
        targets[3] = 0

    # Check if already running
    if PID_FILE.exists():
        old_pid = int(PID_FILE.read_text().strip())
        try:
            os.kill(old_pid, 0)
            print(f"fan_daemon already running (pid={old_pid}), stopping it first")
            stop_daemon()
            time.sleep(1)
        except ProcessLookupError:
            PID_FILE.unlink(missing_ok=True)

    daemon = FanDaemon(targets, interval=args.interval)
    daemon.start()


if __name__ == "__main__":
    main()
