#!/usr/bin/env python3
"""fan_enforcer — compatibility entry point.

The implementation moved into the package (``fan_control.enforce``) because
there were two implementations of the EC write path — this script and
``fan_control.hardware`` — and they disagreed about the shared cooling
register in a way that could stop the CPU fan (ISS-010, ISS-011).

This file keeps the old invocation working and holds **no logic**. That is the
point: a second copy of the write path is the defect, so a shim that merely
delegates is the only thing that may live here.

The daemon is now run from the installed package by
``fan-enforcer.service``:

    ExecStart=/opt/fan-control/.venv/bin/python -m fan_control.enforce

Usage:
    sudo python3 fan_enforcer.py            # run in foreground
    sudo python3 fan_enforcer.py --once     # apply a single pass and exit
    sudo python3 fan_enforcer.py --show     # print current desired state
"""

from __future__ import annotations

import sys
from pathlib import Path


def _package_path() -> Path:
    """The checkout's fan-control member, when running from a checkout."""
    return Path(__file__).resolve().parent.parent / "packages" / "fan-control"


def main() -> int:
    member = _package_path()
    if member.is_dir():
        sys.path.insert(0, str(member))
    try:
        from fan_control.enforce import main as enforce_main
    except ImportError as exc:
        print(
            "fan_enforcer: cannot import fan_control.enforce "
            f"({exc}). The implementation now lives in the package; run "
            "'python -m fan_control.enforce' from an environment where "
            "fan-control is installed.",
            file=sys.stderr,
        )
        return 1
    return enforce_main()


if __name__ == "__main__":
    raise SystemExit(main())
