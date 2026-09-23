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
        description="Left max, right off intent (shared PWM holds both at left duty)",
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
        description="CPU max, GPU off intent — grinding GPU fan (shared PWM holds both at 255)",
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

    Returns (adjusted_fans, notes, refusal). If refusal is not None the
    profile must NOT be applied.
    """
    adjusted = dict(fans)
    notes: list[str] = []
    cpu = adjusted.get(1, -1)
    gpu = adjusted.get(3, -1)
    if cpu == 0:
        return adjusted, notes, "refused: CPU fan off would overheat the CPU"
    if gpu == 0 and cpu not in (-1, 255):
        adjusted[1] = 255
        notes.append("CPU fan forced to max to compensate for GPU fan off")
    if gpu == 0 and cpu in (-1, 255):
        notes.append("shared PWM: GPU-off intent holds CPU duty (independent stop unavailable)")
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
