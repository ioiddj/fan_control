"""Sensor collector for the grind/thermal study.

Read-only by construction: this module samples state and writes files. It
never writes to hwmon, the EC cooling level, or the intent store, so it is safe
to run beside the live enforcer and thermal guard.

One row per tick, extending the schema already used by ``data/exp_*.csv``
(``ts,label,pkg_c,cpu_c,gpu_c,rpm1,rpm3,pwm1,pwm3,en1,en3,lvl1,lvl3,load1``)
so older runs stay comparable, then adding the acoustic block and the fields
needed to tell a genuine precursor from a fan merely running faster.

Reliability notes that matter for the study:

* Tachometers lie on this machine. ``fan1_input`` has reported 7100-7300 rpm
  against a stated ``fan1_max`` of 3900, and ``fan3_input`` 4800 against 3500.
  Rows are therefore tagged with ``rpm3_implausible`` and the EC cooling level
  is kept as the authoritative actuator state.
* The EC cooling level is shared between the two fans (ISS-010), so ``lvl3``
  is not an independent GPU-fan control. ``lvl_shared`` records that fact in
  the data instead of leaving a future analyst to infer it.
* Acoustic features are gated on the mic actually producing samples. The path
  silently returned zero-length PCM for a long stretch (ISS-006); a silent mic
  must be distinguishable from a quiet fan, so ``audio_ok`` is a column.
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .paths import repo_root

#: Columns appended after the legacy exp_* schema, in order.
ACOUSTIC_COLUMNS = (
    "audio_ok",
    "rms",
    "crest",
    "band_1_2k",
    "band_2_4k",
    "spec_flat",
    "rpm3_implausible",
    "lvl_shared",
    "gpu_util_pct",
    "gpu_power_w",
    "guard_level",
    "throttle_pkg_delta",
    "note",
)

COLUMNS = (
    "ts",
    "label",
    "pkg_c",
    "cpu_c",
    "gpu_c",
    "rpm1",
    "rpm3",
    "pwm1",
    "pwm3",
    "en1",
    "en3",
    "lvl1",
    "lvl3",
    "load1",
) + ACOUSTIC_COLUMNS

THROTTLE_PKG = Path("/sys/devices/system/cpu/cpu0/thermal_throttle/package_throttle_count")
THROTTLE_CORE = Path("/sys/devices/system/cpu/cpu0/thermal_throttle/core_throttle_count")
GUARD_STATE = Path("/tmp/thermal_guard_state.json")
LEVEL_NODES = {1: Path("/sys/class/thermal/cooling_device23"), 3: Path("/sys/class/thermal/cooling_device24")}
#: fan3's own declared ceiling; readings above this are known-bogus.
FAN3_MAX_CLAIM = 3500


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def _read_float(path: Path) -> float | None:
    try:
        return float(path.read_text().strip())
    except (OSError, ValueError):
        return None


def _throttle_counters() -> tuple[int | None, int | None]:
    return _read_int(THROTTLE_PKG), _read_int(THROTTLE_CORE)


def _guard_level() -> int | None:
    try:
        return int(json.loads(GUARD_STATE.read_text())["level"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


_NVIDIA_CACHE: tuple[float, tuple[float | None, float | None]] | None = None
_NVIDIA_TTL = 2.0


def _nvidia() -> tuple[float | None, float | None]:
    """(utilisation %, power draw W). Absent on non-NVIDIA hosts -> (None, None)."""
    global _NVIDIA_CACHE
    now = time.monotonic()
    if _NVIDIA_CACHE is not None and (now - _NVIDIA_CACHE[0]) < _NVIDIA_TTL:
        return _NVIDIA_CACHE[1]
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,power.draw",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        result = (None, None)
        _NVIDIA_CACHE = (now, result)
        return result
    if out.returncode != 0 or not out.stdout.strip():
        result = (None, None)
        _NVIDIA_CACHE = (now, result)
        return result
    parts = [p.strip() for p in out.stdout.strip().splitlines()[0].split(",")]
    if len(parts) != 2:
        result = (None, None)
        _NVIDIA_CACHE = (now, result)
        return result
    try:
        result = (float(parts[0]), float(parts[1]))
    except ValueError:
        result = (None, None)
    _NVIDIA_CACHE = (now, result)
    return result


@dataclass
class Sample:
    """One observation. Mirrors a CSV row."""

    values: dict[str, str]

    def as_row(self) -> dict[str, str]:
        return dict(self.values)


def _blank_row(label: str, note: str = "") -> dict[str, str]:
    return {c: "" for c in COLUMNS} | {"ts": datetime.now(UTC).isoformat(), "label": label, "note": note}


def take_sample(hwmon: Path | None, label: str, *, audio_seconds: float = 0.0) -> Sample:
    """Read one full sample. Pure reads; writes nothing to hardware."""
    row = _blank_row(label)

    if hwmon is not None:
        for idx in (1, 3):
            rpm = _read_int(hwmon / f"fan{idx}_input")
            row[f"rpm{idx}"] = "" if rpm is None else str(rpm)
            pwm = _read_int(hwmon / f"pwm{idx}")
            row[f"pwm{idx}"] = "" if pwm is None else str(pwm)
            en = _read_int(hwmon / f"pwm{idx}_enable")
            row[f"en{idx}"] = "" if en is None else str(en)
        # Authoritative actuator state: the shared EC level. Note 0 is a real,
        # important value (both fans off) so it must not be coerced to "".
        for idx, node in LEVEL_NODES.items():
            lvl = _read_int(node / "cur_state")
            row[f"lvl{idx}"] = "" if lvl is None else str(lvl)
        row["lvl_shared"] = "1"  # one register behind both views (ISS-010)

    rpm3 = _read_int(hwmon / "fan3_input") if hwmon is not None else None
    row["rpm3_implausible"] = "1" if (rpm3 is not None and rpm3 > FAN3_MAX_CLAIM) else "0"

    from .grind_detect import acoustic_features, capture_pcm, read_fan, read_temps

    pkg, gpu_c = read_temps()
    row["pkg_c"] = "" if pkg is None else str(pkg)
    row["cpu_c"] = "" if pkg is None else str(pkg)
    row["gpu_c"] = "" if gpu_c is None else str(gpu_c)
    _rpm1, _duty1 = read_fan(hwmon, 1)

    row["load1"] = str(os.getloadavg()[0])
    util, power = _nvidia()
    row["gpu_util_pct"] = "" if util is None else str(util)
    row["gpu_power_w"] = "" if power is None else str(power)
    guard = _guard_level()
    row["guard_level"] = "" if guard is None else str(guard)
    # throttle_pkg_delta is filled by Collector.tick() from the delta between
    # successive samples (or left blank when the counter is unavailable).

    if audio_seconds > 0:
        pcm = capture_pcm(audio_seconds)
        if pcm:
            feats = acoustic_features(pcm)
            row["audio_ok"] = "1"
            for k in ("rms", "crest", "band_1_2k", "band_2_4k", "spec_flat"):
                if k in feats:
                    row[k] = str(feats[k])
        else:
            # Distinguish "no mic data" from "a genuinely quiet fan".
            row["audio_ok"] = "0"
            row["note"] = (row["note"] + " audio_capture_failed").strip()

    return Sample(values=row)


def manifest(repo: Path) -> dict[str, object]:
    """Reproducibility record. A run without this is not a result."""
    commit = ""
    try:
        commit = subprocess.run(
            ["fossil", "info", "-b", "trunk"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = ""
    try:
        kernel = subprocess.run(
            ["uname", "-r"], capture_output=True, text=True, timeout=5, check=False
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        kernel = ""
    return {
        "created_utc": datetime.now(UTC).isoformat(),
        "fossil_trunk": commit,
        "kernel": kernel,
        "machine": _read_str("/sys/class/dmi/id/product_name"),
        "ambient_c": _read_str_or_none("/sys/class/hwmon/hwmon3/temp1_input"),
        "hwmon": "hwmon3 (dell_smm)",
        "shared_ec_level": True,
        "tachometer_caveat": "fan1/fan3 have reported above-max values; see rpm3_implausible",
        "schema_columns": list(COLUMNS),
    }


def _read_str(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return "unknown"


def _read_str_or_none(path: str) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


class Collector:
    """Append rows to a dated CSV and write a run manifest beside it."""

    def __init__(self, repo: Path, label: str, *, audio_seconds: float = 0.5) -> None:
        self.repo = repo
        self.label = label
        self.audio_seconds = audio_seconds
        self.out_dir = repo / "data"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.csv_path = self.out_dir / f"collect_{stamp}_{label}.csv"
        self.manifest_path = self.out_dir / f"collect_{stamp}_{label}.manifest.json"
        self.manifest_path.write_text(json.dumps(manifest(repo), indent=2) + "\n")
        self._fh = self.csv_path.open("w", newline="", encoding="utf-8")
        self._w = csv.DictWriter(self._fh, fieldnames=list(COLUMNS), extrasaction="ignore")
        self._w.writeheader()
        self._fh.flush()
        self._prev_pkg_throttle = _throttle_counters()[0]

    def tick(self, hwmon: Path | None) -> Sample:
        s = take_sample(hwmon, self.label, audio_seconds=self.audio_seconds)
        # Real delta rather than a placeholder: throttle events are the strongest
        # ground-truth label of "this machine was too hot".
        pkg_now = _throttle_counters()[0]
        if pkg_now is not None and self._prev_pkg_throttle is not None:
            s.values["throttle_pkg_delta"] = str(pkg_now - self._prev_pkg_throttle)
        if pkg_now is not None:
            self._prev_pkg_throttle = pkg_now
        self._w.writerow({c: s.values.get(c, "") for c in COLUMNS})
        self._fh.flush()
        return s

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> "Collector":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def main(argv: list[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--label", default="idle", help="condition label for every row")
    p.add_argument("--interval", type=float, default=5.0)
    p.add_argument("--count", type=int, default=10, help="samples to take")
    p.add_argument("--audio-seconds", type=float, default=0.5, help="0 disables audio")
    p.add_argument("--repo", default=str(repo_root()))
    a = p.parse_args(argv)

    repo = Path(a.repo).resolve()
    from .grind_detect import find_hwmon

    hwmon = find_hwmon()
    if hwmon is None:
        print("no dell_smm hwmon found; rows will be empty", file=sys.stderr)

    with Collector(repo, a.label, audio_seconds=a.audio_seconds) as col:
        print(f"writing {col.csv_path}", flush=True)
        for i in range(a.count):
            s = col.tick(hwmon)
            print(
                f"  {i + 1}/{a.count} pkg={s.values.get('pkg_c')} gpu={s.values.get('gpu_c')} "
                f"rpm1={s.values.get('rpm1')} rpm3={s.values.get('rpm3')} "
                f"lvl={s.values.get('lvl1')} audio_ok={s.values.get('audio_ok')} "
                f"rms={s.values.get('rms')}",
                flush=True,
            )
            if i + 1 < a.count:
                time.sleep(max(0.1, a.interval))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
