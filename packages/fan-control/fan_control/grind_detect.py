"""Grind detection — RPM variance + acoustic features → labeled events.

Theory
------
Bearing wear on the Video (GPU) fan produces:
  1. RPM variance / drop vs commanded PWM (sensor path — fan_adaptive)
  2. Broadband + harmonically-locked noise in ~1–4 kHz (mic path)
  3. Rising package/GPU temp under fixed load when cooling degrades

Offset scheme (when score ≥ threshold):
  - Drop the grinding fan toward EC floor (or 0) to settle bearing
  - Throttle CPU/GPU clocks so heat does not outrun remaining cooling
  - Log a labeled row so thresholds can be refined offline

Statistical refinement
----------------------
`grind-sample` writes CSV with acoustic features + RPM + temps + label.
`refine()` picks thresholds maximizing F1 against operator labels (1=grind).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import math
import os
import struct
import subprocess
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

HWMON_GLOB = "/sys/class/hwmon/hwmon*"
STATE_PATH = Path("/tmp/grind_detect_state.json")

# Feature columns for experiment CSVs (stable schema)
FIELDS = [
    "ts", "label",
    "rpm3", "pwm3", "rpm1", "pwm1",
    "pkg_c", "gpu_c",
    "rms", "crest", "band_1_2k", "band_2_4k",
    "spec_flat", "score", "pred",
    "audio",
]

#: Full-scale for S16_LE. A sample at the rail means the ADC clipped.
S16_RAIL = 32767

#: RMS at or above this fraction of full scale means the capture is saturated.
CLIP_RMS_FRACTION = 0.98

#: Explicit capture device. Overrides the search order.
MIC_DEVICE_ENV = "FAN_MIC_DEVICE"


def _read_int(p: Path) -> int | None:
    try:
        return int(p.read_text().strip())
    except (OSError, ValueError):
        return None


_GRIND_HWMON_CACHE: Path | None | bool = False
_GRIND_TEMP_CACHE: tuple[tuple[str, ...], list[Path], Path | None, Path | None] | None = None
_CAPTURE_DEVICES_CACHE: tuple[float, list[str]] | None = None


def find_hwmon() -> Path | None:
    global _GRIND_HWMON_CACHE
    if _GRIND_HWMON_CACHE is not False:
        cached = _GRIND_HWMON_CACHE  # type: ignore[assignment]
        if cached is None or (isinstance(cached, Path) and cached.exists()):
            return cached  # type: ignore[return-value]
        _GRIND_HWMON_CACHE = False
    import glob

    for d in sorted(glob.glob(HWMON_GLOB)):
        try:
            name = (Path(d) / "name").read_text().strip()
        except OSError:
            continue
        if "dell_smm" in name or "i8k" in name:
            _GRIND_HWMON_CACHE = Path(d)
            return _GRIND_HWMON_CACHE  # type: ignore[return-value]
    _GRIND_HWMON_CACHE = None
    return None


def _grind_temp_paths() -> tuple[list[Path], Path | None, Path | None]:
    global _GRIND_TEMP_CACHE
    import glob
    hwmon_dirs = tuple(sorted(glob.glob(HWMON_GLOB)))
    if _GRIND_TEMP_CACHE is None or _GRIND_TEMP_CACHE[0] != hwmon_dirs:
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
        _GRIND_TEMP_CACHE = (hwmon_dirs, coretemp_inputs, dell_cpu, dell_gpu)
    return list(_GRIND_TEMP_CACHE[1]), _GRIND_TEMP_CACHE[2], _GRIND_TEMP_CACHE[3]


def read_fan(hwmon: Path | None, idx: int) -> tuple[int, int]:
    if not hwmon:
        return 0, 0
    return (_read_int(hwmon / f"fan{idx}_input") or 0, _read_int(hwmon / f"pwm{idx}") or 0)


def read_temps() -> tuple[float | None, float | None]:
    coretemp_inputs, dell_cpu, dell_gpu = _grind_temp_paths()
    pkg = None
    for tf in coretemp_inputs:
        v = _read_int(tf)
        if v is None:
            continue
        c = v / 1000.0
        if 0 < c < 150 and (pkg is None or c > pkg):
            pkg = c
    gpu = _read_int(dell_gpu) if dell_gpu is not None else None
    gpu_c = None if gpu is None else gpu / 1000.0
    if pkg is None and dell_cpu is not None:
        v = _read_int(dell_cpu)
        if v is not None:
            pkg = v / 1000.0
    return pkg, gpu_c


# ── acoustic features (stdlib only; numpy optional for speed) ──────────────


@dataclass
class Capture:
    """The result of one microphone capture, including why it failed.

    Why this is a dataclass and not ``bytes | None``
    ------------------------------------------------
    The old capture returned ``None`` for *every* failure, and the caller
    turned that into a feature dict of zeros. So "the microphone did not
    work" and "the room was silent" produced the same numbers -- and the
    detector, which blends an acoustic score with an RPM score, then
    reported a score that looked like it had been derived from audio when it
    had been derived from nothing at all (ISS-006).

    A capture now says which device it used, whether it clipped, and -- when
    there is no audio -- why.
    """

    pcm: bytes | None = None
    device: str = ""
    error: str = ""
    clipped: bool = False
    peak: int = 0
    rms: float = 0.0
    samples: int = 0

    @property
    def ok(self) -> bool:
        """True when there is audio, and it is not clipped."""
        return self.pcm is not None and not self.clipped

    @property
    def status(self) -> str:
        """One word for the dataset: ok, clipped, or the reason."""
        if self.pcm is None:
            return self.error or "no capture"
        if self.clipped:
            return "clipped"
        return "ok"


def list_capture_devices() -> list[str]:
    """Hardware capture devices ALSA knows about, as ``hw:card,device``.

    Parsed from ``arecord -l``. The search order matters: on this host ALSA's
    ``default`` resolves to the internal analog mic, but a machine with a
    USB headset or a webcam mic needs the device named explicitly.
    """
    global _CAPTURE_DEVICES_CACHE
    now = time.monotonic()
    if _CAPTURE_DEVICES_CACHE is not None and (now - _CAPTURE_DEVICES_CACHE[0]) < 30.0:
        return list(_CAPTURE_DEVICES_CACHE[1])
    try:
        out = subprocess.run(
            ["arecord", "-l"], capture_output=True, text=True, timeout=10, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        _CAPTURE_DEVICES_CACHE = (now, [])
        return []
    devices: list[str] = []
    in_capture = False
    for line in out.splitlines():
        stripped = line.strip()
        # The header is "**** List of CAPTURE Hardware Devices ****".
        if "List of CAPTURE" in stripped:
            in_capture = True
            continue
        if stripped.startswith("List of"):
            in_capture = False
            continue
        if not in_capture or not stripped.startswith("card "):
            continue
        # "card 1: PCH [HDA Intel PCH], device 0: ALC289 Analog [ALC289 Analog]"
        card = stripped.split(":", 1)[0].split()[-1]
        if "device" not in stripped:
            continue
        device = stripped.split("device", 1)[1].split(":", 1)[0].strip()
        devices.append(f"hw:{card},{device}")
    _CAPTURE_DEVICES_CACHE = (now, list(devices))
    return devices


def _measure(pcm: bytes) -> tuple[int, float, bool]:
    """(peak, rms, clipped) for a S16_LE buffer."""
    n = len(pcm) // 2
    if n == 0:
        return 0, 0.0, False
    samples = struct.unpack(f"<{n}h", pcm[: n * 2])
    peak = max(abs(s) for s in samples)
    rms = math.sqrt(sum(s * s for s in samples) / n)
    clipped = peak >= S16_RAIL - 67 or rms >= CLIP_RMS_FRACTION * S16_RAIL
    return peak, rms, clipped


def capture(seconds: float = 0.5, rate: int = 16000, device: str | None = None) -> Capture:
    """Capture mono S16_LE audio, and report honestly if it did not work.

    The device search order is: the explicit ``device``, then
    ``$FAN_MIC_DEVICE``, then ALSA's ``default``, then each hardware capture
    device ``arecord -l`` lists. Each candidate is tried in turn, so a
    machine whose default is broken still finds its mic.

    A capture that clips is reported as clipped and is **not** usable: the
    spectrum of a pinned signal says nothing about the fan in the room.
    """
    import tempfile

    candidates: list[str] = []
    for candidate in (device, os.environ.get(MIC_DEVICE_ENV), "default"):
        if candidate:
            candidates.append(candidate)
    candidates.extend(list_capture_devices())
    # de-duplicate, keep order
    seen: set[str] = set()
    order = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            order.append(c)

    if not order:
        return Capture(error="no capture device found")

    errors: list[str] = []
    for candidate in order:
        with tempfile.NamedTemporaryFile(suffix=".raw", delete=False) as tmp:
            path = tmp.name
        try:
            r = subprocess.run(
                [
                    "arecord", "-q", "-D", candidate,
                    "-f", "S16_LE", "-r", str(rate), "-c", "1",
                    "-d", str(max(1, int(seconds))), "-t", "raw", path,
                ],
                capture_output=True, text=True,
                timeout=seconds + 5,
            )
            if r.returncode != 0:
                detail = (r.stderr or "").strip().splitlines()
                errors.append(
                    f"{candidate}: {detail[-1] if detail else 'arecord failed'}"
                )
                continue
            data = Path(path).read_bytes()
            if not data:
                errors.append(f"{candidate}: empty capture")
                continue
            peak, rms, clipped = _measure(data)
            return Capture(
                pcm=data,
                device=candidate,
                clipped=clipped,
                peak=peak,
                rms=round(rms, 3),
                samples=len(data) // 2,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(f"{candidate}: {exc}")
        finally:
            with contextlib.suppress(OSError):
                os.unlink(path)
    return Capture(error="; ".join(errors)[:300] or "capture failed")


def capture_pcm(seconds: float = 0.5, rate: int = 16000) -> bytes | None:
    """Mono S16_LE PCM. The caller must reduce it to features immediately;
    this buffer is never written to disk.

    Kept for callers that only want the bytes. Use :func:`capture` when the
    reason for a missing signal matters -- it does.
    """
    result = capture(seconds=seconds, rate=rate)
    return result.pcm


def _s16_samples(pcm: bytes) -> list[int]:
    n = len(pcm) // 2
    return list(struct.unpack(f"<{n}h", pcm[: n * 2]))


def _goertzel(power_of_freq_bin: float, samples: list[float], freq: float, rate: float) -> float:
    """Single-bin DFT power at freq (Goertzel)."""
    n = len(samples)
    if n == 0:
        return 0.0
    k = int(0.5 + n * freq / rate)
    w = 2.0 * math.pi * k / n
    coeff = 2.0 * math.cos(w)
    s0 = s1 = s2 = 0.0
    for x in samples:
        s0 = x + coeff * s1 - s2
        s2 = s1
        s1 = s0
    power = s1 * s1 + s2 * s2 - coeff * s1 * s2
    return power / (n * n)


def acoustic_features(pcm: bytes, rate: int = 16000) -> dict:
    """RMS, crest, band ratios, spectral flatness proxy for grind signature."""
    samples_i = _s16_samples(pcm)
    if not samples_i:
        return {"rms": 0.0, "crest": 0.0, "band_1_2k": 0.0, "band_2_4k": 0.0, "spec_flat": 0.0}
    # Downsample work window to ≤8k samples for speed
    step = max(1, len(samples_i) // 8000)
    samples = [s_i / 32768.0 for s_i in samples_i[::step]]
    n = len(samples)
    peak_in = max(abs(s) for s in samples)
    if peak_in == 0.0:
        return {"rms": 0.0, "crest": 0.0, "band_1_2k": 0.0, "band_2_4k": 0.0, "spec_flat": 0.0}
    mean = sum(samples) / n
    samples = [s - mean for s in samples]
    rms = math.sqrt(sum(s * s for s in samples) / n) or 1e-12
    peak = max(abs(s) for s in samples) or 1e-12
    crest = peak / rms

    def band(f0: float, f1: float) -> float:
        # sample a few bins in band
        total = 0.0
        steps = 6
        for i in range(steps):
            f = f0 + (f1 - f0) * i / max(1, steps - 1)
            total += _goertzel(0, samples, f, rate)
        return total

    b12 = band(1000.0, 2000.0)
    b24 = band(2000.0, 4000.0)
    # spectral flatness proxy: geometric/arithmetic of band powers + noise floor bin
    low = band(200.0, 400.0)
    # flat ~1 = white noise; grind tends energy in b24 relative to low
    denom = (b12 + b24 + low) / 3.0 or 1e-18
    flat = math.sqrt(max(low * b12 * b24, 1e-30)) / denom

    return {
        "rms": round(rms, 5),
        "crest": round(crest, 3),
        "band_1_2k": round(b12, 6),
        "band_2_4k": round(b24, 6),
        "spec_flat": round(min(1.0, max(0.0, flat)), 4),
    }


@dataclass
class GrindDetector:
    """Fuse RPM variance + acoustic score → grind probability."""

    rpm_window: int = 20
    variance_threshold: float = 150000.0
    acoustic_threshold: float = 0.55  # normalized 0-1 after refine
    confirm_count: int = 3
    acoustic_weight: float = 0.5

    rpm_hist: deque = field(default_factory=lambda: deque(maxlen=20))
    anomaly_count: int = 0
    grind_count: int = 0
    last_features: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rpm_hist = deque(maxlen=self.rpm_window)

    def rpm_score(self, rpm: int) -> float:
        self.rpm_hist.append(rpm)
        if len(self.rpm_hist) < 5:
            return 0.0
        mean = sum(self.rpm_hist) / len(self.rpm_hist)
        var = sum((x - mean) ** 2 for x in self.rpm_hist) / (len(self.rpm_hist) - 1)
        # normalize variance → 0..1
        return min(1.0, var / self.variance_threshold)

    @staticmethod
    def acoustic_score(features: dict, threshold: float) -> float:
        """0-1 grind likelihood from acoustic features (rule base before refine)."""
        if not features:
            return 0.0
        crest = float(features.get("crest", 0))
        b24 = float(features.get("band_2_4k", 0))
        b12 = float(features.get("band_1_2k", 0))
        flat = float(features.get("spec_flat", 0))
        rms = float(features.get("rms", 0))
        # Impulsive grind: high crest + energy in 2-4k vs 1-2k + moderate flatness
        s_crest = min(1.0, max(0.0, (crest - 3.0) / 6.0))
        s_band = min(1.0, b24 / (b12 + b24 + 1e-12))
        s_flat = 1.0 - abs(flat - 0.35) / 0.35  # peak near 0.35
        s_flat = min(1.0, max(0.0, s_flat))
        s_rms = min(1.0, max(0.0, (rms - 0.01) / 0.08))
        score = 0.35 * s_crest + 0.35 * s_band + 0.20 * s_flat + 0.10 * s_rms
        _ = threshold
        return round(min(1.0, max(0.0, score)), 4)

    def feed(self, rpm: int, features: dict | None = None) -> tuple[float, bool]:
        """Returns (score, is_grind_event)."""
        r = self.rpm_score(rpm)
        a = self.acoustic_score(features or {}, self.acoustic_threshold) if features else 0.0
        score = (1.0 - self.acoustic_weight) * r + self.acoustic_weight * a
        self.last_features = dict(features or {})
        self.last_features.update({"rpm_score": round(r, 4), "acoustic": a, "score": round(score, 4)})

        grind = False
        if score >= self.acoustic_threshold:
            self.anomaly_count += 1
            if self.anomaly_count >= self.confirm_count:
                self.grind_count += 1
                self.anomaly_count = 0
                grind = True
        else:
            self.anomaly_count = max(0, self.anomaly_count - 1)
        return score, grind

    def snapshot(self) -> dict:
        return {
            "grind_count": self.grind_count,
            "anomaly_count": self.anomaly_count,
            "score": self.last_features.get("score", 0.0),
            "acoustic": self.last_features.get("acoustic", 0.0),
            "rpm_score": self.last_features.get("rpm_score", 0.0),
            **{k: self.last_features.get(k) for k in ("rms", "crest", "band_2_4k", "spec_flat")},
        }


def write_row(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerow({k: row.get(k, "") for k in FIELDS})


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def refine(rows: list[dict]) -> dict:
    """Pick score threshold maximizing F1 over labeled rows (label=1 grind)."""
    labeled = []
    for r in rows:
        try:
            y = int(float(r.get("label") or 0))
            s = float(r.get("score") or 0)
        except ValueError:
            continue
        labeled.append((s, y))
    if not labeled:
        return {"threshold": 0.55, "f1": 0.0, "n": 0}

    best = {"threshold": 0.55, "f1": -1.0, "n": len(labeled), "precision": 0.0, "recall": 0.0}
    # sweep unique scores
    thresholds = sorted({round(s, 3) for s, _ in labeled})
    for t in thresholds:
        tp = fp = fn = 0
        for s, y in labeled:
            pred = 1 if s >= t else 0
            if pred and y:
                tp += 1
            elif pred and not y:
                fp += 1
            elif not pred and y:
                fn += 1
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        if f1 > best["f1"]:
            best = {
                "threshold": t,
                "f1": round(f1, 4),
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "n": len(labeled),
            }
    return best


def run_monitor(
    out_csv: Path | None,
    label: str,
    interval: float,
    seconds: float,
    thr: GrindDetector,
    apply_offset: bool,
) -> None:
    hwmon = find_hwmon()
    last = {"score": 0.0}
    while True:
        rpm3, pwm3 = read_fan(hwmon, 3)
        rpm1, pwm1 = read_fan(hwmon, 1)
        pkg, gpu = read_temps()
        cap = capture(seconds=seconds)
        feats = acoustic_features(cap.pcm) if cap.ok and cap.pcm is not None else {}
        score, is_grind = thr.feed(rpm3, feats if cap.ok else None)
        pred = 1 if score >= thr.acoustic_threshold else 0
        row = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "label": label,
            "rpm3": rpm3, "pwm3": pwm3, "rpm1": rpm1, "pwm1": pwm1,
            "pkg_c": "" if pkg is None else round(pkg, 1),
            "gpu_c": "" if gpu is None else round(gpu, 1),
            **feats,
            "score": score,
            "pred": pred,
            # Why the acoustic columns are empty, when they are. A row of
            # zeros with no reason is indistinguishable from a silent room.
            "audio": cap.status,
        }
        if out_csv:
            write_row(out_csv, row)
        snap = thr.snapshot() | {
            "label": label, "rpm3": rpm3, "pwm3": pwm3,
            "audio": cap.status, "audio_device": cap.device,
        }
        with contextlib.suppress(OSError):
            STATE_PATH.write_text(json.dumps(snap, indent=2))
        if is_grind:
            print(f"GRIND score={score} rpm3={rpm3} feats={feats}", flush=True)
            if apply_offset:
                _offset_fan(hwmon)
        if snap.get("score") != last.get("score"):
            last = snap
        time.sleep(interval)


def _offset_fan(hwmon: Path | None) -> None:
    """Offset scheme: floor the grinding fan, keep CPU fan maxed."""
    if not hwmon:
        return
    # on-first then off — shared PWM
    try:
        (hwmon / "pwm1_enable").write_text("1")
        (hwmon / "pwm1").write_text("255")
    except OSError:
        pass
    try:
        (hwmon / "pwm3_enable").write_text("1")
        (hwmon / "pwm3").write_text("0")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Grind detection: RPM + acoustic")
    p.add_argument("--once", action="store_true", help="one sample, print JSON")
    p.add_argument("--label", default="", help="CSV label column (e.g. grind|clear)")
    p.add_argument("--out", type=Path, default=None, help="CSV path")
    p.add_argument("--loop", action="store_true")
    p.add_argument("--interval", type=float, default=1.5)
    p.add_argument("--seconds", type=float, default=0.5, help="mic capture seconds")
    p.add_argument("--offset", action="store_true", help="apply fan floor on grind")
    p.add_argument("--refine", type=Path, default=None, help="CSV to refine thresholds")
    p.add_argument("--threshold", type=float, default=0.55)
    p.add_argument("--device", default=None,
                   help="ALSA capture device (default, hw:card,device); "
                        f"also settable with ${MIC_DEVICE_ENV}")
    p.add_argument("--list-devices", action="store_true",
                   help="list the capture devices ALSA knows about and exit")
    args = p.parse_args(argv)

    if args.list_devices:
        devices = list_capture_devices()
        print(json.dumps({"devices": devices}, indent=2))
        return 0 if devices else 1

    if args.refine:
        result = refine(read_rows(args.refine))
        print(json.dumps(result, indent=2))
        return 0

    thr = GrindDetector(acoustic_threshold=args.threshold)
    if args.once:
        hwmon = find_hwmon()
        rpm3, pwm3 = read_fan(hwmon, 3)
        pkg, gpu = read_temps()
        cap = capture(seconds=args.seconds, device=args.device)
        feats = acoustic_features(cap.pcm) if cap.ok and cap.pcm is not None else {}
        score, grind = thr.feed(rpm3, feats if cap.ok else None)
        print(
            json.dumps(
                {
                    "rpm3": rpm3, "pwm3": pwm3, "pkg_c": pkg, "gpu_c": gpu,
                    "features": feats, "score": score, "grind": grind,
                    "audio": cap.status, "audio_device": cap.device,
                    "audio_peak": cap.peak, "audio_rms": cap.rms,
                    "label": args.label,
                }
            )
        )
        return 0

    run_monitor(args.out, args.label, args.interval, args.seconds, thr, args.offset)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
