#!/usr/bin/env python3
"""fan_adaptive — adaptive fan controller with grinding circuit breaker.

CRITICAL: A grinding fan does ZERO cooling. When grinding is detected,
the fan is STOPPED IMMEDIATELY — not ramped down slowly. The bearing
needs time to settle before a slow restart is attempted.

State machine (circuit breaker pattern):
  NORMAL     → Fan at target speed, monitoring RPM for anomalies
  GRINDING   → Fan STOPPED instantly. Bearing settling. CPU throttled.
  COOLDOWN   → Waiting for bearing recovery timer
  RESTARTING → Slow PWM ramp-up, watching for grind recurrence
  BACKOFF    → Extended cooldown after repeated grind events

Progressive backoff:
  Event 1: 10s cooldown
  Event 2: 30s cooldown
  Event 3: 60s cooldown
  Event 4+: 120s cooldown

CPU protection:
  When fan is stopped, CPU is throttled to prevent overheating.
  Throttle level increases with backoff depth.

Usage:
  sudo python3 fan_adaptive.py --fan 1 --target-pwm 255
  sudo python3 fan_adaptive.py --status
  sudo python3 fan_adaptive.py --stop
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import signal
import statistics
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

PID_FILE = Path("/tmp/fan_adaptive.pid")
STATE_FILE = Path("/tmp/fan_adaptive_state")
LOG_FILE = Path("/tmp/fan_adaptive.log")

HWMON_GLOB = "/sys/class/hwmon/hwmon*"
COOLING_DEVICE_GLOB = "/sys/class/thermal/cooling_device*"
CPU_BASE = Path("/sys/devices/system/cpu")
INTEL_PSTATE = CPU_BASE / "intel_pstate"


# ── hardware layer ──────────────────────────────────────────────────────────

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


def discover_fans(hwmon: Path) -> list[int]:
    """The fan indices this hwmon exposes."""
    return [i for i in range(1, 9) if (hwmon / f"fan{i}_input").exists()]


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


def read_rpm(hwmon: Path, fan_index: int) -> int:
    return _read_int(hwmon / f"fan{fan_index}_input") or 0


def read_pwm(hwmon: Path, fan_index: int) -> int:
    return _read_int(hwmon / f"pwm{fan_index}") or 0


def write_pwm(hwmon: Path, fan_index: int, value: int) -> None:
    _write_int(hwmon / f"pwm{fan_index}_enable", 1)
    _write_int(hwmon / f"pwm{fan_index}", max(0, min(255, value)))


def write_auto(hwmon: Path, fan_index: int) -> None:
    _write_int(hwmon / f"pwm{fan_index}_enable", 2)


def set_level(fan_index: int, level: int) -> None:
    """Drive the shared EC level through the package's single write path."""
    _ec().set_level(fan_index, level)


def read_cpu_temp() -> float:
    """Read highest CPU core temp from coretemp hwmon."""
    for hwmon_dir in glob.glob(HWMON_GLOB):
        name_file = Path(hwmon_dir) / "name"
        if not name_file.exists():
            continue
        try:
            name = name_file.read_text().strip()
        except OSError:
            continue
        if name == "coretemp":
            max_temp = 0.0
            for tf in Path(hwmon_dir).glob("temp*_input"):
                val = _read_int(tf)
                if val is not None:
                    temp_c = val / 1000.0
                    if temp_c > max_temp and temp_c < 200:
                        max_temp = temp_c
            if max_temp > 0:
                return max_temp
    # Fallback
    max_temp = 0.0
    for hwmon_dir in glob.glob(HWMON_GLOB):
        for tf in Path(hwmon_dir).glob("temp*_input"):
            val = _read_int(tf)
            if val is not None:
                temp_c = val / 1000.0
                if temp_c > max_temp and temp_c < 200:
                    max_temp = temp_c
    return max_temp


# ── CPU throttling ──────────────────────────────────────────────────────────

def throttle_cpu(pct: int) -> bool:
    """Cap CPU performance via intel_pstate (0-100)."""
    path = INTEL_PSTATE / "max_perf_pct"
    return _write_int_file(path, max(0, min(100, pct)))


def disable_turbo() -> bool:
    """Disable turbo boost."""
    path = INTEL_PSTATE / "no_turbo"
    return _write_int_file(path, 1)


def enable_turbo() -> bool:
    """Enable turbo boost."""
    path = INTEL_PSTATE / "no_turbo"
    return _write_int_file(path, 0)


def restore_cpu() -> bool:
    """Restore CPU to full performance."""
    ok = enable_turbo()
    ok = _write_int_file(INTEL_PSTATE / "max_perf_pct", 100) and ok
    return ok


def _write_int_file(path: Path, value: int) -> bool:
    try:
        path.write_text(str(value))
        return True
    except (OSError, PermissionError):
        return False


# ── state machine ───────────────────────────────────────────────────────────

class State(Enum):
    NORMAL = "NORMAL"
    GRINDING = "GRINDING"
    COOLDOWN = "COOLDOWN"
    RESTARTING = "RESTARTING"
    BACKOFF = "BACKOFF"


# Progressive backoff: seconds to wait per grind event
BACKOFF_SCHEDULE = [10, 30, 60, 120, 120, 120]

# CPU throttle during fan-stop: percent per backoff level
CPU_THROTTLE_SCHEDULE = [70, 50, 40, 30, 30, 30]


@dataclass
class FanController:
    fan_index: int
    target_pwm: int = 255
    max_temp: float = 92.0

    # detection
    rpm_window: int = 20
    variance_threshold: float = 150000.0
    rpm_drop_threshold: float = 0.25
    confirm_count: int = 3

    # restart
    restart_step: int = 5           # PWM per restart step
    restart_interval: float = 2.0   # seconds between restart steps
    restart_settle: float = 3.0     # seconds to wait before first restart

    # state
    state: State = State.NORMAL
    current_pwm: int = 0
    target_pwm_actual: int = 0
    rpm_history: deque = field(default_factory=lambda: deque(maxlen=20))
    anomaly_count: int = 0
    grind_count: int = 0            # total grind events
    consecutive_grinds: int = 0     # for backoff calculation
    state_enter_time: float = 0.0
    last_restart_time: float = 0.0
    restart_pwm: int = 0
    saved_cpu_pct: int = 100

    def __post_init__(self):
        self.rpm_history = deque(maxlen=self.rpm_window)
        self.target_pwm_actual = self.target_pwm
        self.state_enter_time = time.monotonic()

    def feed_rpm(self, rpm: int) -> State:
        """Process a new RPM sample. Returns current state."""
        self.rpm_history.append(rpm)

        # Emergency temp check
        temp = read_cpu_temp()
        if temp >= self.max_temp:
            if self.current_pwm < 255:
                log(f"EMERGENCY: temp={temp:.1f}°C — maxing fan, full CPU")
                self.target_pwm_actual = 255
                self.current_pwm = 255
                restore_cpu()
                self.state = State.NORMAL
            return self.state

        if self.state == State.NORMAL:
            self._check_anomaly(rpm)
        elif self.state == State.GRINDING:
            self._grinding_wait(rpm)
        elif self.state == State.COOLDOWN:
            self._cooldown_wait(rpm)
        elif self.state == State.RESTARTING:
            self._restart_step(rpm)
        elif self.state == State.BACKOFF:
            self._backoff_wait(rpm)

        return self.state

    def _variance(self) -> float:
        if len(self.rpm_history) < 5:
            return 0.0
        return statistics.variance(self.rpm_history)

    def _mean_rpm(self) -> float:
        if not self.rpm_history:
            return 0.0
        return statistics.mean(self.rpm_history)

    def _check_anomaly(self, rpm: int) -> None:
        var = self._variance()
        mean = self._mean_rpm()

        # High variance = erratic RPM = bearing catching
        if var > self.variance_threshold:
            self.anomaly_count += 1
            log(f"ANOMALY: variance={var:.0f} (>{self.variance_threshold:.0f}) "
                f"mean_rpm={mean:.0f} count={self.anomaly_count}/{self.confirm_count}")
            if self.anomaly_count >= self.confirm_count:
                self._enter_grinding()
            return

        # RPM drop: fan not keeping up with PWM
        if self.target_pwm_actual > 50 and mean > 0:
            # Expected ~25-30 rpm per pwm unit at full speed
            expected_min = self.target_pwm_actual * 15  # conservative
            if rpm < expected_min and rpm > 0:
                drop_pct = (1 - rpm / max(expected_min, 1)) * 100
                self.anomaly_count += 1
                log(f"ANOMALY: RPM drop {drop_pct:.0f}% "
                    f"(got {rpm}, expected>={expected_min}) "
                    f"count={self.anomaly_count}/{self.confirm_count}")
                if self.anomaly_count >= self.confirm_count:
                    self._enter_grinding()
                return

        # Normal — reset
        if self.anomaly_count > 0:
            log(f"ANOMALY: cleared (was {self.anomaly_count})")
        self.anomaly_count = 0

    def _enter_grinding(self) -> None:
        """CRITICAL: Fan is grinding. Stop immediately."""
        self.grind_count += 1
        self.consecutive_grinds += 1
        log(f"GRINDING DETECTED (event #{self.grind_count}) — STOPPING FAN IMMEDIATELY")
        log("  Fan does zero cooling while grinding. Stopping to protect bearing.")

        self.state = State.GRINDING
        self.state_enter_time = time.monotonic()
        self.target_pwm_actual = 0
        self.current_pwm = 0
        self.anomaly_count = 0

        # Throttle CPU to protect from heat while fan is off
        level = min(self.consecutive_grinds - 1, len(CPU_THROTTLE_SCHEDULE) - 1)
        self.saved_cpu_pct = _read_int(INTEL_PSTATE / "max_perf_pct") or 100
        cpu_pct = CPU_THROTTLE_SCHEDULE[level]
        throttle_cpu(cpu_pct)
        disable_turbo()
        log(f"  CPU throttled to {cpu_pct}% + turbo off (backoff level {level})")

    def _grinding_wait(self, rpm: int) -> None:
        """Fan stopped. Wait for bearing to settle."""
        elapsed = time.monotonic() - self.state_enter_time
        if elapsed >= self.restart_settle:
            # Check if RPM is actually 0 (fan stopped)
            if rpm < 100:
                log(f"GRINDING: bearing settled ({elapsed:.0f}s), entering COOLDOWN")
                self.state = State.COOLDOWN
                self.state_enter_time = time.monotonic()
            else:
                # Fan still spinning, keep waiting
                pass

    def _cooldown_wait(self, rpm: int) -> None:
        """Wait the backoff duration before attempting restart."""
        level = min(self.consecutive_grinds - 1, len(BACKOFF_SCHEDULE) - 1)
        cooldown = BACKOFF_SCHEDULE[level]
        elapsed = time.monotonic() - self.state_enter_time

        if elapsed >= cooldown:
            log(f"COOLDOWN: {cooldown}s elapsed, beginning RESTART")
            self.state = State.RESTARTING
            self.state_enter_time = time.monotonic()
            self.restart_pwm = 10  # start very low
            self.last_restart_time = time.monotonic()

    def _restart_step(self, rpm: int) -> None:
        """Slowly ramp PWM back up, watching for grind recurrence."""
        now = time.monotonic()
        if now - self.last_restart_time < self.restart_interval:
            return

        self.last_restart_time = now

        # Check for anomaly at current speed
        var = self._variance()
        if var > self.variance_threshold * 0.5:
            log(f"RESTART: variance spike at pwm={self.restart_pwm} (var={var:.0f}) — backing off")
            self._enter_grinding()
            return

        # Advance
        self.restart_pwm = min(self.restart_pwm + self.restart_step, self.target_pwm)
        self.target_pwm_actual = self.restart_pwm
        self.current_pwm = self.restart_pwm

        if self.restart_pwm >= self.target_pwm:
            log(f"RESTART: reached target pwm={self.target_pwm}, returning to NORMAL")
            self.state = State.NORMAL
            self.consecutive_grinds = 0  # reset backoff
            restore_cpu()
            log("  CPU restored to full performance")
        else:
            log(f"RESTART: pwm → {self.restart_pwm}/{self.target_pwm} "
                f"rpm={rpm} var={var:.0f}")

    def _backoff_wait(self, rpm: int) -> None:
        """Extended backoff after repeated grinds."""
        # This state is entered when consecutive_grinds exceeds schedule
        elapsed = time.monotonic() - self.state_enter_time
        cooldown = BACKOFF_SCHEDULE[-1]  # max backoff
        if elapsed >= cooldown:
            log(f"BACKOFF: {cooldown}s elapsed, trying restart")
            self.state = State.RESTARTING
            self.state_enter_time = time.monotonic()
            self.restart_pwm = 5  # start even lower
            self.last_restart_time = time.monotonic()

    def snapshot(self) -> dict:
        return {
            "fan": self.fan_index,
            "state": self.state.value,
            "pwm": self.current_pwm,
            "pwm_target": self.target_pwm_actual,
            "target_pwm": self.target_pwm,
            "rpm": list(self.rpm_history)[-5:] if self.rpm_history else [],
            "mean_rpm": round(self._mean_rpm(), 1),
            "variance": round(self._variance(), 1),
            "anomaly_count": self.anomaly_count,
            "grind_count": self.grind_count,
            "consecutive_grinds": self.consecutive_grinds,
            "state_uptime": round(time.monotonic() - self.state_enter_time, 1),
            "max_temp": self.max_temp,
            "temp": round(read_cpu_temp(), 1),
            "cpu_throttled": self.current_pwm == 0,
        }


# ── logging ─────────────────────────────────────────────────────────────────

def log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ── main loop ───────────────────────────────────────────────────────────────

def run_controller(fan_index: int, target_pwm: int, max_temp: float,
                   sample_interval: float, variance_threshold: float,
                   rpm_drop_threshold: float, confirm_count: int,
                   restart_step: int, restart_interval: float,
                   restart_settle: float, rpm_window: int) -> None:
    hwmon = find_hwmon()
    if hwmon is None:
        print("ERROR: dell_smm_hwmon not loaded", file=sys.stderr)
        sys.exit(1)

    ctrl = FanController(
        fan_index=fan_index,
        target_pwm=target_pwm,
        max_temp=max_temp,
        rpm_window=rpm_window,
        variance_threshold=variance_threshold,
        rpm_drop_threshold=rpm_drop_threshold,
        confirm_count=confirm_count,
        restart_step=restart_step,
        restart_interval=restart_interval,
        restart_settle=restart_settle,
    )

    # Signal handling
    def handle_signal(signum, frame):
        log(f"Received signal {signum}, restoring fan and CPU, exiting")
        write_auto(hwmon, fan_index)
        set_level(fan_index, 2)
        restore_cpu()
        PID_FILE.unlink(missing_ok=True)
        STATE_FILE.unlink(missing_ok=True)
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    PID_FILE.write_text(str(os.getpid()))

    # Initial PWM
    ctrl.current_pwm = target_pwm
    ctrl.target_pwm_actual = target_pwm
    write_pwm(hwmon, fan_index, target_pwm)
    set_level(fan_index, 2)

    log(f"STARTED: fan{fan_index} target_pwm={target_pwm} max_temp={max_temp}°C")
    log(f"DETECT: variance>{variance_threshold:.0f} rpm_drop>{rpm_drop_threshold*100:.0f}% "
        f"confirm={confirm_count}")
    log(f"CIRCUIT BREAKER: grind → immediate stop → {restart_settle}s settle → "
        f"cooldown {BACKOFF_SCHEDULE} → slow restart")
    log(f"CPU PROTECTION: throttle {CPU_THROTTLE_SCHEDULE} during fan-stop")

    try:
        while True:
            rpm = read_rpm(hwmon, fan_index)
            ctrl.feed_rpm(rpm)

            # Apply PWM (daemon-style enforcement against EC)
            if ctrl.current_pwm != read_pwm(hwmon, fan_index):
                write_pwm(hwmon, fan_index, ctrl.current_pwm)

            # Also set EC level for reliability
            if ctrl.current_pwm == 0:
                set_level(fan_index, 0)
            elif ctrl.current_pwm >= 255:
                set_level(fan_index, 2)

            # Write state file
            snap = ctrl.snapshot()
            snap["rpm_current"] = rpm
            try:
                STATE_FILE.write_text(json.dumps(snap, indent=2))
            except OSError:
                pass

            time.sleep(sample_interval)
    finally:
        write_auto(hwmon, fan_index)
        restore_cpu()
        PID_FILE.unlink(missing_ok=True)


# ── CLI ─────────────────────────────────────────────────────────────────────

def run_watchdog(targets: dict[int, int | None], interval: float = 1.5) -> None:
    """Watchdog loop: enforce fixed fan targets against EC override.

    Subsumes the old standalone ``fan_daemon.py``. Every ``interval`` seconds
    the targets are re-applied through :func:`fan_control.ec.apply_plan` — the
    single implementation of the EC write path — so off stays off (per-fan PWM
    0 with manual enable) and on-fans keep their duty via the shared level.
    """
    import sys
    from pathlib import Path

    member = Path(__file__).resolve().parent.parent / "packages" / "fan-control"
    if member.is_dir() and str(member) not in sys.path:
        sys.path.insert(0, str(member))
    try:
        from fan_control import ec
    except ImportError as exc:  # pragma: no cover - environment error
        raise SystemExit(
            f"cannot import fan_control.ec ({exc}); run from the repository "
            f"so the package is importable"
        )

    hwmon = find_hwmon()
    if hwmon is None:
        print("fan_adaptive watchdog: dell_smm_hwmon not loaded", file=sys.stderr)
        sys.exit(1)

    fans = discover_fans(hwmon)
    if not fans:
        print("fan_adaptive watchdog: no fans found", file=sys.stderr)
        sys.exit(1)

    scoped = {i: v for i, v in targets.items() if i in fans}
    if not scoped:
        print("fan_adaptive watchdog: no targets for discovered fans", file=sys.stderr)
        sys.exit(1)

    print(
        f"fan_adaptive watchdog: hwmon={hwmon} fans={fans} targets={scoped} "
        f"interval={interval}s",
        flush=True,
    )

    def handle_signal(signum, frame):
        sig_name = signal.Signals(signum).name
        print(f"\nReceived {sig_name}, restoring fans to AUTO...", flush=True)
        for i in fans:
            write_auto(hwmon, i)
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    while True:
        ec.apply_plan(str(hwmon), ec.plan(scoped))
        time.sleep(interval)


def show_status():
    if not STATE_FILE.exists():
        print("fan_adaptive: not running")
        return
    pid = int(PID_FILE.read_text().strip()) if PID_FILE.exists() else None
    print(f"fan_adaptive: running (pid={pid})")
    try:
        snap = json.loads(STATE_FILE.read_text())
        for k, v in snap.items():
            print(f"  {k}: {v}")
    except (json.JSONDecodeError, OSError):
        print("  (cannot read state)")


def stop_controller():
    if not PID_FILE.exists():
        print("fan_adaptive: not running")
        return
    pid = int(PID_FILE.read_text().strip())
    try:
        os.kill(pid, signal.SIGTERM)
        print(f"Sent SIGTERM to fan_adaptive (pid={pid})")
    except ProcessLookupError:
        print(f"PID {pid} not running, cleaning up")
        PID_FILE.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(
        description="Adaptive fan controller with grinding circuit breaker"
    )
    parser.add_argument("--fan", type=int, default=1,
                        help="Fan index (default: 1)")
    parser.add_argument("--target-pwm", type=int, default=255,
                        help="Target PWM when healthy (default: 255)")
    parser.add_argument("--max-temp", type=float, default=92.0,
                        help="Max CPU temp before emergency override (default: 92)")
    parser.add_argument("--sample-interval", type=float, default=0.5,
                        help="Seconds between RPM samples (default: 0.5)")
    parser.add_argument("--variance-threshold", type=float, default=150000.0,
                        help="RPM² variance above which = anomaly (default: 150000)")
    parser.add_argument("--rpm-drop-threshold", type=float, default=0.25,
                        help="RPM drop fraction before anomaly (default: 0.25)")
    parser.add_argument("--confirm-count", type=int, default=3,
                        help="Anomalies before grind detection (default: 3)")
    parser.add_argument("--restart-step", type=int, default=5,
                        help="PWM increase per restart step (default: 5)")
    parser.add_argument("--restart-interval", type=float, default=2.0,
                        help="Seconds between restart steps (default: 2.0)")
    parser.add_argument("--restart-settle", type=float, default=3.0,
                        help="Seconds to wait for bearing settle (default: 3.0)")
    parser.add_argument("--rpm-window", type=int, default=20,
                        help="RPM history window size (default: 20)")
    # ── watchdog mode (fixed targets, subsumes the old fan_daemon) ──
    parser.add_argument("--watchdog", action="store_true",
                        help="watchdog mode: enforce fixed fan targets instead of adaptive grind detection")
    parser.add_argument("--cpu-max", action="store_true",
                        help="CPU/processor fan at maximum (watchdog mode)")
    parser.add_argument("--cpu-off", action="store_true",
                        help="CPU/processor fan off (watchdog mode)")
    parser.add_argument("--gpu-max", action="store_true",
                        help="GPU/video fan at maximum (watchdog mode)")
    parser.add_argument("--gpu-off", action="store_true",
                        help="GPU/video fan off (watchdog mode)")
    parser.add_argument("--status", action="store_true",
                        help="Show controller status")
    parser.add_argument("--stop", action="store_true",
                        help="Stop running controller")
    parser.add_argument("--log", action="store_true",
                        help="Tail the log file")

    args = parser.parse_args()

    if args.status:
        show_status()
        return
    if args.stop:
        stop_controller()
        return
    if args.log:
        try:
            import subprocess
            subprocess.run(["tail", "-f", str(LOG_FILE)])
        except KeyboardInterrupt:
            pass
        return

    # ── watchdog mode (fixed targets, subsumes fan_daemon) ──
    if args.watchdog:
        targets: dict[int, int | None] = {}
        if args.cpu_max:
            targets[1] = 255
        elif args.cpu_off:
            targets[1] = 0
        if args.gpu_max:
            targets[3] = 255
        elif args.gpu_off:
            targets[3] = 0
        if not targets:
            parser.error(
                "watchdog mode requires at least one of "
                "--cpu-max/--cpu-off/--gpu-max/--gpu-off"
            )
        run_watchdog(targets, interval=args.sample_interval)
        return

    # Check if already running
    if PID_FILE.exists():
        old_pid = int(PID_FILE.read_text().strip())
        try:
            os.kill(old_pid, 0)
            print(f"fan_adaptive already running (pid={old_pid}), stopping first")
            stop_controller()
            time.sleep(1)
        except ProcessLookupError:
            PID_FILE.unlink(missing_ok=True)

    run_controller(
        fan_index=args.fan,
        target_pwm=args.target_pwm,
        max_temp=args.max_temp,
        sample_interval=args.sample_interval,
        variance_threshold=args.variance_threshold,
        rpm_drop_threshold=args.rpm_drop_threshold,
        confirm_count=args.confirm_count,
        restart_step=args.restart_step,
        restart_interval=args.restart_interval,
        restart_settle=args.restart_settle,
        rpm_window=args.rpm_window,
    )


if __name__ == "__main__":
    main()
