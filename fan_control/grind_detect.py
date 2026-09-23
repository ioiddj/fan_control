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
]


def _read_int(p: Path) -> int | None:
    try:
        return int(p.read_text().strip())
    except (OSError, ValueError):
        return None


def find_hwmon() -> Path | None:
    import glob

    for d in sorted(glob.glob(HWMON_GLOB)):
        try:
            name = (Path(d) / "name").read_text().strip()
        except OSError:
            continue
        if "dell_smm" in name or "i8k" in name:
            return Path(d)
    return None


def read_fan(hwmon: Path | None, idx: int) -> tuple[int, int]:
    if not hwmon:
        return 0, 0
    return (_read_int(hwmon / f"fan{idx}_input") or 0, _read_int(hwmon / f"pwm{idx}") or 0)


def read_temps() -> tuple[float | None, float | None]:
    import glob

    pkg = gpu = None
    for d in glob.glob(HWMON_GLOB):
        try:
            name = (Path(d) / "name").read_text().strip()
        except OSError:
            continue
        if name == "coretemp":
            best = None
            for tf in Path(d).glob("temp*_input"):
                v = _read_int(tf)
                if v is None:
                    continue
                c = v / 1000.0
                if 0 < c < 150 and (best is None or c > best):
                    best = c
            pkg = best
        elif name == "dell_smm":
            for lf in Path(d).glob("temp*_label"):
                try:
                    lab = lf.read_text().strip().lower()
                except OSError:
                    continue
                idx = lf.name[4:lf.name.index("_")]
                v = _read_int(Path(d) / f"temp{idx}_input")
                if v is None:
                    continue
                if lab == "gpu":
                    gpu = v / 1000.0
                elif lab == "cpu" and pkg is None:
                    pkg = v / 1000.0
    return pkg, gpu


# ── acoustic features (stdlib only; numpy optional for speed) ──────────────


def capture_pcm(seconds: float = 0.5, rate: int = 16000) -> bytes | None:
    """Capture mono S16_LE from default ALSA source via arecord (non-blocking-ish)."""
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".raw", delete=False) as tmp:
        path = tmp.name
    try:
        r = subprocess.run(
            [
                "arecord",
                "-q",
                "-f", "S16_LE",
                "-r", str(rate),
                "-c", "1",
                "-d", str(max(1, int(seconds))),
                "-t", "raw",
                path,
            ],
            capture_output=True,
            timeout=seconds + 3,
        )
        if r.returncode != 0:
            return None
        data = Path(path).read_bytes()
        return data if data else None
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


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
        pcm = capture_pcm(seconds=seconds)
        feats = acoustic_features(pcm or b"") if pcm else {}
        score, is_grind = thr.feed(rpm3, feats if pcm else None)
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
        }
        if out_csv:
            write_row(out_csv, row)
        snap = thr.snapshot() | {"label": label, "rpm3": rpm3, "pwm3": pwm3}
        try:
            STATE_PATH.write_text(json.dumps(snap, indent=2))
        except OSError:
            pass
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
    args = p.parse_args(argv)

    if args.refine:
        result = refine(read_rows(args.refine))
        print(json.dumps(result, indent=2))
        return 0

    thr = GrindDetector(acoustic_threshold=args.threshold)
    if args.once:
        hwmon = find_hwmon()
        rpm3, pwm3 = read_fan(hwmon, 3)
        pkg, gpu = read_temps()
        pcm = capture_pcm(seconds=args.seconds)
        feats = acoustic_features(pcm or b"") if pcm else {}
        score, grind = thr.feed(rpm3, feats if pcm else None)
        print(
            json.dumps(
                {
                    "rpm3": rpm3, "pwm3": pwm3, "pkg_c": pkg, "gpu_c": gpu,
                    "features": feats, "score": score, "grind": grind,
                    "label": args.label,
                }
            )
        )
        return 0

    run_monitor(args.out, args.label, args.interval, args.seconds, thr, args.offset)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
