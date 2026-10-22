"""Low-level hardware interface for Dell/Alienware fan control via dell_smm_hwmon."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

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


def _find_hwmon() -> Optional[Path]:
    """Find the hwmon directory created by dell_smm_hwmon."""
    import glob as globmod

    for hwmon_dir in sorted(globmod.glob(HWMON_GLOB)):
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


def discover() -> SystemState:
    """Probe hardware and return current system state."""
    state = SystemState()
    state.module_loaded = is_module_loaded()

    # Always read temperatures from ALL hwmon devices
    import glob as globmod

    for hwmon_dir in globmod.glob(HWMON_GLOB):
        temp_files = sorted(Path(hwmon_dir).glob("temp*_input"))
        for tf in temp_files:
            val = _read_int(tf)
            if val is None:
                continue
            temp_c = val / 1000.0
            label_file = tf.parent / tf.name.replace("_input", "_label")
            label = _read_str(label_file) or tf.stem.replace("_input", "")
            name_file = tf.parent / "name"
            hwmon_name = _read_str(name_file) or ""
            full_label = f"{hwmon_name}/{label}" if hwmon_name else label
            state.temperatures[full_label] = temp_c

    # Find fan control hwmon (dell_smm_hwmon or i8k)
    hwmon = _find_hwmon()
    if hwmon is None:
        return state

    state.hwmon_path = str(hwmon)

    # Read fans — detect which fan numbers exist (fan1/fan3 on m15 R2)
    for i in range(1, 9):
        fan_label_path = hwmon / f"fan{i}_label"
        fan_input_path = hwmon / f"fan{i}_input"
        if not fan_input_path.exists():
            continue
        fan = FanState(index=i)
        fan.label = _read_str(fan_label_path) or f"Fan {i}"
        fan.rpm = _read_int(fan_input_path) or 0
        fan.pwm = _read_int(hwmon / f"pwm{i}") or 0
        fan.pwm_enable = _read_int(hwmon / f"pwm{i}_enable") or 0
        fan.pwm_max = _read_int(hwmon / f"pwm{i}_max") or 255
        fan.pwm_min = _read_int(hwmon / f"pwm{i}_min") or 0
        fan.rpm_max = _read_int(hwmon / f"fan{i}_max") or 0
        state.fans.append(fan)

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
    """Command a single fan to stop.

    On m15 R2 the PWM duty is shared: a bare off write can re-drive or
    stall the other fan depending on write order. Refuse a *bare* partial
    shutdown that would leave another fan dead while it still needs air.
    Use :func:`apply_fans` for multi-fan profiles (on-fans first, then off).
    """
    hw = Path(hwmon_path)
    others_on = False
    for i in range(1, 9):
        if i == fan_index or not (hw / f"fan{i}_input").exists():
            continue
        pwm = _read_int(hw / f"pwm{i}") or 0
        rpm = _read_int(hw / f"fan{i}_input") or 0
        if pwm > 0 or rpm > 200:
            others_on = True
            break
    if others_on:
        # Shared bus: bare independent off is unsafe — use apply_fans.
        return False
    set_manual(hwmon_path, fan_index, True)
    ok = set_pwm(hwmon_path, fan_index, 0)
    set_fan_level(hwmon_path, fan_index, 0)
    return ok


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


def get_fan_level(fan_index: int) -> Optional[int]:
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


def _read_int_file(path: Path) -> Optional[int]:
    try:
        return int(path.read_text().strip())
    except (FileNotFoundError, ValueError, PermissionError, OSError):
        return None


def _read_str_file(path: Path) -> Optional[str]:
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


def _find_nvidia_smi() -> Optional[str]:
    """Find nvidia-smi binary."""
    import shutil
    return shutil.which("nvidia-smi")


def get_nvidia_state() -> GpuState:
    """Read NVIDIA GPU state via nvidia-smi."""
    state = GpuState(gpu_type="nvidia")
    smi = _find_nvidia_smi()
    if not smi:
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
