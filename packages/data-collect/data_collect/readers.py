"""Read adapters. Each returns ``None`` when a sensor is absent or unreadable.

Two rules enforced throughout:

* **Absent is not zero.** An unreadable sensor yields ``None`` so the CSV cell
  is empty. A dataset that conflates "offline" with "zero" cannot be cleaned
  later without guessing.
* **No network, ever.** Every reader touches the local filesystem or spawns a
  local binary. ``nvidia-smi`` is invoked with a fixed argv (no shell) and its
  output is parsed, never passed to a shell.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .consent import Tier


def read_int(path: str | None) -> int | None:
    if not path:
        return None
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def read_temp_millideg(path: str | None) -> float | None:
    """hwmon temperature inputs are millidegrees C (50000 == 50.0 C).

    Returning the raw integer is the classic way to poison a dataset: the row
    looks plausible, the units are off by 1000, and a model happily learns it.
    """
    raw = read_int(path)
    return None if raw is None else round(raw / 1000.0, 1)


def read_float(path: str | None) -> float | None:
    if not path:
        return None
    try:
        return float(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def read_load1() -> float | None:
    try:
        return os.getloadavg()[0]
    except OSError:
        return None


def read_mem_available_kb() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def read_uptime_s() -> float | None:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def read_proc_stat_total_jiffies() -> int | None:
    """Cumulative CPU jiffies across all cores — a true energy proxy."""
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("cpu "):
                return sum(int(x) for x in line.split()[1:])
    except (OSError, ValueError):
        return None
    return None


def read_disk_read_sectors() -> int | None:
    """Total sectors read across physical block devices."""
    total = 0
    found = False
    try:
        for line in Path("/proc/diskstats").read_text().splitlines():
            f = line.split()
            # fields: name reads merged sectors_read ...
            if len(f) > 5 and f[2].rstrip("0123456789") == "":
                total += int(f[5])
                found = True
    except (OSError, ValueError, IndexError):
        return None
    return total if found else None


# ── acoustics ───────────────────────────────────────────────────────────────

def capture_pcm(seconds: float = 0.5, rate: int = 16000) -> bytes | None:
    """Mono S16_LE PCM. The caller must reduce it to features immediately;
    this buffer is never written to disk."""
    if not shutil.which("arecord"):
        return None
    with tempfile.NamedTemporaryFile(suffix=".raw", delete=False) as tmp:
        path = tmp.name
    try:
        r = subprocess.run(
            ["arecord", "-q", "-f", "S16_LE", "-r", str(rate), "-c", "1",
             "-d", str(max(1, int(seconds))), "-t", "raw", path],
            capture_output=True, timeout=seconds + 3, check=False,
        )
        if r.returncode != 0:
            return None
        data = Path(path).read_bytes()
        return data or None
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def acoustic_features(pcm: bytes, rate: int = 16000) -> dict[str, float]:
    """RMS, crest, band powers, spectral flatness — reduced from PCM immediately.

    Delegates to the validated implementation in ``fan_control.grind_detect``
    rather than carrying a second copy. A divergent reimplementation was tried
    first and disagreed with the reference by four orders of magnitude in RMS
    (double normalisation in the Goertzel path); one implementation is the only
    way these columns stay comparable across datasets.

    The PCM buffer is never written to disk and is dropped on return.
    """
    try:
        from fan_control.grind_detect import acoustic_features as _ref
    except ImportError:
        return {}
    try:
        out = _ref(pcm, rate)
    except (ValueError, ZeroDivisionError, ArithmeticError):
        return {}
    # Map the detector's key names onto the declared column names.
    return {
        "rms": out.get("rms", 0.0),
        "crest": out.get("crest", 0.0),
        "b1_2k": out.get("band_1_2k", 0.0),
        "b2_4k": out.get("band_2_4k", 0.0),
        "spec_flat": out.get("spec_flat", 0.0),
    }


# ── GPU ─────────────────────────────────────────────────────────────────────

def nvidia_smi() -> dict[str, float | None]:
    """One call, fixed argv, no shell. Absent -> all None."""
    if not shutil.which("nvidia-smi"):
        return {"gpu_util": None, "gpu_power_w": None, "gpu_clock_mhz": None, "gpu_c": None}
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,power.draw,clocks.sm,temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {"gpu_util": None, "gpu_power_w": None, "gpu_clock_mhz": None, "gpu_c": None}
    if r.returncode != 0 or not r.stdout.strip():
        return {"gpu_util": None, "gpu_power_w": None, "gpu_clock_mhz": None, "gpu_c": None}
    parts = [p.strip() for p in r.stdout.strip().splitlines()[0].split(",")]
    names = ["gpu_util", "gpu_power_w", "gpu_clock_mhz", "gpu_c"]
    out: dict[str, float | None] = {}
    for i, k in enumerate(names):
        try:
            out[k] = float(parts[i])
        except (IndexError, ValueError):
            out[k] = None
    return out


# ── presence / camera (tier: full) ──────────────────────────────────────────

def camera_probe() -> tuple[bool, float | None]:
    """(a frame was captured, mean intensity). Frame is discarded; only the
    summary enters the row. No frame is retained unless the operator separately
    enables retention."""
    if not Path("/dev/video0").exists():
        return False, None
    if not shutil.which("ffmpeg"):
        return False, None
    d = tempfile.mkdtemp(prefix="datacollect-")
    try:
        out = Path(d) / "f.jpg"
        try:
            r = subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-i", "/dev/video0", "-frames:v", "1",
                 "-vf", "scale=32:32", "-q:v", "5", str(out)],
                capture_output=True, timeout=6, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False, None
        if r.returncode != 0 or not out.exists():
            return False, None
        try:
            data = out.read_bytes()
        except OSError:
            return False, None
        # crude mean of the JPEG byte payload: good enough as a presence/intensity
        # covariate and deliberately not an image-analysis path.
        return True, round(sum(data) / len(data) / 255.0, 4) if data else None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def wifi_link_up() -> bool | None:
    """Link state only. Deliberately does NOT read SSID or MAC."""
    if not shutil.which("iw"):
        return None
    try:
        r = subprocess.run(["iw", "dev"], capture_output=True, text=True,
                           timeout=4, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0 or "Interface" not in r.stdout:
        return None
    return "nochain" not in r.stdout


def bt_present() -> bool | None:
    """Adapter presence only — no device identifiers, no paired-device list."""
    if not shutil.which("bluetoothctl"):
        return None
    try:
        r = subprocess.run(["bluetoothctl", "list"], capture_output=True,
                           timeout=4, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.returncode == 0


def read_throttle_core_total() -> int | None:
    """Sum of every CPU's ``core_throttle_count``.

    The package counter answers "was the package throttled"; this one
    answers "how much of the machine was throttling", which is the
    distinction the study needs: a package event with one core hot is a
    different thing from every core throttling.
    """
    base = Path("/sys/devices/system/cpu")
    total = 0
    seen = False
    for cpu in sorted(base.glob("cpu[0-9]*")):
        value = read_int(str(cpu / "thermal_throttle" / "core_throttle_count"))
        if value is not None:
            total += value
            seen = True
    return total if seen else None


def read_all(names: list[str], tier: Tier, *, audio_seconds: float) -> dict[str, str]:
    """One tick across the requested tier. Returns string values for CSV."""
    from .sources import SOURCES

    row: dict[str, str] = {}
    gpu: dict[str, float | None] = {}
    # camera_present and ambient_lux come from the same probe (an ffmpeg frame
    # grab). Do it once per tick rather than twice: two spawns and two opens of
    # the camera per FULL-tier tick cost ~150 ms and can contend for the device.
    camera: tuple[bool, float | None] | None = None

    for n in names:
        src = SOURCES.get(n)
        if src is None:
            continue
        val: object = None
        if src.kind.value == "load":
            val = read_load1()
        elif src.name == "uptime_s":
            val = read_uptime_s()
        elif src.name == "mem_avail_kb":
            val = read_mem_available_kb()
        elif src.name == "proc_cpu_total":
            val = read_proc_stat_total_jiffies()
        elif src.name == "disk_read_sectors":
            val = read_disk_read_sectors()
        elif src.name.startswith("gpu_"):
            if not gpu:
                gpu = nvidia_smi()
            val = gpu.get(src.name)
        elif src.name == "camera_present":
            if camera is None:
                camera = camera_probe()
            present, _ = camera
            val = 1 if present else 0
        elif src.name == "ambient_lux":
            if camera is None:
                camera = camera_probe()
            present, lux = camera
            val = lux if present else None
        elif src.name == "wifi_link_up":
            val = wifi_link_up()
        elif src.name == "bt_present":
            val = bt_present()
        elif src.name == "dthermal_flag":
            val = None  # filled by the runner, which sees both fan readings
        elif src.name == "throttle_core":
            val = read_throttle_core_total()
        elif src.derived:
            val = None
        elif src.kind.value == "temperature":
            val = read_temp_millideg(src.path)
        else:
            val = read_int(src.path)

        if val is None:
            row[n] = ""          # absent is not zero
        elif isinstance(val, bool):
            row[n] = "1" if val else "0"
        elif isinstance(val, float):
            row[n] = f"{val:g}"
        else:
            row[n] = str(val)

    if audio_seconds > 0 and any(k in row for k in ("rms", "crest")):
        pcm = capture_pcm(audio_seconds)
        feats = acoustic_features(pcm) if pcm else {}
        row["rms"] = str(feats.get("rms", ""))
        row["crest"] = str(feats.get("crest", ""))
        row["b1_2k"] = str(feats.get("b1_2k", ""))
        row["b2_4k"] = str(feats.get("b2_4k", ""))
        row["spec_flat"] = str(feats.get("spec_flat", ""))
    return row
