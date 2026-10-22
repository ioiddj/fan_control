"""Source registry: a closed, declared set of sensors.

Every source declares its tier, unit, data type, and sample rate *in code*, so
the manifest, the CSV header, and the README cannot drift apart. There is no
dynamic plugin path: a source that is not in ``SOURCES`` does not run.

Design constraints that came out of the 2026-09-30 session:

* **Known-bad sensors are declared, not silently cleaned.** The dell_smm
  tachometers have reported above-max values; those rows carry a flag.
* **A reading and a derived quantity are different data types.** ``rpm`` is
  measured; ``pct_of_max`` is computed. Mixing them in one column is how a
  dataset becomes untrustworthy.
* **Absent is not zero.** A missing read is ``None`` (empty cell), never 0, so
  "sensor offline" is distinguishable from "reading is zero".
"""
from __future__ import annotations

import glob
import shutil
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .consent import Tier


class Kind(str, Enum):
    """Data type. Drives the applet's symbology and the reviewer's reading."""

    TEMP = "temperature"      # degC
    SPEED = "speed"           # rpm
    DUTY = "duty"             # 0-255 pwm
    LEVEL = "level"           # discrete EC state
    COUNT = "counter"         # monotonic event counter
    RATIO = "ratio"           # dimensionless 0-1
    POWER = "power"           # watt
    ENERGY = "energy"         # joule
    LOAD = "load"             # 1-minute loadavg
    CLOCK = "clock"           # hertz
    UTIL = "utilisation"      # percent
    TEMP_DELTA = "temp_rate"  # degC per second, derived
    ACOUSTIC = "acoustic"     # dimensionless feature
    PRESENCE = "presence"     # boolean
    ENUM = "categorical"      # string
    PROVENANCE = "provenance"  # string


@dataclass(frozen=True)
class Source:
    """One declared column source."""

    name: str
    kind: Kind
    unit: str
    tier: Tier
    hz: float  # nominal sample rate
    path: str | None = None
    derived: bool = False
    doc: str = ""
    #: External binary this source needs. Checked at manifest time so a source
    #: that can never return a value (e.g. `iw` not installed) is declared
    #: unavailable rather than silently producing empty cells forever.
    tool: str | None = None

    @property
    def glyph(self) -> str:
        """Semiotic mark for the applet. Shape carries meaning, not decoration."""
        return _GLYPHS.get(self.kind, "•")

    @property
    def category(self) -> str:
        return _CATEGORIES.get(self.kind, "other")


_GLYPHS = {
    Kind.TEMP: "🌡",        # thermometer
    Kind.SPEED: "✳",        # rotation
    Kind.DUTY: "▓",         # filled block = duty cycle
    Kind.LEVEL: "▁▃▅",     # staircase = discrete state
    Kind.COUNT: "+",        # increments
    Kind.RATIO: "◐",        # fraction
    Kind.POWER: "⚡",
    Kind.ENERGY: "🔋",
    Kind.LOAD: "▤",
    Kind.CLOCK: "⏱",
    Kind.UTIL: "◧",
    Kind.TEMP_DELTA: "↗",   # rate, not level
    Kind.ACOUSTIC: ")))",   # emission
    Kind.PRESENCE: "◉",     # presence
    Kind.ENUM: "≡",
    Kind.PROVENANCE: "⌘",
}

_CATEGORIES = {
    Kind.TEMP: "thermal",
    Kind.SPEED: "mechanical",
    Kind.DUTY: "actuation",
    Kind.LEVEL: "actuation",
    Kind.COUNT: "thermal",
    Kind.RATIO: "mechanical",
    Kind.POWER: "electrical",
    Kind.ENERGY: "electrical",
    Kind.LOAD: "compute",
    Kind.CLOCK: "compute",
    Kind.UTIL: "compute",
    Kind.TEMP_DELTA: "thermal",
    Kind.ACOUSTIC: "acoustic",
    Kind.PRESENCE: "presence",
    Kind.ENUM: "context",
    Kind.PROVENANCE: "context",
}

HWMON = Path("/sys/class/hwmon")


def _hwmon_dir(name_part: str) -> str | None:
    for d in sorted(glob.glob(str(HWMON / "hwmon*"))):
        try:
            if name_part in (Path(d) / "name").read_text():
                return d
        except OSError:
            continue
    return None


def _cd_for(fan: int) -> str | None:
    """Cooling-device node for a fan. The EC level is SHARED (ISS-010), so both
    fans report the same register; the column is still per-fan for readability
    but the manifest records that they are not independent."""
    for d in sorted(glob.glob("/sys/class/thermal/cooling_device*")):
        try:
            t = (Path(d) / "type").read_text().strip()
        except OSError:
            continue
        if t == f"dell-smm-fan{fan}":
            return d
    return None


def build_registry() -> dict[str, Source]:
    """Assemble the declared source set. Availability is checked, not assumed —
    an absent sensor is simply not registered, and the manifest says so."""
    s: dict[str, Source] = {}

    def add(src: Source) -> None:
        s[src.name] = src

    coretemp = _hwmon_dir("coretemp")
    dell = _hwmon_dir("dell_smm")
    nvme = _hwmon_dir("nvme")
    iwl = _hwmon_dir("iwlwifi")

    # ── tier: light ────────────────────────────────────────────────────────
    if coretemp:
        add(Source("pkg_c", Kind.TEMP, "degC", Tier.LIGHT, 0.2,
                   f"{coretemp}/temp1_input", doc="CPU package"))
        ncore = len(glob.glob(f"{coretemp}/temp*_input"))
        for i in range(2, min(ncore, 9) + 1):
            add(Source(f"core{i}_c", Kind.TEMP, "degC", Tier.LIGHT, 0.2,
                       f"{coretemp}/temp{i}_input", doc=f"CPU core {i - 1}"))
    if dell:
        for i, lbl in ((1, "CPU"), (2, "GPU"), (3, "SODIMM"), (4, "other")):
            p = f"{dell}/temp{i}_input"
            if Path(p).exists():
                add(Source(f"sm_{lbl.lower()}_c", Kind.TEMP, "degC", Tier.LIGHT, 0.5,
                           p, doc=f"dell_smm {lbl}"))
        for i in (1, 3):
            if Path(f"{dell}/fan{i}_input").exists():
                add(Source(f"rpm{i}", Kind.SPEED, "rpm", Tier.LIGHT, 1.0,
                           f"{dell}/fan{i}_input", doc=f"fan{i} tachometer (KNOWN UNRELIABLE)"))
                add(Source(f"pwm{i}", Kind.DUTY, "0-255", Tier.LIGHT, 0.1,
                           f"{dell}/pwm{i}", doc=f"fan{i} pwm duty"))
                cd = _cd_for(i)
                if cd:
                    add(Source(f"lvl{i}", Kind.LEVEL, "0-2", Tier.LIGHT, 0.1,
                               f"{cd}/cur_state", doc="EC cooling level (SHARED, see ISS-010)"))
    if nvme:
        add(Source("nvme_c", Kind.TEMP, "degC", Tier.LIGHT, 1.0,
                   f"{nvme}/temp1_input", doc="NVMe composite"))
    add(Source("throttle_pkg", Kind.COUNT, "events", Tier.LIGHT, 0.1,
               "/sys/devices/system/cpu/cpu0/thermal_throttle/package_throttle_count",
               doc="monotonic package throttle events"))
    add(Source("throttle_core", Kind.COUNT, "events", Tier.LIGHT, 0.1, None,
               derived=True, doc="sum of every cpu's core_throttle_count; "
                                 "monotonic throttle events"))
    add(Source("rpm_fault", Kind.PRESENCE, "bool", Tier.LIGHT, 0.1, None,
               derived=True, doc="1 if a fan reading exceeded the fan's own declared max "
                                 "(known sensor fault; flagged, never corrected)"))
    add(Source("load1", Kind.LOAD, "1min", Tier.LIGHT, 0.2, None, doc="os.getloadavg"))
    # Acoustic: PCM captured then reduced to scalars; PCM never written.
    add(Source("rms", Kind.ACOUSTIC, "unitless", Tier.LIGHT, 0.5, None,
               doc="broadband RMS over 0.5 s @16kHz", tool="arecord"))
    add(Source("crest", Kind.ACOUSTIC, "unitless", Tier.LIGHT, 0.5, None,
               doc="peak/rms; high values indicate transients"))
    add(Source("b1_2k", Kind.ACOUSTIC, "unitless", Tier.LIGHT, 0.5, None,
               doc="1-2 kHz band power"))
    add(Source("b2_4k", Kind.ACOUSTIC, "unitless", Tier.LIGHT, 0.5, None,
               doc="2-4 kHz band power"))
    add(Source("spec_flat", Kind.RATIO, "0-1", Tier.LIGHT, 0.5, None,
               doc="spectral flatness proxy"))

    # ── tier: medium ───────────────────────────────────────────────────────
    if dell:
        add(Source("wifi_c", Kind.TEMP, "degC", Tier.LIGHT, 1.0,
                   f"{iwl}/temp1_input" if iwl else None,
                   doc="wifi radio die temp (may be absent)"))
    add(Source("gpu_util", Kind.UTIL, "%", Tier.MEDIUM, 0.5, None, doc="nvidia-smi",
               tool="nvidia-smi"))
    add(Source("gpu_power_w", Kind.POWER, "W", Tier.MEDIUM, 0.5, None, doc="nvidia-smi",
               tool="nvidia-smi"))
    add(Source("gpu_clock_mhz", Kind.CLOCK, "MHz", Tier.MEDIUM, 0.5, None, doc="nvidia-smi",
               tool="nvidia-smi"))
    add(Source("gpu_c", Kind.TEMP, "degC", Tier.MEDIUM, 0.5, None, doc="nvidia-smi",
               tool="nvidia-smi"))
    add(Source("uptime_s", Kind.COUNT, "s", Tier.MEDIUM, 1.0, "/proc/uptime",
               doc="system uptime; used to detect reboot boundaries in a long run"))
    add(Source("proc_cpu_total", Kind.LOAD, "cpu-s", Tier.MEDIUM, 1.0, "/proc/stat",
               doc="cumulative jiffies, all cpus"))
    add(Source("mem_avail_kb", Kind.RATIO, "KiB", Tier.MEDIUM, 1.0, "/proc/meminfo",
               doc="MemAvailable"))
    add(Source("disk_read_sectors", Kind.COUNT, "sectors", Tier.MEDIUM, 1.0,
               "/proc/diskstats", doc="cumulative"))

    # ── tier: full ─────────────────────────────────────────────────────────
    add(Source("camera_present", Kind.PRESENCE, "bool", Tier.FULL, 0.2, None,
               doc="1 if a frame was captured this tick (NO frame stored in the row)",
               tool="ffmpeg"))
    add(Source("ambient_lux", Kind.RATIO, "unitless", Tier.FULL, 0.2, None,
               doc="frame mean intensity, if camera available", tool="ffmpeg"))
    add(Source("wifi_link_up", Kind.PRESENCE, "bool", Tier.FULL, 1.0, None,
               doc="link state only — no SSID, no MAC", tool="iw"))
    add(Source("bt_present", Kind.PRESENCE, "bool", Tier.FULL, 1.0, None,
               doc="adapter presence only — no device identifiers", tool="bluetoothctl"))

    return s


#: Populated at import; a module-level snapshot so the manifest is stable.
SOURCES: dict[str, Source] = build_registry()


def sources_for(tier: Tier) -> list[Source]:
    """All sources active at ``tier`` (tiers are cumulative)."""
    return [s for s in SOURCES.values() if s.tier.rank <= tier.rank]


def columns_for(tier: Tier) -> list[str]:
    """Header for a rows.csv at this tier, with provenance columns prepended.

    Every counter also gets a ``_delta`` column: the counters are cumulative
    since boot, so the raw value says "how many since boot" and the delta
    says "how many *during this run*" — which is the quantity the study
    actually needs, and the one that survives a reboot in the middle of a
    long run (where the raw counter drops back to zero).
    """
    cols = [
        "ts_utc",
        "tier",
        "run_id",
        "tick",
        "elapsed_s",
    ]
    for s in sources_for(tier):
        cols.append(s.name)
        if s.kind is Kind.COUNT:
            cols.append(f"{s.name}_delta")
    return cols


def manifest_fields(tier: Tier) -> dict[str, object]:
    """The provenance block every run must record."""
    srcs = sources_for(tier)
    return {
        "tier": tier.value,
        "n_sources": len(srcs),
        "sources": [
            {
                "name": s.name,
                "kind": s.kind.value,
                "unit": s.unit,
                "hz": s.hz,
                "derived": s.derived,
                "path": s.path,
                "doc": s.doc,
            }
            for s in srcs
        ],
        "columns": columns_for(tier),
        "absent_paths": sorted({s.path for s in srcs if s.path and not Path(s.path).exists()}),
        # Sources needing a binary that is not installed. Without this a column
        # that can never return a value is indistinguishable from a working one.
        "absent_tools": sorted({s.tool for s in srcs if s.tool and not shutil.which(s.tool)}),
        "shared_ec_level": True,
        "tachometer_caveat": "fan1/fan3 have reported above-declared-max values; flagged, not cleaned",
    }
