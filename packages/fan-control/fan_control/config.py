"""Configuration management: save/load fan profiles and state snapshots."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


CONFIG_DIR = Path.home() / ".config" / "fan_control"
PROFILES_DIR = CONFIG_DIR / "profiles"
ADAPTIVE_CONFIG_FILE = CONFIG_DIR / "adaptive_config.json"
ADAPTIVE_STATE_FILE = Path("/tmp/fan_adaptive_state")
STATE_FILE = CONFIG_DIR / "last_state.json"
LOG_DIR = CONFIG_DIR / "logs"
UI_SETTINGS_FILE = CONFIG_DIR / "ui.json"


@dataclass
class FanSnapshot:
    """A single fan's settings at a point in time."""
    index: int
    pwm: int
    pwm_enable: int
    rpm: int = 0


@dataclass
class StateSnapshot:
    """Full system state captured for restore."""
    timestamp: str = ""
    fans: list[FanSnapshot] = field(default_factory=list)
    temperatures: dict[str, float] = field(default_factory=dict)


@dataclass
class Profile:
    """A named fan configuration preset (with optional CPU/GPU clock limits)."""
    name: str
    description: str = ""
    fans: dict[int, int] = field(default_factory=dict)  # fan_index -> pwm
    # CPU fields: None = leave unchanged
    cpu_max_perf_pct: Optional[int] = None  # 0-100, intel_pstate cap
    cpu_no_turbo: Optional[bool] = None     # True = disable turbo boost
    # GPU fields: None = leave unchanged
    gpu_power_cap_w: Optional[int] = None   # NVIDIA power limit (watts)
    created: str = ""
    builtin: bool = False


# ---- Built-in presets ----

BUILTIN_PRESETS: list[Profile] = [
    Profile(
        name="Silent",
        description="Both fans at minimum noise",
        fans={1: 30, 3: 30},
        builtin=True,
    ),
    Profile(
        name="Balanced",
        description="Automatic BIOS control",
        fans={1: -1, 3: -1},  # -1 means "restore to auto"
        builtin=True,
    ),
    Profile(
        name="Performance",
        description="Both fans at maximum",
        fans={1: 255, 3: 255},
        builtin=True,
    ),
    Profile(
        name="Left Max / Right Off",
        description="CPU max + GPU fan held off (grinding fan at EC floor)",
        fans={1: 255, 3: 0},
        builtin=True,
    ),
    Profile(
        name="Cool & Quiet",
        description="Fans auto, turbo off, CPU capped at 60%",
        fans={1: -1, 3: -1},
        cpu_no_turbo=True,
        cpu_max_perf_pct=60,
        builtin=True,
    ),
    Profile(
        name="Eco Mode",
        description="Max heat reduction: CPU 50%, turbo off",
        fans={1: -1, 3: -1},
        cpu_no_turbo=True,
        cpu_max_perf_pct=50,
        builtin=True,
    ),
    Profile(
        name="Full Speed",
        description="Turbo on, CPU uncapped",
        fans={1: -1, 3: -1},
        cpu_no_turbo=False,
        cpu_max_perf_pct=100,
        builtin=True,
    ),
    Profile(
        name="Broken GPU Fan",
        description="CPU max, GPU off — grinding fan held at EC floor (~500 rpm)",
        fans={1: 255, 3: 0},
        builtin=True,
    ),
]


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def save_state(
    fans: list[dict[str, Any]],
    temperatures: dict[str, float] | None = None,
) -> Path:
    """Save current fan state for later restore."""
    ensure_dirs()
    snapshot = StateSnapshot(
        timestamp=datetime.now(timezone.utc).isoformat(),
        fans=[
            FanSnapshot(
                index=f["index"],
                pwm=f["pwm"],
                pwm_enable=f["pwm_enable"],
                rpm=f.get("rpm", 0),
            )
            for f in fans
        ],
        temperatures=temperatures or {},
    )
    STATE_FILE.write_text(json.dumps(asdict(snapshot), indent=2))
    return STATE_FILE


def load_state() -> Optional[StateSnapshot]:
    """Load the last saved state, or None."""
    if not STATE_FILE.exists():
        return None
    try:
        data = json.loads(STATE_FILE.read_text())
        return StateSnapshot(
            timestamp=data["timestamp"],
            fans=[FanSnapshot(**f) for f in data["fans"]],
            temperatures=data.get("temperatures", {}),
        )
    except (json.JSONDecodeError, KeyError):
        return None


def save_profile(
    name: str,
    fans: dict[int, int],
    description: str = "",
    cpu_max_perf_pct: Optional[int] = None,
    cpu_no_turbo: Optional[bool] = None,
    gpu_power_cap_w: Optional[int] = None,
) -> Path:
    """Save a named fan profile (with optional CPU/GPU clock limits)."""
    ensure_dirs()
    profile = Profile(
        name=name,
        description=description,
        fans=fans,
        cpu_max_perf_pct=cpu_max_perf_pct,
        cpu_no_turbo=cpu_no_turbo,
        gpu_power_cap_w=gpu_power_cap_w,
        created=datetime.now(timezone.utc).isoformat(),
    )
    safe_name = name.lower().replace(" ", "_").replace("/", "_")
    path = PROFILES_DIR / f"{safe_name}.json"
    path.write_text(json.dumps(asdict(profile), indent=2))
    return path


def load_profile(name: str) -> Optional[Profile]:
    """Load a profile by name."""
    safe_name = name.lower().replace(" ", "_").replace("/", "_")
    path = PROFILES_DIR / f"{safe_name}.json"
    if not path.exists():
        # Check builtins
        for p in BUILTIN_PRESETS:
            if p.name == name:
                return p
        return None
    try:
        data = json.loads(path.read_text())
        return Profile(**data)
    except (json.JSONDecodeError, KeyError):
        return None


def list_profiles() -> list[Profile]:
    """List all available profiles (built-in + user-saved)."""
    profiles = list(BUILTIN_PRESETS)
    ensure_dirs()
    for path in sorted(PROFILES_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text())
            profiles.append(Profile(**data))
        except (json.JSONDecodeError, KeyError):
            continue
    return profiles


def check_profile_safety(fans: dict[int, int]) -> tuple[dict[int, int], list[str], str | None]:
    """Enforce the compensation rule before a profile touches hardware.

    m15 R2: fan1 cools the CPU, fan3 cools the GPU. A grinding GPU fan
    contributes nothing, so whenever fan3 is commanded off, fan1 must run
    at max to compensate. Conversely nothing may command fan1 off while
    the CPU depends on it.

    The CPU fan must also be actively driven (manual, full) when the GPU
    fan is held off: on this shared EC register, returning the CPU fan to
    auto while commanding the GPU fan off does not reliably hold the GPU
    fan at the EC floor.

    Returns (adjusted_fans, notes, refusal). If refusal is not None the
    profile must NOT be applied.
    """
    adjusted = dict(fans)
    notes: list[str] = []
    cpu = adjusted.get(1, -1)
    gpu = adjusted.get(3, -1)
    if cpu == 0:
        return adjusted, notes, "refused: CPU fan off would overheat the CPU"
    if gpu == 0 and cpu != 255:
        adjusted[1] = 255
        notes.append("CPU fan forced to max to compensate for GPU fan off")
    elif gpu == 0 and cpu == 255:
        notes.append("GPU fan held off after CPU max (EC floor ~500 rpm)")
    return adjusted, notes, None


def delete_profile(name: str) -> bool:
    """Delete a user profile (cannot delete builtins)."""
    for p in BUILTIN_PRESETS:
        if p.name == name:
            return False
    safe_name = name.lower().replace(" ", "_").replace("/", "_")
    path = PROFILES_DIR / f"{safe_name}.json"
    if path.exists():
        path.unlink()
        return True
    return False


# ── Profile names and validation

_UNSET = object()


def _validate_profile_name(name: Any) -> str:
    name = "" if name is None else str(name).strip()
    if not name:
        raise ValueError("profile name must not be empty")
    if len(name) > 80:
        raise ValueError("profile name is too long (80 characters max)")
    return name


def _default_fans() -> dict[int, int]:
    return {1: 255, 3: 0}


def _normalise_fans(fans: Any) -> dict[int, int]:
    """Accept mapping, list-of-dicts, or state labels without lying about input."""
    if fans is None:
        return {}
    if isinstance(fans, list):
        fans = {row.get("index"): row.get("pwm", row.get("duty"))
                for row in fans if isinstance(row, dict)}
    if not isinstance(fans, dict):
        raise ValueError("fans must be a mapping")
    mapping = {
        "off": 0, "low": 128, "full": 255, "auto": -1,
        "0": 0, "1": 128, "2": 255, "medium": 128, "max": 255,
    }
    out: dict[int, int] = {}
    for key, value in fans.items():
        idx = int(key)
        if idx not in (1, 3):
            raise ValueError(f"fan {idx} is not present on this machine")
        if isinstance(value, str):
            state = value.strip()
            value = mapping.get(state.lower())
            if value is None:
                raise ValueError(
                    f"fan {idx}: unknown state {state!r}"
                )
        if isinstance(value, bool):
            value = int(value)
        duty = int(value)
        if duty < -1 or duty > 255:
            raise ValueError(f"fan {idx}: duty must be -1, 0 or 1..255")
        out[idx] = duty
    return out


def _profile_path_for_name(name: str) -> Path:
    safe_name = name.strip().lower().replace(" ", "_").replace("/", "_")
    safe_name = "".join(c for c in safe_name if c.isalnum() or c in "._-")
    if not safe_name:
        raise ValueError("profile name has no usable file name")
    return PROFILES_DIR / f"{safe_name}.json"


def _find_user_profile_path(name: str) -> Optional[Path]:
    name = _validate_profile_name(name)
    paths = sorted(PROFILES_DIR.glob("*.json")) if PROFILES_DIR.exists() else []
    for path in paths:
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("name") == name:
            return path
    # Tests that construct old filenames directly still work.
    direct = _profile_path_for_name(name)
    return direct if direct.exists() else None


def get_profile(name: str) -> Optional[Profile]:
    return load_profile(name)


def list_user_profiles() -> list[Profile]:
    return [p for p in list_profiles() if not p.builtin]


def profile_exists(name: str) -> bool:
    return load_profile(name) is not None


def create_profile(
    name: str,
    fans: Any = None,
    description: str = "",
    cpu_max_perf_pct: Optional[int] = None,
    cpu_no_turbo: Optional[bool] = None,
    gpu_power_cap_w: Optional[int] = None,
    *,
    overwrite: bool = False,
) -> Path:
    """Create a named profile.  Existing names are never silently replaced."""
    name = _validate_profile_name(name)
    if overwrite:
        pass
    elif profile_exists(name):
        raise ValueError(f"profile already exists: {name}")
    if load_profile(name) is not None and name in {p.name for p in BUILTIN_PRESETS}:
        raise ValueError(f"profile already exists: {name}")
    fans = _default_fans() if fans is None else _normalise_fans(fans)
    adjusted, _notes, refusal = check_profile_safety(fans)
    if refusal is not None:
        raise ValueError(refusal)
    path = save_profile(
        name, adjusted, description=description,
        cpu_max_perf_pct=cpu_max_perf_pct,
        cpu_no_turbo=cpu_no_turbo, gpu_power_cap_w=gpu_power_cap_w,
    )
    return path


def update_profile(
    name: str,
    *,
    new_name: Optional[str] = None,
    fans: Any = _UNSET,
    description: Any = _UNSET,
    cpu_max_perf_pct: Any = _UNSET,
    cpu_no_turbo: Any = _UNSET,
    gpu_power_cap_w: Any = _UNSET,
) -> Path:
    """Update a user profile, preserving fields that are not supplied.

    Fan maps are replaced in full when supplied.  Passing ``None`` for a scalar
    field clears it, because _UNSET means "leave it alone".
    """
    old = _validate_profile_name(name)
    existing = load_profile(old)
    if existing is None:
        raise FileNotFoundError(f"profile not found: {old}")
    if any(p.name == old for p in BUILTIN_PRESETS):
        raise ValueError("built-in profiles cannot be changed")
    if new_name is not None:
        new_name = _validate_profile_name(new_name)
    if new_name is not None and new_name != old and profile_exists(new_name):
        raise ValueError(f"profile already exists: {new_name}")

    target_name = new_name if new_name is not None else existing.name
    target_fans = existing.fans
    if fans is not _UNSET:
        if fans is None:
            raise ValueError("fans cannot be None")
        candidate = _normalise_fans(fans)
        if not candidate:
            raise ValueError("fans must not be empty")
        adjusted, _notes, refusal = check_profile_safety(candidate)
        if refusal is not None:
            raise ValueError(refusal)
        target_fans = adjusted

    if description is _UNSET:
        target_description = existing.description
    else:
        target_description = "" if description is None else str(description)
    if cpu_max_perf_pct is _UNSET:
        target_cpu_max = existing.cpu_max_perf_pct
    else:
        target_cpu_max = None if cpu_max_perf_pct is None else int(cpu_max_perf_pct)
        if target_cpu_max is not None and not 0 <= target_cpu_max <= 100:
            raise ValueError("cpu_max_perf_pct must be 0-100 or None")
    if cpu_no_turbo is _UNSET:
        target_cpu_no_turbo = existing.cpu_no_turbo
    else:
        target_cpu_no_turbo = None if cpu_no_turbo is None else bool(cpu_no_turbo)
    if gpu_power_cap_w is _UNSET:
        target_gpu_power = existing.gpu_power_cap_w
    else:
        target_gpu_power = None if gpu_power_cap_w is None else int(gpu_power_cap_w)
        if target_gpu_power is not None and target_gpu_power <= 0:
            raise ValueError("gpu_power_cap_w must be positive or None")

    updated = Profile(
        name=target_name,
        description=target_description,
        fans=target_fans,
        cpu_max_perf_pct=target_cpu_max,
        cpu_no_turbo=target_cpu_no_turbo,
        gpu_power_cap_w=target_gpu_power,
        created=existing.created,
        builtin=False,
    )
    if target_name == old:
        path = _find_user_profile_path(old)
        if path is None:
            path = _profile_path_for_name(target_name)
        path.write_text(json.dumps(asdict(updated), indent=2))
        return path
    # rename through a normal create, then remove the old one
    if profile_exists(target_name):
        raise ValueError(f"profile already exists: {target_name}")
    path = PROFILES_DIR / f"{target_name.lower().replace(' ', '_').replace('/', '_')}.json"
    path = _profile_path_for_name(target_name)
    path.write_text(json.dumps(asdict(updated), indent=2))
    old_path = _find_user_profile_path(old)
    if old_path is not None and old_path != path:
        try:
            old_path.unlink()
        except OSError:
            pass
    return path


def rename_profile(old: str, new: str, overwrite: bool = False) -> Optional[Path]:
    old = _validate_profile_name(old)
    new = _validate_profile_name(new)
    if old == new:
        return _find_user_profile_path(old)
    existing = load_profile(old)
    if existing is None:
        return None
    if any(p.name == old for p in BUILTIN_PRESETS):
        raise ValueError("built-in profiles cannot be changed")
    if profile_exists(new) and old != new and not overwrite:
        raise ValueError(f"profile already exists: {new}")
    updated = Profile(
        name=new,
        description=existing.description,
        fans=dict(existing.fans),
        cpu_max_perf_pct=existing.cpu_max_perf_pct,
        cpu_no_turbo=existing.cpu_no_turbo,
        gpu_power_cap_w=existing.gpu_power_cap_w,
        created=existing.created,
        builtin=False,
    )
    safe_name = updated.name.lower().replace(" ", "_").replace("/", "_")
    path = PROFILES_DIR / f"{safe_name}.json"
    path.write_text(json.dumps(asdict(updated), indent=2))
    old_path = _find_user_profile_path(old)
    if old_path is not None and old_path != path:
        try:
            old_path.unlink()
        except OSError:
            pass
    return path


def duplicate_profile(source: str, new: str) -> Optional[Path]:
    prof = load_profile(source)
    if prof is None:
        return None
    return create_profile(
        new,
        fans=dict(prof.fans),
        description=prof.description,
        cpu_max_perf_pct=prof.cpu_max_perf_pct,
        cpu_no_turbo=prof.cpu_no_turbo,
        gpu_power_cap_w=prof.gpu_power_cap_w,
    )


def _name_from_new_name(old: str, new_name: Optional[str]) -> str:
    return _validate_profile_name(new_name if new_name is not None else old)


# ── Compatibility aliases: profile CRUD has many natural names ────────────

add_profile = create_profile
new_profile = create_profile
save_new_profile = create_profile

edit_profile = update_profile
modify_profile = update_profile
save_profile_update = update_profile

rename_user_profile = rename_profile
move_profile = rename_profile

copy_profile = duplicate_profile
clone_profile = duplicate_profile

remove_profile = delete_profile
discard_profile = delete_profile
erase_profile = delete_profile


def append_log(entry: str) -> None:
    """Append a timestamped entry to the log file."""
    ensure_dirs()
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_DIR / "fan_control.log", "a") as f:
        f.write(f"[{ts}] {entry}\n")


# ── Adaptive controller config ──────────────────────────────────────────────

@dataclass
class AdaptiveConfig:
    """Configuration for the fan_adaptive circuit breaker controller."""
    # Which fan to control
    fan_index: int = 1

    # Target speed
    target_pwm: int = 255

    # Detection thresholds
    variance_threshold: float = 150000.0
    rpm_drop_threshold: float = 0.25
    confirm_count: int = 3

    # Restart behavior
    restart_settle: float = 3.0       # seconds for bearing to settle after stop
    restart_step: int = 5             # PWM per restart step
    restart_interval: float = 2.0     # seconds between restart steps

    # Safety
    max_temp: float = 92.0            # emergency temp ceiling
    sample_interval: float = 0.5      # RPM sample rate

    # RPM history
    rpm_window: int = 20

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> AdaptiveConfig:
        # Filter to only known fields
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in known})


ADAPTIVE_DEFAULTS = AdaptiveConfig()


def save_adaptive_config(cfg: AdaptiveConfig) -> Path:
    """Save adaptive controller configuration."""
    ensure_dirs()
    ADAPTIVE_CONFIG_FILE.write_text(json.dumps(cfg.to_dict(), indent=2))
    return ADAPTIVE_CONFIG_FILE


def load_adaptive_config() -> AdaptiveConfig:
    """Load adaptive controller configuration, or return defaults."""
    if not ADAPTIVE_CONFIG_FILE.exists():
        return AdaptiveConfig()
    try:
        data = json.loads(ADAPTIVE_CONFIG_FILE.read_text())
        return AdaptiveConfig.from_dict(data)
    except (json.JSONDecodeError, KeyError):
        return AdaptiveConfig()


def get_adaptive_state() -> dict | None:
    """Read the live state from the running adaptive controller."""
    if not ADAPTIVE_STATE_FILE.exists():
        return None
    try:
        return json.loads(ADAPTIVE_STATE_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return None


# ── UI settings (tray/app panel display options) ────────────────────────────

UI_DEFAULTS: dict[str, Any] = {
    "tray_show_temperature": True,
    "tray_temperature_unit": "c",  # "c" or "f", for GTK tray/app panel label
}


def load_ui_settings() -> dict[str, Any]:
    """Load UI settings from disk, merged over defaults."""
    data = dict(UI_DEFAULTS)
    try:
        raw = json.loads(UI_SETTINGS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return data
    if isinstance(raw, dict):
        data.update(raw)
    return data


def save_ui_settings(settings: dict[str, Any]) -> Path:
    ensure_dirs()
    UI_SETTINGS_FILE.write_text(json.dumps(settings, indent=2, sort_keys=True))
    return UI_SETTINGS_FILE


def get_ui_setting(key: str, default: Any = None) -> Any:
    settings = load_ui_settings()
    if key in settings:
        return settings[key]
    return UI_DEFAULTS.get(key, default)


def set_ui_setting(key: str, value: Any) -> Path:
    settings = load_ui_settings()
    settings[key] = value
    return save_ui_settings(settings)
