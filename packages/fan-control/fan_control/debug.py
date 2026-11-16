"""Developer debugging helpers.

Set ``FAN_CONTROL_DEBUG=1`` (or pass ``--debug`` to fanctl) to enable verbose
debug output on stderr for modules that opt in via :func:`debug`.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any

_ENABLED = os.environ.get("FAN_CONTROL_DEBUG", "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
    "debug",
}


def is_enabled() -> bool:
    return _ENABLED


def enable() -> None:
    global _ENABLED
    _ENABLED = True
    os.environ["FAN_CONTROL_DEBUG"] = "1"


def debug(msg: str, *args: Any, **kwargs: Any) -> None:
    """Emit a timestamped debug line to stderr when debug mode is enabled."""
    if not _ENABLED:
        return
    if args or kwargs:
        try:
            msg = msg.format(*args, **kwargs)
        except Exception:
            msg = f"{msg} {args!r} {kwargs!r}".strip()
    ts = time.strftime("%H:%M:%S")
    print(f"[fan-control debug {ts}] {msg}", file=sys.stderr, flush=True)


def trace_call(name: str, **fields: Any) -> None:
    if not _ENABLED:
        return
    parts = " ".join(f"{k}={v!r}" for k, v in fields.items())
    debug("{name} {parts}", name=name, parts=parts)
