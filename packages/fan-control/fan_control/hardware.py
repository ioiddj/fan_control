"""Low-level hardware interface for Dell/Alienware fan control via dell_smm_hwmon."""

from __future__ import annotations

import glob
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .ec import (  # noqa: F401 - re-exported: these names are this module's API
    COOLING_DEVICE_GLOB,
    Plan,
    apply_plan,
    find_cooling_device,
    get_level,
    plan,
    read_int as _read_int,
    read_str as _read_str,
    set_level,
    write_int as _write_int,
)

HWMON_GLOB = "/sys/class/hwmon/hwmon*"
I8K_PATH = Path("/sys/devices/platform/i8042/psaux")
MODULE_NAME = "dell_smm_hwmon"

# Static hwmon layout cache:
# (hwmon_dirs_tuple, fan_hwmon_path, fan_indices, temp_sensors, fan_static)
# temp_sensors: [(full_label, input_path), ...]
# fan_static: {index: (label, pwm_max, pwm_min, rpm_max)}
# Values are read fresh each discover().
_DISCOVER_CACHE: tuple[
    tuple[str, ...], Path | None, list[int], list[tuple[str, Path]], dict[int, tuple[str, int, int, int]]
] | None = None

_STATE_CACHE: tuple[tuple[tuple[str, ...], float], "SystemState"] | None = None
_STATE_CACHE_TTL = 1.0

_NVIDIA_SMI_PATH: str | None = None
_NVIDIA_SMI_LOOKED_UP: bool = False
_NVIDIA_STATE_CACHE: tuple[float, GpuState] | None = None
_NVIDIA_STATE_TTL = 5.0


@dataclass
class FanState:
    """Snapshot of a single fan's state."""
    index: int
    label: str = ""
    rpm: int = 0
    pwm: int = 0
    pwm_enable: int = 0  # 0=off, 1=manual, 2=auto
    pwm_max: int = 255
    pwm_min: int = 0
    #: ``fanN_max`` as the driver reports it; 0 when the register is absent.
    rpm_max: int = 0

    @property
    def rpm_implausible(self) -> bool:
        """True when rpm exceeds the fan's own reported maximum.

        On this machine ``fan1_input`` reads 7100-7300 rpm against a
        ``fan1_max`` of 3900, and ``fan3_input`` has been observed above its
        own maximum too. A tachometer cannot outrun the fan it measures, so a
        reading above that fan's own maximum is evidence that the register
        pair is untrustworthy -- never evidence of health. Reporting such a
        number as a healthy RPM is what let a stopped fan read as running for
        hours (ISS-010).

        0 rpm is a real reading, not an impossible one, so it never trips this.
        An absent maximum means "not reported", which is not the same as
        "impossible", so it does not trip this either.
        """
        return self.rpm > 0 and self.rpm_max > 0 and self.rpm > self.rpm_max


@dataclass
class SystemState:
    """Full system fan + temperature snapshot."""
    hwmon_path: str = ""
    fans: list[FanState] = field(default_factory=list)
    temperatures: dict[str, float] = field(default_factory=dict)
    module_loaded: bool = False


class FanError(Exception):
    """Raised when a fan operation fails."""


# The sysfs primitives live in fan_control.ec: the EC write path must have one
# implementation, not one per caller (ISS-011). They are imported at the top of
# this module under the names this module has always used.


def is_root() -> bool:
    return os.geteuid() == 0


def is_module_loaded() -> bool:
    try:
        modules = Path("/proc/modules").read_text()
        return MODULE_NAME in modules
    except FileNotFoundError:
        return False


def load_module() -> bool:
    """Load dell_smm_hwmon with force=1. Requires root."""
    if is_module_loaded():
        return True
    try:
        subprocess.run(
            ["modprobe", MODULE_NAME, "force=1"],
            check=True,
            capture_output=True,
            timeout=5,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _find_hwmon() -> Path | None:
    """Find the hwmon directory created by dell_smm_hwmon."""
    for hwmon_dir in sorted(glob.glob(HWMON_GLOB)):
        name_file = Path(hwmon_dir) / "name"
        if name_file.exists():
            try:
                name = name_file.read_text().strip()
            except FileNotFoundError:
                continue
            if "dell_smm" in name or "i8k" in name:
                return Path(hwmon_dir)

    # Fallback: legacy i8k sysfs path
    if I8K_PATH.is_dir() and (I8K_PATH / "fan1").exists():
        return I8K_PATH

    return None


def _build_discover_cache() -> tuple[
    tuple[str, ...], Path | None, list[int], list[tuple[str, Path]], dict[int, tuple[str, int, int, int]]
]:
    hwmon_dirs = tuple(sorted(glob.glob(HWMON_GLOB)))
    temp_sensors: list[tuple[str, Path]] = []
    for hwmon_dir in hwmon_dirs:
        base = Path(hwmon_dir)
        hwmon_name = _read_str(base / "name") or ""
        for tf in sorted(base.glob("temp*_input")):
            label_file = tf.parent / tf.name.replace("_input", "_label")
            label = _read_str(label_file) or tf.stem.replace("_input", "")
            full_label = f"{hwmon_name}/{label}" if hwmon_name else label
            temp_sensors.append((full_label, tf))

    fan_hwmon = _find_hwmon()
    fan_indices: list[int] = []
    fan_static: dict[int, tuple[str, int, int, int]] = {}
    if fan_hwmon is not None:
        for i in range(1, 9):
            if not (fan_hwmon / f"fan{i}_input").exists():
                continue
            fan_indices.append(i)
            label = _read_str(fan_hwmon / f"fan{i}_label") or f"Fan {i}"
            pwm_max = _read_int(fan_hwmon / f"pwm{i}_max") or 255
            pwm_min = _read_int(fan_hwmon / f"pwm{i}_min") or 0
            rpm_max = _read_int(fan_hwmon / f"fan{i}_max") or 0
            fan_static[i] = (label, pwm_max, pwm_min, rpm_max)
    return hwmon_dirs, fan_hwmon, fan_indices, temp_sensors, fan_static


def _discover_layout() -> tuple[
    Path | None, list[int], list[tuple[str, Path]], dict[int, tuple[str, int, int, int]]
]:
    global _DISCOVER_CACHE
    hwmon_dirs = tuple(sorted(glob.glob(HWMON_GLOB)))
    if _DISCOVER_CACHE is not None and _DISCOVER_CACHE[0] == hwmon_dirs:
        cached_hwmon = _DISCOVER_CACHE[1]
        if cached_hwmon is None or cached_hwmon.exists():
            return (
                _DISCOVER_CACHE[1], list(_DISCOVER_CACHE[2]),
                list(_DISCOVER_CACHE[3]), dict(_DISCOVER_CACHE[4]),
            )
    _DISCOVER_CACHE = _build_discover_cache()
    return (
        _DISCOVER_CACHE[1], list(_DISCOVER_CACHE[2]),
        list(_DISCOVER_CACHE[3]), dict(_DISCOVER_CACHE[4]),
    )


def discover(force: bool = False) -> SystemState:
    """Probe hardware and return current system state.

    Results are cached briefly to avoid redundant sysfs reads when multiple
    surfaces poll in the same interval. Pass force=True to bypass the cache.
    """
    global _STATE_CACHE
    now = time.monotonic()
    hwmon_dirs = tuple(sorted(glob.glob(HWMON_GLOB)))
    if (
        not force
        and _STATE_CACHE is not None
        and _STATE_CACHE[0][0] == hwmon_dirs
        and (now - _STATE_CACHE[0][1]) < _STATE_CACHE_TTL
    ):
        cached = _STATE_CACHE[1]
        # Return a shallow copy so callers cannot mutate the cached snapshot.
        return SystemState(
            hwmon_path=cached.hwmon_path,
            fans=[FanState(
                index=f.index, label=f.label, rpm=f.rpm, pwm=f.pwm,
                pwm_enable=f.pwm_enable, pwm_max=f.pwm_max, pwm_min=f.pwm_min,
                rpm_max=f.rpm_max,
            ) for f in cached.fans],
            temperatures=dict(cached.temperatures),
            module_loaded=cached.module_loaded,
        )

    state = SystemState()
    state.module_loaded = is_module_loaded()

    hwmon, fan_indices, temp_sensors, fan_static = _discover_layout()

    # Always read temperatures from ALL hwmon devices
    for full_label, tf in temp_sensors:
        val = _read_int(tf)
        if val is None:
            continue
        state.temperatures[full_label] = val / 1000.0

    if hwmon is None:
        _STATE_CACHE = ((hwmon_dirs, now), state)
        return state

    state.hwmon_path = str(hwmon)

    # Read fans — detect which fan numbers exist (fan1/fan3 on m15 R2)
    for i in fan_indices:
        label, pwm_max, pwm_min, rpm_max = fan_static.get(i, (f"Fan {i}", 255, 0, 0))
        fan = FanState(index=i)
        fan.label = label
        fan.rpm = _read_int(hwmon / f"fan{i}_input") or 0
        fan.pwm = _read_int(hwmon / f"pwm{i}") or 0
        fan.pwm_enable = _read_int(hwmon / f"pwm{i}_enable") or 0
        fan.pwm_max = pwm_max
        fan.pwm_min = pwm_min
        fan.rpm_max = rpm_max
        state.fans.append(fan)

    _STATE_CACHE = ((hwmon_dirs, now), state)
    return state


def set_pwm(hwmon_path: str, fan_index: int, value: int) -> bool:
    """Set a fan's PWM duty cycle (0-255)."""
    path = Path(hwmon_path) / f"pwm{fan_index}"
    return _write_int(path, value)


def set_manual(hwmon_path: str, fan_index: int, enabled: bool) -> bool:
    """Enable (True) or disable (False) manual control for a fan."""
    path = Path(hwmon_path) / f"pwm{fan_index}_enable"
    return _write_int(path, 1 if enabled else 2)


def set_auto(hwmon_path: str, fan_index: int) -> bool:
    """Return a fan to automatic (BIOS) control."""
    path = Path(hwmon_path) / f"pwm{fan_index}_enable"
    return _write_int(path, 2)


def set_fan_off(hwmon_path: str, fan_index: int) -> bool:
    """Command a single fan to stop via per-fan PWM.

    Writes manual enable=1 and PWM=0 for this fan only. It does NOT touch the
    shared cooling-level register — that is owned by :func:`apply_fans` /
    :func:`fan_control.ec.apply_plan`, which orders writes correctly
    (on-fans first, then off-fans, shared level written once after).

    Because the off is held by this fan's own PWM register rather than the
    shared bus level, the fan stays off even while another fan runs at full
    duty on the same bus. Off is a manual override: it stays off until the
    operator explicitly returns the fan to auto or sets it to a duty.
    """
    set_manual(hwmon_path, fan_index, True)
    return set_pwm(hwmon_path, fan_index, 0)


def set_fan_max(hwmon_path: str, fan_index: int) -> bool:
    """Run a fan at maximum speed (PWM + discrete EC level)."""
    set_manual(hwmon_path, fan_index, True)
    ok = set_pwm(hwmon_path, fan_index, 255)
    set_fan_level(hwmon_path, fan_index, 2)
    return ok


# ── Discrete EC fan levels (cooling-device layer) ─────────────────────────
# The Dell EC only honours discrete levels: 0=off, 1=medium, 2=full. These
# are exposed by the kernel as thermal cooling devices named
# "dell-smm-fan<i>" and are more reliable than raw pwm writes on hardware
# where intermediate duty cycles don't work.
#
# The register behind those views is SHARED between fan1 and fan3, and the
# write path lives in fan_control.ec so that there is exactly one of them
# (ISS-010, ISS-011).


def set_fan_level(hwmon_path: str, fan_index: int, level: int) -> bool:
    """Set a fan's discrete EC level (0=off, 1=medium, 2=full)."""
    return set_level(fan_index, level)


def get_fan_level(fan_index: int) -> int | None:
    """Read a fan's current discrete EC level, if exposed."""
    return get_level(fan_index)


def apply_preset(hwmon_path: str, preset: dict[int, int]) -> bool:
    """Apply a preset dict of {fan_index: pwm_value}."""
    ok = True
    for fan_idx, pwm_val in preset.items():
        set_manual(hwmon_path, fan_idx, True)
        if not set_pwm(hwmon_path, fan_idx, pwm_val):
            ok = False
    return ok


def apply_fan(hwmon_path: str, fan_index: int, pwm_value: int) -> bool:
    """Apply a single profile fan value: -1=auto, 0=hard off, 255=max.

    Prefer :func:`apply_fans` for whole-profile maps — single-fan off is
    refused when the shared PWM bus still has another fan running.
    """
    if pwm_value < 0:
        return set_auto(hwmon_path, fan_index)
    if pwm_value == 0:
        return set_fan_off(hwmon_path, fan_index)
    if pwm_value >= 255:
        return set_fan_max(hwmon_path, fan_index)
    set_manual(hwmon_path, fan_index, True)
    return set_pwm(hwmon_path, fan_index, pwm_value)


def apply_fans(hwmon_path: str, fans: dict[int, int]) -> bool:
    """Apply a whole profile safely on shared-PWM EC hardware.

    ``fans``: fan_index -> pwm (-1 auto, 0 off, 1-255 duty).

    This delegates to :func:`fan_control.ec.apply_plan`, which is the single
    implementation of the EC write path. It used to have its own copy, and
    the copy disagreed with the daemon's: it wrote the off-fan's
    ``cur_state=0`` *after* the on-fan's duty, so ``fanctl apply`` with the
    GPU-off profile zeroed the **CPU fan** on the shared register — ISS-010
    reached through the control surface instead of the daemon.
    """
    if not fans:
        return False
    return apply_plan(hwmon_path, plan(fans))


# ── CPU frequency control (intel_pstate) ─────────────────────────────────

INTEL_PSTATE_PATH = Path("/sys/devices/system/cpu/intel_pstate")
CPU_BASE_PATH = Path("/sys/devices/system/cpu")


@dataclass
class CpuState:
    """Snapshot of CPU frequency/power state."""
    governor: str = ""
    max_freq_khz: int = 0
    min_freq_khz: int = 0
    hw_max_freq_khz: int = 0
    cur_freq_khz: int = 0
    no_turbo: int = 0
    max_perf_pct: int = 100
    min_perf_pct: int = 16
    energy_pref: str = ""


def _read_int_file(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (FileNotFoundError, ValueError, PermissionError, OSError):
        return None


def _read_str_file(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except (FileNotFoundError, PermissionError, OSError):
        return None


def _write_int_file(path: Path, value: int) -> bool:
    try:
        path.write_text(str(value))
        return True
    except (FileNotFoundError, PermissionError, OSError):
        return False


def _write_str_file(path: Path, value: str) -> bool:
    try:
        path.write_text(value)
        return True
    except (FileNotFoundError, PermissionError, OSError):
        return False


def get_cpu_state() -> CpuState:
    """Read current CPU frequency/power state."""
    state = CpuState()

    # Read from first CPU core
    cpu0 = CPU_BASE_PATH / "cpu0" / "cpufreq"
    state.governor = _read_str_file(cpu0 / "scaling_governor") or ""
    state.max_freq_khz = _read_int_file(cpu0 / "scaling_max_freq") or 0
    state.min_freq_khz = _read_int_file(cpu0 / "scaling_min_freq") or 0
    state.hw_max_freq_khz = _read_int_file(cpu0 / "cpuinfo_max_freq") or 0
    state.cur_freq_khz = _read_int_file(cpu0 / "scaling_cur_freq") or 0
    state.energy_pref = _read_str_file(cpu0 / "energy_performance_preference") or ""

    # intel_pstate specific
    if INTEL_PSTATE_PATH.is_dir():
        state.no_turbo = _read_int_file(INTEL_PSTATE_PATH / "no_turbo") or 0
        state.max_perf_pct = _read_int_file(INTEL_PSTATE_PATH / "max_perf_pct") or 100
        state.min_perf_pct = _read_int_file(INTEL_PSTATE_PATH / "min_perf_pct") or 16

    return state


def set_cpu_max_perf_pct(pct: int) -> bool:
    """Cap CPU turbo performance (0-100). Lower = more throttled."""
    path = INTEL_PSTATE_PATH / "max_perf_pct"
    return _write_int_file(path, max(0, min(100, pct)))


def set_cpu_no_turbo(no_turbo: bool) -> bool:
    """Enable (True) or disable (False) turbo boost."""
    path = INTEL_PSTATE_PATH / "no_turbo"
    return _write_int_file(path, 1 if no_turbo else 0)


def set_cpu_governor(governor: str) -> bool:
    """Set CPU governor (e.g. 'powersave', 'performance')."""
    ok = True
    for i in range(os.cpu_count() or 1):
        path = CPU_BASE_PATH / f"cpu{i}" / "cpufreq" / "scaling_governor"
        if not _write_str_file(path, governor):
            ok = False
    return ok


def set_cpu_max_freq(khz: int) -> bool:
    """Set max frequency (kHz) for all CPU cores."""
    ok = True
    for i in range(os.cpu_count() or 1):
        path = CPU_BASE_PATH / f"cpu{i}" / "cpufreq" / "scaling_max_freq"
        if not _write_int_file(path, khz):
            ok = False
    return ok


def set_cpu_energy_pref(pref: str) -> bool:
    """Set energy performance preference ('power', 'balance_power', etc.)."""
    ok = True
    for i in range(os.cpu_count() or 1):
        path = CPU_BASE_PATH / f"cpu{i}" / "cpufreq" / "energy_performance_preference"
        if not _write_str_file(path, pref):
            ok = False
    return ok


# ── GPU power/clock control ──────────────────────────────────────────────

@dataclass
class GpuState:
    """Snapshot of GPU power/clock state."""
    gpu_type: str = ""  # "nvidia", "intel", "none"
    name: str = ""
    power_limit_w: int = 0
    power_max_w: int = 0
    clock_max_mhz: int = 0
    clock_min_mhz: int = 0
    clock_cur_mhz: int = 0
    available: bool = False


def _find_nvidia_smi() -> str | None:
    """Find nvidia-smi binary."""
    global _NVIDIA_SMI_PATH, _NVIDIA_SMI_LOOKED_UP
    if _NVIDIA_SMI_LOOKED_UP:
        return _NVIDIA_SMI_PATH
    import shutil
    _NVIDIA_SMI_PATH = shutil.which("nvidia-smi")
    _NVIDIA_SMI_LOOKED_UP = True
    return _NVIDIA_SMI_PATH


def get_nvidia_state(force: bool = False) -> GpuState:
    """Read NVIDIA GPU state via nvidia-smi."""
    global _NVIDIA_STATE_CACHE
    now = time.monotonic()
    if not force and _NVIDIA_STATE_CACHE is not None and (now - _NVIDIA_STATE_CACHE[0]) < _NVIDIA_STATE_TTL:
        cached = _NVIDIA_STATE_CACHE[1]
        return GpuState(
            gpu_type=cached.gpu_type,
            name=cached.name,
            power_limit_w=cached.power_limit_w,
            power_max_w=cached.power_max_w,
            clock_max_mhz=cached.clock_max_mhz,
            clock_min_mhz=cached.clock_min_mhz,
            clock_cur_mhz=cached.clock_cur_mhz,
            available=cached.available,
        )

    state = GpuState(gpu_type="nvidia")
    smi = _find_nvidia_smi()
    if not smi:
        _NVIDIA_STATE_CACHE = (now, state)
        return state

    try:
        result = subprocess.run(
            [smi, "--query-gpu=name,power.limit,power.max_limit,"
                  "clocks.max.graphics,clocks.min.graphics,clocks.current.graphics",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            parts = result.stdout.strip().split(", ")
            if len(parts) >= 6:
                state.name = parts[0].strip()
                state.power_limit_w = int(float(parts[1]))
                state.power_max_w = int(float(parts[2]))
                state.clock_max_mhz = int(float(parts[3]))
                state.clock_min_mhz = int(float(parts[4]))
                state.clock_cur_mhz = int(float(parts[5]))
                state.available = True
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        pass

    _NVIDIA_STATE_CACHE = (now, state)
    return state


def set_nvidia_power_limit(watts: int) -> bool:
    """Set NVIDIA GPU power limit in watts."""
    smi = _find_nvidia_smi()
    if not smi:
        return False
    try:
        result = subprocess.run(
            [smi, "-pl", str(watts)],
            capture_output=True, text=True, timeout=5,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def set_nvidia_clock_lock(min_mhz: int, max_mhz: int) -> bool:
    """Lock NVIDIA GPU clocks to a specific range."""
    smi = _find_nvidia_smi()
    if not smi:
        return False
    try:
        result = subprocess.run(
            [smi, "-lgc", f"{min_mhz},{max_mhz}"],
            capture_output=True, text=True, timeout=5,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def reset_nvidia_clock_lock() -> bool:
    """Reset NVIDIA GPU clock lock."""
    smi = _find_nvidia_smi()
    if not smi:
        return False
    try:
        result = subprocess.run(
            [smi, "-rgc"],
            capture_output=True, text=True, timeout=5,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False
