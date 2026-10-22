#!/usr/bin/env python3
"""Exec wrapper so systemd can start thermal-guard with repo PYTHONPATH."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "fan-control"))
from fan_control.thermal_guard import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
