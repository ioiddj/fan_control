"""Single-instance guard via lockfile (ISS-027).

Uses an flock(LOCK_EX|LOCK_NB) held open for the process lifetime: no stale
pidfiles (locks die with the process, /tmp clears on reboot). Call at the
top of an entry point; a second copy exits quietly instead of doubling
CPU/heat and fighting over fan state.
"""

from __future__ import annotations

import fcntl

_LOCKS: dict[str, object] = {}


def ensure_single(name: str) -> bool:
    """Return True iff this process now holds the named lock."""
    path = f"/tmp/fan-control-{name}.lock"
    try:
        fh = open(path, "w")
    except OSError:
        return False
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            fh.close()
        except OSError:
            pass
        return False
    _LOCKS[name] = fh  # held open => lock held
    return True
