"""intent — the single source of truth for desired fan state.

Every control surface (fanctl, tray, Cinnamon applet, GTK window) writes
intent through this module. The root enforcer reads the same file and holds
the hardware to it every 1.5s. Nothing else may invent a second copy.

Why this exists
---------------
Before this module, `desired.json` had readers but *no writers anywhere in
the tree*. A profile chosen in the GUI was written to sysfs, survived for
about thirty seconds, and was then silently overwritten by the enforcer
re-applying a hand-edited file. That is why the control surface could not be
trusted, and it is a persistence bug rather than a GUI bug.

File format (unchanged, so the enforcer and older builds stay compatible):

    {"fans": {"1": {"pwm": 255, "off": false, "auto": false},
              "3": {"pwm": 0,   "off": true,  "auto": false}}}

Location
--------
Primary is ``$FAN_DESIRED_STATE`` or ``/etc/fan-control/desired.json`` —
outside the ecryptfs-encrypted home, so it is readable at boot before the
user logs in. The user's ``~/.config/fan_control/desired.json`` is still
read as a fallback for existing installs, but nothing writes it any more.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import config

#: Where intent is persisted. Outside the encrypted home on purpose.
INTENT_PATH = Path(os.environ.get("FAN_DESIRED_STATE", "/etc/fan-control/desired.json"))

#: Pre-existing install location; read-only fallback, never written.
LEGACY_PATH = Path.home() / ".config" / "fan_control" / "desired.json"

FORMAT_VERSION = 2

# Cached by (path, mtime_ns, size). Intent is read on every enforcer tick;
# parsing unchanged JSON on every pass is avoidable I/O and CPU.
_PARSE_CACHE: dict[str, tuple[int, int, dict[int, FanIntent]]] = {}


class IntentRefused(Exception):
    """Raised when a requested map violates the safety policy."""


@dataclass(frozen=True)
class FanIntent:
    """Desired state for one fan. Exactly one of off/auto/pwm is meaningful."""

    index: int
    pwm: int = 0
    off: bool = False
    auto: bool = False

    @property
    def duty(self) -> int:
        """Effective duty for the shared PWM bus: -1 auto, 0 off, else pwm."""
        if self.auto:
            return -1
        if self.off:
            return 0
        return self.pwm

    def to_json(self) -> dict[str, object]:
        return {"pwm": self.pwm, "off": self.off, "auto": self.auto}


def candidates(path: Optional[Path] = None) -> list[Path]:
    """Read order: explicit override, then the SSOT, then the legacy copy."""
    order = [path] if path is not None else []
    order += [INTENT_PATH, LEGACY_PATH]
    seen: set[str] = set()
    out: list[Path] = []
    for p in order:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def from_map(fans: dict[int, int]) -> dict[int, FanIntent]:
    """Build intent from a fan map. -1 is auto, 0 is off, >0 is a duty."""
    return {
        int(idx): FanIntent(
            index=int(idx),
            pwm=0 if value <= 0 else max(0, min(255, int(value))),
            off=value == 0,
            auto=value < 0,
        )
        for idx, value in fans.items()
    }


def to_map(intents: dict[int, FanIntent]) -> dict[int, int]:
    return {idx: item.duty for idx, item in intents.items()}


def parse(raw: object) -> dict[int, FanIntent]:
    """Parse a decoded JSON document, tolerating the legacy bare-map form."""
    if not isinstance(raw, dict):
        return {}
    inner = raw.get("fans")
    # Nested {"fans": {...}} is the current format; a bare map is legacy.
    fans: dict[object, object] = inner if isinstance(inner, dict) else raw
    out: dict[int, FanIntent] = {}
    for key, spec in fans.items():
        if not isinstance(key, (str, int)):
            continue
        try:
            idx = int(key)
        except (TypeError, ValueError):
            continue
        # Legacy bare map: {"1": 255}
        if isinstance(spec, (int, float)):
            out[idx] = from_map({idx: int(spec)})[idx]
            continue
        if not isinstance(spec, dict):
            continue
        try:
            pwm = int(spec.get("pwm", 0) or 0)
        except (TypeError, ValueError):
            continue
        out[idx] = FanIntent(
            index=idx,
            pwm=max(0, min(255, pwm)),
            off=bool(spec.get("off", False)),
            auto=bool(spec.get("auto", False)),
        )
    return out


def loads(text: str) -> dict[int, FanIntent]:
    try:
        return parse(json.loads(text))
    except json.JSONDecodeError:
        return {}


def dumps(intents: dict[int, FanIntent]) -> str:
    body = {
        "version": FORMAT_VERSION,
        "fans": {str(idx): item.to_json() for idx, item in sorted(intents.items())},
    }
    return json.dumps(body, indent=2) + "\n"


def read_strict(path: Path) -> dict[int, FanIntent]:
    """Parse one file, raising on anything unreadable or malformed.

    Separate from `load` so that a corrupt file is distinguishable from an
    absent one; a corrupt primary must fall through to the next candidate
    rather than being reported as "no intent recorded".
    """
    st = path.stat()
    key = str(path)
    cached = _PARSE_CACHE.get(key)
    stamp = (st.st_mtime_ns, st.st_size)
    if cached is not None and cached[:2] == stamp:
        return dict(cached[2])
    parsed = parse(json.loads(path.read_text()))
    _PARSE_CACHE[key] = (stamp[0], stamp[1], dict(parsed))
    return parsed


def load(path: Optional[Path] = None) -> dict[int, FanIntent]:
    """Load intent.

    With no argument, the first candidate yielding usable intent wins; a
    corrupt or absent primary falls through to the next, which is what keeps
    the enforcer working across the ecryptfs boundary at boot.

    With an explicit `path`, only that file is consulted. Naming a file is a
    statement about which file is meant, so quietly substituting a different
    one would turn corruption into a silent lie.
    """
    for candidate in candidates(path):
        try:
            got = read_strict(candidate)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            if path is not None:
                _PARSE_CACHE.pop(str(candidate), None)
                return {}
            _PARSE_CACHE.pop(str(candidate), None)
            continue
        if got:
            return got
        _PARSE_CACHE.pop(str(candidate), None)
    return {}


def active_path(path: Optional[Path] = None) -> Optional[Path]:
    for candidate in candidates(path):
        if candidate.exists():
            return candidate
    return None


def save(intents: dict[int, FanIntent], path: Optional[Path] = None) -> Path:
    """Validate against the safety policy, then write atomically.

    Refuses rather than clamps a CPU-off map: a silently corrected intent is
    an intent the operator did not choose, and the next enforcer tick would
    hold something they never asked for.
    """
    target = path or INTENT_PATH
    _, notes, refusal = config.check_profile_safety(to_map(intents))
    if refusal is not None:
        raise IntentRefused(refusal)

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(dumps(intents))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _PARSE_CACHE.pop(str(target), None)
    return target


def commit(fans: dict[int, int], path: Optional[Path] = None) -> dict[int, FanIntent]:
    """Record intent from a fan map and return what was actually stored.

    Goes through the same compensation rule as the hardware path, so what is
    persisted is what the enforcer will actually hold, not what was asked for.
    """
    adjusted, _notes, refusal = config.check_profile_safety(fans)
    if refusal is not None:
        raise IntentRefused(refusal)
    intents = from_map(adjusted)
    save(intents, path=path)
    return intents


def describe(intents: dict[int, FanIntent]) -> str:
    """One-line human summary for logs and tooltips."""
    if not intents:
        return "no intent recorded"
    parts = []
    for idx, item in sorted(intents.items()):
        label = "auto" if item.auto else ("off" if item.off else f"pwm={item.pwm}")
        parts.append(f"fan{idx} {label}")
    return ", ".join(parts)
