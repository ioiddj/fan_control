"""Collect one panel snapshot: temps, RPM, thermal-guard level, trend, label."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, is_dataclass
from pathlib import Path
from typing import Any

from . import intent

from fan_control.label_format import (
    DEFAULT_LABEL_TEMPLATE,
    c_to_display,
    health_light,
    meter_fill,
    render_label,
    trend_of,
    unit_label,
)

THERMAL_STATE_PATH = Path("/tmp/thermal_guard_state.json")
GRIND_STATE_PATH = Path("/tmp/grind_detect_state.json")
DEFAULT_HISTORY_PATH = Path("/tmp/fan_control_trend.json")


def desired_path() -> Path:
    """The intent file actually in force, for display purposes.

    This used to be a third copy of the candidate list, hardcoded to the
    legacy home file -- the one ``fan-enforcer.service`` does not read. The
    panel therefore showed intent the machine was not holding. ``intent``
    owns the order now (ISS-013).
    """
    return intent.active_path() or intent.INTENT_PATH


HISTORY_MAX = 30
DEFAULT_MAX_RPM = 8000
METER_SEGMENTS = 5

# Fixed fan map on m15 R2
FAN_CPU = 1
FAN_GPU = 3


@dataclass(frozen=True)
class FanMeter:
    """One fan row for the popover speed meter."""

    index: int
    label: str
    rpm: int
    pct_rpm: int
    segments: int
    health: str


@dataclass(frozen=True)
class PanelState:
    """Full panel snapshot consumed by the Cinnamon applet."""

    ts: float
    pkg_c: float | None
    gpu_c: float | None
    unit: str
    level: int
    apply_ok: bool | None
    actions: dict
    trend: str
    health: str
    fans: list[FanMeter]
    gpu_fan_on: bool
    grind_score: float | None
    label: str
    tokens: dict


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _append_history(path: Path, pkg_c: float | None) -> list[float]:
    samples: list[float] = []
    existing = _read_json(path)
    if existing and isinstance(existing.get("samples"), list):
        samples = [float(s) for s in existing["samples"] if isinstance(s, (int, float))]
    if pkg_c is not None:
        samples.append(float(pkg_c))
        samples = samples[-HISTORY_MAX:]
    payload = {"samples": samples}
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(json.dumps(payload))
        os.replace(tmp, path)
    except OSError:
        pass
    return samples


def _trend_samples(path: Path) -> list[float]:
    existing = _read_json(path)
    if not existing or not isinstance(existing.get("samples"), list):
        return []
    return [float(s) for s in existing["samples"] if isinstance(s, (int, float))]


def _fan_health(rpm: int, *, desired_off: bool | None) -> str:
    if desired_off is True:
        # Holding off: floor RPM is expected (green if spinning at all or 0).
        return "green"
    if rpm <= 0:
        return "red"
    if rpm < 1000:
        return "yellow"
    return "green"


def _gpu_fan_on(desired: dict[str, Any] | None) -> bool | None:
    if not desired:
        return None
    fans = desired.get("fans")
    if not isinstance(fans, dict):
        return None
    entry = fans.get(str(FAN_GPU)) or fans.get(FAN_GPU)
    if not isinstance(entry, dict):
        return None
    return not bool(entry.get("off", False))


def _read_fans() -> dict[int, tuple[str, int]]:
    """Return {index: (label, rpm)} from hwmon (RPM is ground truth).

    Reads only the fan sysfs nodes needed by the panel instead of a full
    hardware discover (which also scans every temperature sensor system-wide).
    """
    import glob
    from pathlib import Path

    try:
        from fan_control.hardware import HWMON_GLOB, _read_int, _read_str
    except Exception:
        return {}

    out: dict[int, tuple[str, int]] = {}
    try:
        for hwmon_dir in sorted(glob.glob(HWMON_GLOB)):
            base = Path(hwmon_dir)
            name = _read_str(base / "name") or ""
            if "dell_smm" not in name and "i8k" not in name:
                continue
            for i in (1, 3):
                if not (base / f"fan{i}_input").exists():
                    continue
                label = _read_str(base / f"fan{i}_label") or f"Fan {i}"
                rpm = _read_int(base / f"fan{i}_input") or 0
                out[i] = (label, int(rpm))
            break
    except Exception:
        return {}
    return out


def collect_panel_state(
    *,
    template: str = DEFAULT_LABEL_TEMPLATE,
    unit: str = "c",
    history_path: Path | None = None,
) -> PanelState:
    """One snapshot for the panel applet (temps, RPM, guard, trend, label)."""
    unit_key = unit.strip().lower()
    unit_label(unit_key)  # validate early

    hist_path = history_path or DEFAULT_HISTORY_PATH
    thermal = _read_json(THERMAL_STATE_PATH)
    grind = _read_json(GRIND_STATE_PATH)
    desired = _read_json(desired_path())

    pkg_c: float | None = None
    gpu_c: float | None = None
    level = 0
    apply_ok: bool | None = None
    actions: dict = {}
    if thermal is not None:
        pkg_raw = thermal.get("pkg_c")
        gpu_raw = thermal.get("gpu_c")
        pkg_c = float(pkg_raw) if isinstance(pkg_raw, (int, float)) else None
        gpu_c = float(gpu_raw) if isinstance(gpu_raw, (int, float)) else None
        level = int(thermal.get("level") or 0)
        ok = thermal.get("apply_ok")
        apply_ok = bool(ok) if isinstance(ok, bool) else None
        raw_actions = thermal.get("actions")
        actions = dict(raw_actions) if isinstance(raw_actions, dict) else {}

    samples = _append_history(hist_path, pkg_c)
    trend = trend_of(samples) if samples else trend_of([])
    health = health_light(pkg_c, level=level, apply_ok=apply_ok)

    fans_raw = _read_fans()
    desired_gpu_off: bool | None = None
    if desired is not None:
        gpu_on = _gpu_fan_on(desired)
        desired_gpu_off = None if gpu_on is None else (not gpu_on)

    fan_meters: list[FanMeter] = []
    for idx in sorted({FAN_CPU, FAN_GPU} | set(fans_raw)):
        label, rpm = fans_raw.get(idx, (f"Fan {idx}", 0))
        if idx == FAN_CPU:
            short = "CPU"
        elif idx == FAN_GPU:
            short = "GPU"
        else:
            short = label
        pct = 0 if DEFAULT_MAX_RPM <= 0 else int(round(100.0 * rpm / DEFAULT_MAX_RPM))
        pct = max(0, min(100, pct))
        segs = meter_fill(rpm, max_rpm=DEFAULT_MAX_RPM, segments=METER_SEGMENTS)
        if idx == FAN_GPU:
            f_health = _fan_health(rpm, desired_off=desired_gpu_off)
        elif idx == FAN_CPU:
            f_health = _fan_health(rpm, desired_off=False)
        else:
            f_health = _fan_health(rpm, desired_off=None)
        fan_meters.append(
            FanMeter(
                index=idx,
                label=short,
                rpm=rpm,
                pct_rpm=pct,
                segments=segs,
                health=f_health,
            )
        )

    cpu_disp = c_to_display(pkg_c, unit_key)
    gpu_disp = c_to_display(gpu_c, unit_key)
    rpm1 = next((f.rpm for f in fan_meters if f.index == FAN_CPU), 0)
    rpm3 = next((f.rpm for f in fan_meters if f.index == FAN_GPU), 0)
    pct1 = next((f.pct_rpm for f in fan_meters if f.index == FAN_CPU), 0)
    pct3 = next((f.pct_rpm for f in fan_meters if f.index == FAN_GPU), 0)

    grind_score: float | None = None
    if grind is not None:
        raw_score = grind.get("score")
        if isinstance(raw_score, (int, float)):
            grind_score = float(raw_score)

    tokens: dict[str, Any] = {
        "cpu": cpu_disp,
        "gpu": gpu_disp,
        "unit": unit_label(unit_key),
        "rpm1": rpm1,
        "rpm3": rpm3,
        "pct1": pct1,
        "pct3": pct3,
        "level": level,
        "trend": trend,
        "health": health,
        "grind": grind_score,
        "guard": level,
    }
    label = render_label(template, tokens, unit=unit_key)

    gpu_on_state = True if desired_gpu_off is None else (not desired_gpu_off)

    return PanelState(
        ts=time.time(),
        pkg_c=pkg_c,
        gpu_c=gpu_c,
        unit=unit_key,
        level=level,
        apply_ok=apply_ok,
        actions=actions,
        trend=trend,
        health=health,
        fans=fan_meters,
        gpu_fan_on=gpu_on_state,
        grind_score=grind_score,
        label=label,
        tokens=tokens,
    )


def _jsonable(obj: Any) -> Any:
    if is_dataclass(obj) and not isinstance(obj, type):
        return {k: _jsonable(v) for k, v in asdict(obj).items()}
    if isinstance(obj, list):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    return obj


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: print PanelState JSON for the Cinnamon applet."""
    p = argparse.ArgumentParser(description="fan_control panel status JSON")
    p.add_argument("--template", default=DEFAULT_LABEL_TEMPLATE)
    p.add_argument("--unit", default="c", choices=["c", "f"])
    p.add_argument("--json", action="store_true", help="print JSON (default)")
    try:
        args = p.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 2)

    try:
        state = collect_panel_state(template=args.template, unit=args.unit)
    except ValueError as exc:
        print(f"panel_state: {exc}", file=sys.stderr)
        return 2
    json.dump(_jsonable(state), sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
