#!/usr/bin/env python3
"""fan-sample — append one row of fan/thermal state as CSV/JSONL.

Built for agents: stable schema, no prose, safe to call every loop.

Usage:
  fan-sample                      # print one CSV row to stdout (header if new)
  fan-sample --json               # one JSON object
  fan-sample --loop 30 --interval 1   # sample N times
  fan-sample --out /tmp/run1.csv  # append rows (creates with header)
  fan-sample --label exp_a        # tag column for experiments

Exit codes: 0 ok, 1 hw missing, 2 write error.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HWMON_GLOB = "/sys/class/hwmon/hwmon*"
COOLING_GLOB = "/sys/class/thermal/cooling_device*"
FIELDS = [
    "ts", "label",
    "pkg_c", "cpu_c", "gpu_c",
    "rpm1", "rpm3", "pwm1", "pwm3", "en1", "en3",
    "lvl1", "lvl3",
    "load1",
]

_COOLING_CACHE: dict[int, Path | None] = {}
_PKG_TEMP_PATH: Path | None | bool = False


def _read_int(p: Path) -> int | None:
    try:
        return int(p.read_text().strip())
    except (OSError, ValueError):
        return None


def find_hwmon() -> Path | None:
    import glob
    for d in sorted(glob.glob(HWMON_GLOB)):
        name_p = Path(d) / "name"
        try:
            name = name_p.read_text().strip()
        except OSError:
            continue
        if "dell_smm" in name or "i8k" in name:
            return Path(d)
    return None


def cooling_level(fan_index: int) -> int | None:
    import glob
    cached = _COOLING_CACHE.get(fan_index)
    if cached is not None:
        if cached.exists():
            return _read_int(cached / "cur_state")
        _COOLING_CACHE.pop(fan_index, None)
    for d in sorted(glob.glob(COOLING_GLOB)):
        p = Path(d)
        t = p / "type"
        try:
            if t.read_text().strip() == f"dell-smm-fan{fan_index}":
                _COOLING_CACHE[fan_index] = p
                return _read_int(p / "cur_state")
        except OSError:
            continue
    return None


def _find_package_temp_path() -> Path | None:
    global _PKG_TEMP_PATH
    if _PKG_TEMP_PATH is not False:
        return _PKG_TEMP_PATH  # type: ignore[return-value]
    import glob
    for d in sorted(glob.glob(HWMON_GLOB)):
        base = Path(d)
        try:
            if (base / "name").read_text().strip() != "coretemp":
                continue
        except OSError:
            continue
        for label in base.glob("temp*_label"):
            try:
                if label.read_text().strip() == "Package id 0":
                    _PKG_TEMP_PATH = label.with_name(label.name.replace("_label", "_input"))
                    return _PKG_TEMP_PATH  # type: ignore[return-value]
            except OSError:
                continue
    _PKG_TEMP_PATH = None
    return None


def package_c() -> float | None:
    path = _find_package_temp_path()
    if path is not None:
        val = _read_int(path)
        if val is not None:
            return val / 1000.0
    # fallback for unusual systems
    try:
        out = subprocess.check_output(
            ["sensors", "-A", "coretemp-isa-0000"],
            text=True, stderr=subprocess.DEVNULL, timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"Package id 0:\s*\+?([\d.]+)", out)
    return float(m.group(1)) if m else None


def load1() -> float | None:
    try:
        return os.getloadavg()[0]
    except OSError:
        return None


def sample(label: str = "") -> dict:
    hw = find_hwmon()
    lvl1 = cooling_level(1)
    lvl3 = cooling_level(3)
    pkg = package_c()
    row = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "label": label,
        "pkg_c": pkg,
        "cpu_c": None,
        "gpu_c": None,
        "rpm1": None, "rpm3": None,
        "pwm1": None, "pwm3": None,
        "en1": None, "en3": None,
        "lvl1": lvl1,
        "lvl3": lvl3,
        "load1": load1(),
    }
    if hw:
        row["rpm1"] = _read_int(hw / "fan1_input")
        row["rpm3"] = _read_int(hw / "fan3_input")
        row["pwm1"] = _read_int(hw / "pwm1")
        row["pwm3"] = _read_int(hw / "pwm3")
        row["en1"] = _read_int(hw / "pwm1_enable")
        row["en3"] = _read_int(hw / "pwm3_enable")
        # dell_smm temps if labeled
        for i in (1, 2, 3, 6):
            lab = hw / f"temp{i}_label"
            val = hw / f"temp{i}_input"
            if not lab.exists() or not val.exists():
                continue
            try:
                name = lab.read_text().strip().lower()
                t = _read_int(val)
                if t is None:
                    continue
                c = t / 1000.0
                if name == "cpu":
                    row["cpu_c"] = c
                elif name == "gpu":
                    row["gpu_c"] = c
            except OSError:
                pass
    return row


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        for r in rows:
            w.writerow(r)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json", action="store_true", help="emit JSON object")
    p.add_argument("--out", type=Path, help="append CSV to this path")
    p.add_argument("--loop", type=int, default=1, help="sample N times")
    p.add_argument("--interval", type=float, default=1.0, help="seconds between samples")
    p.add_argument("--label", default="", help="tag column")
    args = p.parse_args(argv)

    rows: list[dict] = []
    for i in range(max(1, args.loop)):
        rows.append(sample(args.label))
        if i + 1 < args.loop:
            time.sleep(max(0.0, args.interval))

    if args.out:
        try:
            write_csv(args.out, rows)
        except OSError as e:
            print(f"fan-sample: write failed: {e}", file=sys.stderr)
            return 2

    if args.json:
        for r in rows:
            print(json.dumps(r, sort_keys=True))
    else:
        if not args.out:
            # single-row CSV to stdout
            import io
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
            sys.stdout.write(buf.getvalue())
        else:
            print(f"wrote {len(rows)} rows -> {args.out}", file=sys.stderr)

    if rows and rows[0]["rpm1"] is None and rows[0]["rpm3"] is None:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
