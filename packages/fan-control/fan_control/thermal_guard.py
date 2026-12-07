"""Thermal guard — throttle CPU/GPU clocks from temperature, any fan state.

Independent of fan control: works when fans are maxed, off, or grinding.
Root required for intel_pstate + nvidia-smi writes.

Policy (hysteresis on exit):
  level 0  all clear          full clocks
  level 1  warn ≥ warn_c      no turbo, max_perf ≤ 85
  level 2  hot ≥ hot_c        max_perf ≤ 60, no turbo, GPU -25% clocks
  level 3  crit ≥ crit_c      max_perf ≤ 40, no turbo, GPU power cap 50%
  level 4  emergency ≥ emg_c  max_perf ≤ 25, no turbo, GPU min clocks

Exit: cool ≤ exit_c for hold_s consecutive samples → step down one level.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

STATE_PATH = Path("/tmp/thermal_guard_state.json")
PID_PATH = Path("/tmp/thermal_guard.pid")

#: The event log lives OUTSIDE tmpfs.
#:
#: /tmp is a tmpfs on this host, so everything written there dies with the
#: boot. The throttle event series — the counters the kernel keeps since boot,
#: stamped with the time they were observed — was being written there and
#: lost every time the machine restarted, which is what made the dataset
#: unusable for the study ISS-012 describes.
#:
#: The durable path is tried first; /tmp remains the fallback for a
#: non-root run that cannot create /var/log/fan-control, and the fact that
#: the log is ephemeral is visible in the file it lands in.
LOG_DIR = Path(os.environ.get("FAN_GUARD_LOG_DIR", "/var/log/fan-control"))
LOG_PATH = LOG_DIR / "thermal-guard.log"
FALLBACK_LOG_PATH = Path("/tmp/thermal_guard.log")

HWMON_GLOB = "/sys/class/hwmon/hwmon*"
CPU_BASE = Path("/sys/devices/system/cpu")
INTEL_PSTATE = CPU_BASE / "intel_pstate"

#: The kernel's throttle counters: cumulative since boot, so the *change*
#: between two observations is the event.
THROTTLE_PKG_PATH = CPU_BASE / "cpu0" / "thermal_throttle" / "package_throttle_count"
THROTTLE_CORE_REL = Path("thermal_throttle") / "core_throttle_count"

_TEMP_SENSOR_CACHE: tuple[tuple[str, ...], list[Path], Path | None, Path | None] | None = None


def read_throttle_counts() -> tuple[int | None, int | None]:
    """Cumulative throttle events: (package, sum over cores).

    Both are monotonic counters that reset at boot, so they are only
    meaningful as a difference between two observations.
    """
    package = _read_int(THROTTLE_PKG_PATH)
    core_total = 0
    seen = False
    for cpu in sorted(CPU_BASE.glob("cpu[0-9]*")):
        value = _read_int(cpu / THROTTLE_CORE_REL)
        if value is not None:
            core_total += value
            seen = True
    return package, (core_total if seen else None)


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


def _build_temp_sensor_cache() -> tuple[tuple[str, ...], list[Path], Path | None, Path | None]:
    hwmon_dirs = tuple(sorted(glob.glob(HWMON_GLOB)))
    coretemp_inputs: list[Path] = []
    dell_cpu: Path | None = None
    dell_gpu: Path | None = None
    for d in hwmon_dirs:
        base = Path(d)
        try:
            name = (base / "name").read_text().strip()
        except OSError:
            continue
        if name == "coretemp":
            coretemp_inputs.extend(sorted(base.glob("temp*_input")))
        elif name == "dell_smm":
            for lf in base.glob("temp*_label"):
                try:
                    lab = lf.read_text().strip().lower()
                except OSError:
                    continue
                inp = base / lf.name.replace("_label", "_input")
                if lab == "cpu":
                    dell_cpu = inp
                elif lab == "gpu":
                    dell_gpu = inp
    return hwmon_dirs, coretemp_inputs, dell_cpu, dell_gpu


def _temp_sensor_paths() -> tuple[list[Path], Path | None, Path | None]:
    global _TEMP_SENSOR_CACHE
    hwmon_dirs = tuple(sorted(glob.glob(HWMON_GLOB)))
    if _TEMP_SENSOR_CACHE is None or _TEMP_SENSOR_CACHE[0] != hwmon_dirs:
        _TEMP_SENSOR_CACHE = _build_temp_sensor_cache()
    return list(_TEMP_SENSOR_CACHE[1]), _TEMP_SENSOR_CACHE[2], _TEMP_SENSOR_CACHE[3]


def read_package_c() -> float | None:
    """Highest coretemp reading (package or cores), °C."""
    coretemp_inputs, _cpu, _gpu = _temp_sensor_paths()
    best: float | None = None
    for tf in coretemp_inputs:
        v = _read_int(tf)
        if v is None:
            continue
        c = v / 1000.0
        if 0 < c < 150 and (best is None or c > best):
            best = c
    if best is not None:
        return best
    # Fallback: rescan if cache missed (e.g. module loaded after startup)
    _build = _build_temp_sensor_cache()
    for tf in _build[1]:
        v = _read_int(tf)
        if v is None:
            continue
        c = v / 1000.0
        if 0 < c < 150 and (best is None or c > best):
            best = c
    return best


def read_dell_cpu_gpu_c() -> tuple[float | None, float | None]:
    """dell_smm labeled CPU and GPU temps."""
    _coretemp, cpu_p, gpu_p = _temp_sensor_paths()

    def _read_temp(p: Path | None) -> float | None:
        if p is None:
            return None
        v = _read_int(p)
        return None if v is None else v / 1000.0

    cpu = _read_temp(cpu_p)
    gpu = _read_temp(gpu_p)
    if cpu is not None or gpu is not None:
        return cpu, gpu
    # Fallback rescan
    _hw, _ct, cpu_p, gpu_p = _build_temp_sensor_cache()
    return _read_temp(cpu_p), _read_temp(gpu_p)


_NVIDIA_TEMP_CACHE: tuple[float, float | None] | None = None
_NVIDIA_TEMP_TTL = 5.0


def read_nvidia_c(force: bool = False) -> float | None:
    global _NVIDIA_TEMP_CACHE
    now = time.monotonic()
    if (
        not force
        and _NVIDIA_TEMP_CACHE is not None
        and (now - _NVIDIA_TEMP_CACHE[0]) < _NVIDIA_TEMP_TTL
    ):
        return _NVIDIA_TEMP_CACHE[1]
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
        )
        value = float(out.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        value = None
    _NVIDIA_TEMP_CACHE = (now, value)
    return value


@dataclass(frozen=True)
class Thresholds:
    warn_c: float = 90.0
    hot_c: float = 95.0
    crit_c: float = 97.0
    emg_c: float = 99.0
    exit_c: float = 85.0
    hold_s: float = 8.0


# Level → (cpu_max_perf_pct, no_turbo, gpu_clock_pct or None, gpu_power_frac or None)
LEVEL_ACTIONS: dict[int, dict] = {
    0: {"max_perf": 100, "no_turbo": 0, "gpu_clock_pct": None, "gpu_power_frac": None},
    1: {"max_perf": 85, "no_turbo": 1, "gpu_clock_pct": None, "gpu_power_frac": None},
    2: {"max_perf": 60, "no_turbo": 1, "gpu_clock_pct": 75, "gpu_power_frac": None},
    3: {"max_perf": 40, "no_turbo": 1, "gpu_clock_pct": 50, "gpu_power_frac": 0.5},
    4: {"max_perf": 25, "no_turbo": 1, "gpu_clock_pct": 40, "gpu_power_frac": 0.4},
}


def level_for_temps(pkg: float, gpu: float | None, th: Thresholds) -> int:
    """Max level from any critical temperature."""
    hottest = pkg
    if gpu is not None:
        hottest = max(hottest, gpu)
    if hottest >= th.emg_c:
        return 4
    if hottest >= th.crit_c:
        return 3
    if hottest >= th.hot_c:
        return 2
    if hottest >= th.warn_c:
        return 1
    return 0


def exit_level_ok(cool_for_s: float, th: Thresholds) -> bool:
    return cool_for_s >= th.hold_s


@dataclass
class ThermalGuard:
    th: Thresholds = Thresholds()
    level: int = 0
    cool_since: float | None = None
    applied: dict | None = None
    sample_interval: float = 2.0
    _gpu_clocks_reset: bool = False
    _last_gpu_apply: tuple | None = None
    _last_gpu_apply_at: float = 0.0

    def sample_temps(self) -> tuple[float, float | None]:
        pkg = read_package_c()
        if pkg is None:
            pkg = 0.0
        dell_cpu, dell_gpu = read_dell_cpu_gpu_c()
        # Prefer hottest of package vs dell CPU (they track closely)
        if dell_cpu is not None:
            pkg = max(pkg, dell_cpu)
        gpu = dell_gpu
        nv = read_nvidia_c()
        if nv is not None:
            gpu = nv if gpu is None else max(gpu, nv)
        return pkg, gpu

    def evaluate(self, now: float | None = None, pkg: float | None = None, gpu: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        if pkg is None or gpu is None:
            sampled_pkg, sampled_gpu = self.sample_temps()
            if pkg is None:
                pkg = sampled_pkg
            if gpu is None:
                gpu = sampled_gpu
        target = level_for_temps(pkg, gpu, self.th)

        if target > self.level:
            self.level = target
            self.cool_since = None
        elif target < self.level:
            if self.cool_since is None:
                self.cool_since = now
            cool_for = now - self.cool_since
            if exit_level_ok(cool_for, self.th):
                self.level = target
                self.cool_since = None if target == 0 else self.cool_since
        else:
            unchanged = target == self.level and target > 0 and pkg >= self.th.warn_c
            self.cool_since = None if unchanged else self.cool_since
            if pkg < self.th.exit_c and (gpu is None or gpu < self.th.exit_c):
                if self.cool_since is None and self.level > 0:
                    self.cool_since = now
                if self.level > 0 and exit_level_ok(now - (self.cool_since or now), self.th):
                    self.level -= 1
                    if self.level == 0:
                        self.cool_since = None
            else:
                self.cool_since = None
        return self.level

    def apply(self) -> bool:
        action = LEVEL_ACTIONS[self.level]
        ok = True
        # These two knobs are deliberately rewritten every tick, unlike the
        # GPU path: intel_pstate writes are cheap sysfs, and tight reassertion
        # is what keeps this guard's throttle policy in force if thermald or a
        # GUI clock action changes no_turbo/max_perf between ticks. Do NOT
        # dedupe these the way the EC enforcer does — EC state is sticky, but
        # a throttle knob that is briefly reset on a hot machine is a safety
        # regression, not a CPU win worth having (2 writes/2s ≈ 0).
        ok = _write_int(INTEL_PSTATE / "max_perf_pct", action["max_perf"]) and ok
        ok = _write_int(INTEL_PSTATE / "no_turbo", action["no_turbo"]) and ok
        ok = self._apply_gpu(action) and ok
        self.applied = dict(action)
        return ok

    def _apply_gpu(self, action: dict) -> bool:
        pct = action["gpu_clock_pct"]
        frac = action["gpu_power_frac"]
        if pct is None and frac is None:
            # Reset clocks once when returning to an unconstrained level; avoid
            # spawning nvidia-smi every tick while already in normal state.
            if self.level <= 1 and getattr(self, "_gpu_clocks_reset", False) is False:
                self._nvidia(["-rgc"])
                self._gpu_clocks_reset = True
                self._last_gpu_apply = None
                self._last_gpu_apply_at = time.monotonic()
            return True

        gpu_sig = (pct, frac)
        now = time.monotonic()
        # GPU power/clock subprocesses are expensive; reassert only when the
        # policy changes or periodically in case the driver resets state.
        if gpu_sig == self._last_gpu_apply and (now - self._last_gpu_apply_at) < 30.0:
            return True
        self._gpu_clocks_reset = False
        if frac is not None:
            self._nvidia_power_frac(frac)
        if pct is not None:
            # Lock graphics clocks to pct% of current max (driver units MHz)
            self._nvidia_clock_pct(pct)
        self._last_gpu_apply = gpu_sig
        self._last_gpu_apply_at = now
        return True

    @staticmethod
    def _nvidia(args: list[str]) -> bool:
        try:
            r = subprocess.run(
                ["nvidia-smi", *args],
                capture_output=True,
                timeout=5,
            )
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def _nvidia_power_frac(self, frac: float) -> bool:
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=power.limit", "--format=csv,noheader,nounits"],
                text=True,
                timeout=3,
                stderr=subprocess.DEVNULL,
            )
            # power.limit may be N/A when already constrained; use max_limit
            if "N/A" in out:
                out = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=power.max_limit", "--format=csv,noheader,nounits"],
                    text=True,
                    timeout=3,
                    stderr=subprocess.DEVNULL,
                )
            watts = int(float(out.strip().splitlines()[0]) * frac)
            return self._nvidia(["-pl", str(max(50, watts))])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            return False

    def _nvidia_clock_pct(self, pct: int) -> bool:
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=clocks.max.graphics,clocks.min.graphics",
                 "--format=csv,noheader,nounits"],
                text=True,
                timeout=3,
                stderr=subprocess.DEVNULL,
            )
            parts = [p.strip() for p in out.strip().split(",")]
            mx, mn = int(parts[0]), int(parts[1])
            cap = mn + int((mx - mn) * pct / 100)
            return self._nvidia(["-lgc", f"{mn},{max(mn, cap)}"])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            return False

    def snapshot(self, pkg: float, gpu: float | None) -> dict:
        return {
            "ts": time.time(),
            "level": self.level,
            "pkg_c": round(pkg, 1),
            "gpu_c": None if gpu is None else round(gpu, 1),
            "actions": LEVEL_ACTIONS[self.level],
            "cool_since": self.cool_since,
            # The thresholds *this* guard is running with, so a unit started
            # with --warn/--hot/--crit is described by the panel with the
            # numbers it actually enforces rather than the defaults.
            "thresholds": asdict(self.th),
        }

    def restore_full(self) -> None:
        self.level = 0
        _write_int(INTEL_PSTATE / "max_perf_pct", 100)
        _write_int(INTEL_PSTATE / "no_turbo", 0)
        self._nvidia(["-rgc"])
        self._gpu_clocks_reset = True


def log(msg: str) -> None:
    """Append to the durable event log, falling back to tmpfs.

    The fallback is not silent: the line lands in a different file, and the
    path is part of the log's meaning — a dataset that says where it was
    written is a dataset whose durability is known.
    """
    line = f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {msg}"
    print(line, flush=True)
    for path in (LOG_PATH, FALLBACK_LOG_PATH):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as f:
                f.write(line + "\n")
            return
        except OSError:
            continue


def run_loop(guard: ThermalGuard) -> None:
    PID_PATH.write_text(str(os.getpid()))
    last_level: int | None = None

    def _sig(_s, _f):
        log("SIGTERM — restoring full clocks")
        guard.restore_full()
        PID_PATH.unlink(missing_ok=True)
        STATE_PATH.unlink(missing_ok=True)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    log(
        f"START warn={guard.th.warn_c} hot={guard.th.hot_c} "
        f"crit={guard.th.crit_c} emg={guard.th.emg_c} exit={guard.th.exit_c}"
    )
    last_throttle: tuple[int | None, int | None] = (None, None)
    while True:
        pkg, gpu = guard.sample_temps()
        level = guard.evaluate(pkg=pkg, gpu=gpu)
        ok = guard.apply()
        snap = guard.snapshot(pkg, gpu)
        snap["apply_ok"] = ok
        try:
            STATE_PATH.write_text(json.dumps(snap, indent=2))
        except OSError:
            pass
        if level != last_level:
            log(f"LEVEL={level} pkg={pkg:.1f} gpu={gpu} apply_ok={ok}")
            last_level = level
        # The throttle counters are the study's ground truth for "the machine
        # was thermally throttling", and they only mean something stamped with
        # a time. They are recorded when they move, not every tick: the
        # counters are cumulative, so an unchanged value is an unchanged fact.
        throttle = read_throttle_counts()
        if throttle != last_throttle:
            log(f"THROTTLE pkg={throttle[0]} core={throttle[1]}")
            last_throttle = throttle
        time.sleep(guard.sample_interval)


def show_status() -> int:
    if not STATE_PATH.exists():
        print("thermal-guard: not running")
        return 1
    try:
        print(STATE_PATH.read_text())
    except OSError as e:
        print(f"thermal-guard: {e}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Thermal guard — temp→clock throttle")
    p.add_argument("--status", action="store_true")
    p.add_argument("--once", action="store_true", help="single evaluate+apply+exit")
    p.add_argument("--restore", action="store_true", help="full clocks and exit")
    p.add_argument("--warn", type=float, default=90.0)
    p.add_argument("--hot", type=float, default=95.0)
    p.add_argument("--crit", type=float, default=97.0)
    p.add_argument("--emg", type=float, default=99.0)
    p.add_argument("--exit", dest="exit_c", type=float, default=85.0)
    p.add_argument("--interval", type=float, default=2.0)
    args = p.parse_args(argv)

    if args.status:
        return show_status()
    if args.restore:
        ThermalGuard().restore_full()
        log("restored full clocks manually")
        return 0

    th = Thresholds(
        warn_c=args.warn,
        hot_c=args.hot,
        crit_c=args.crit,
        emg_c=args.emg,
        exit_c=args.exit_c,
    )
    guard = ThermalGuard(th=th, sample_interval=args.interval)
    if args.once:
        pkg, gpu = guard.sample_temps()
        guard.evaluate(pkg=pkg, gpu=gpu)
        ok = guard.apply()
        print(json.dumps(guard.snapshot(pkg, gpu) | {"apply_ok": ok}))
        return 0 if ok else 1
    run_loop(guard)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
