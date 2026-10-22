"""Collection runner: consent gate, tick loop, CSV + manifest.

The manifest is not optional. A dataset without provenance is not a result and
the analysis step refuses to load one (see ``validate_dataset``).
"""
from __future__ import annotations

import csv
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import readers
from .consent import Tier, describe_plan, resolve
from .paths import repo_root
from .sources import columns_for, manifest_fields, sources_for

#: Bumped when the column set or semantics change in a way that breaks
#: comparability. Analysis refuses a version it does not know.
#:
#: Version 2 added the ``_delta`` columns for the cumulative counters (the
#: throttle event counts). The old columns keep their meaning, so a
#: version-1 dataset is still readable; it simply has no deltas.
SCHEMA_VERSION = 2

#: Schema versions this build can read.
SUPPORTED_SCHEMA_VERSIONS = (1, 2)


@dataclass
class RunConfig:
    tier: Tier
    interval_s: float
    duration_s: float | None
    audio_seconds: float
    out_root: Path
    label: str
    retain_frames_days: int = 7

    @property
    def run_id(self) -> str:
        return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _git_or_fossil(repo: Path) -> tuple[str, str]:
    for cmd, ver in ((["fossil", "info", "-b", "trunk"], "fossil"), (["git", "rev-parse", "HEAD"], "git")):
        try:
            out = subprocess.run(cmd, cwd=repo, capture_output=True, text=True,
                                 timeout=10, check=False)
            if out.returncode == 0 and out.stdout.strip():
                return ver, out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
    return "unknown", "unknown"


def _machine_id() -> str:
    for p in ("/sys/class/dmi/id/product_name", "/sys/devices/virtual/dmi/id/product_name"):
        try:
            return Path(p).read_text().strip()
        except OSError:
            continue
    return "unknown"


def _fan_control_posture() -> dict[str, object]:
    """Record the cooling-control posture this run was collected under."""
    import json as _json
    from pathlib import Path as _Path

    posture: dict[str, object] = {
        "enforcer_active": None,
        "guard_active": None,
        "ec_level": None,
        "intent": None,
        "note": "fan_control must be OFF for a clean acoustic baseline; "
                "the enforcer writes the EC every 1.5s",
    }
    for key, unit in (("enforcer_active", "fan-enforcer"), ("guard_active", "thermal-guard")):
        try:
            r = subprocess.run(["systemctl", "is-active", unit],
                               capture_output=True, text=True, timeout=5, check=False)
            posture[key] = r.stdout.strip() or "unknown"
        except (OSError, subprocess.SubprocessError):
            posture[key] = "unknown"
    for cd in ("/sys/class/thermal/cooling_device23", "/sys/class/thermal/cooling_device24"):
        try:
            posture["ec_level"] = int(_Path(cd, "cur_state").read_text().strip())
            break
        except (OSError, ValueError):
            continue
    try:
        posture["intent"] = _json.loads(
            _Path("/etc/fan-control/desired.json").read_text()
        ).get("fans")
    except (OSError, ValueError, AttributeError):
        posture["intent"] = None
    return posture


def write_manifest(out_dir: Path, cfg: RunConfig, repo: Path) -> Path:
    """Provenance record. Written BEFORE the first row so a crashed run still
    has a manifest explaining what it was doing."""
    vcs, commit = _git_or_fossil(repo)
    man = {
        "schema_version": SCHEMA_VERSION,
        "run_id": cfg.run_id,
        "started_utc": datetime.now(UTC).isoformat(),
        "label": cfg.label,
        "interval_s": cfg.interval_s,
        "duration_s": cfg.duration_s,
        "audio_seconds": cfg.audio_seconds,
        "retain_frames_days": cfg.retain_frames_days,
        "vcs": vcs,
        "commit": commit,
        "machine": _machine_id(),
        "kernel": os.uname().release,
        "python": sys.version.split()[0],
        "consent": {
            "tier": cfg.tier.value,
            "permission_flag": True,
            "consent_env_present": os.environ.get("DATA_COLLECT_CONSENT") == "1",
        },
        "dataset_disclaimer": (
            "Single machine, single bearing. Not a population result. Acoustic "
            "features only; no PCM retained. No network transmission."
        ),
    }
    # Fan-control posture is part of the experimental condition, not an
    # afterthought. The enforcer writes to the EC every 1.5 s to hold the
    # profile; that is both the fan's operating point AND potentially audible
    # coil activity in the acoustic channel. A dataset that does not record
    # this cannot be interpreted later.
    man["fan_control_posture"] = _fan_control_posture()
    man.update(manifest_fields(cfg.tier))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "manifest.json"
    path.write_text(json.dumps(man, indent=2) + "\n", encoding="utf-8")
    return path


def write_status(out_dir: Path, cfg: RunConfig, *, active: bool, tick: int, message: str = "") -> Path:
    """Live status file the Mint applet polls.

    The applet is a safety feature as much as a convenience: it exists so a
    human can see that collection is running, and the cadence is a real number
    so the animation is tied to the sample rate rather than to taste.
    """
    p = out_dir / "status.json"
    p.write_text(
        json.dumps(
            {
                "active": active,
                "tier": cfg.tier.value,
                "interval_s": cfg.interval_s,
                "tick": tick,
                "run_id": cfg.run_id,
                "started_utc": datetime.now(UTC).isoformat(),
                "message": message,
                "n_sources": len(sources_for(cfg.tier)),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return p


class _Stopped(Exception):
    """Raised in the tick loop when a supervisor asks us to stop."""


def _install_signal_handlers() -> None:
    def _handler(signum: int, _frame: object) -> None:
        raise _Stopped(f"signal {signum}")

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):  # not on the main thread
            pass


def _repo_root() -> Path:
    """The repository root.

    This module lives at packages/data-collect/data_collect/runner.py, so the
    root is not a fixed number of levels up. It is walked to, so the output
    lands beside the other members' data no matter where the package is
    installed.
    """
    return repo_root()


def collect(cfg: RunConfig, *, repo: Path | None = None) -> int:
    repo = repo or _repo_root()
    out_dir = cfg.out_root / f"collect_{cfg.run_id}_{cfg.tier.value}_{cfg.label}"
    out_dir.mkdir(parents=True, exist_ok=True)

    cols = columns_for(cfg.tier)
    names = [c for c in cols if c not in ("ts_utc", "tier", "run_id", "tick", "elapsed_s")]
    # The counters are cumulative since boot, so each one gets a delta
    # column: the raw value says "how many since boot", the delta says "how
    # many during this run". A reboot in the middle of a long run drops the
    # raw counter back to zero — the delta is what stays meaningful.
    counter_names = [
        s.name for s in sources_for(cfg.tier) if s.kind.value == "counter"
    ]
    previous: dict[str, int] = {}

    _install_signal_handlers()
    man = write_manifest(out_dir, cfg, repo)
    rows_path = out_dir / "rows.csv"
    t_start = time.time()
    tick = 0
    deadline = t_start + cfg.duration_s if cfg.duration_s else None

    with rows_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        fh.flush()
        try:
            while deadline is None or time.time() < deadline:
                t0 = time.time()
                vals = readers.read_all(names, cfg.tier, audio_seconds=cfg.audio_seconds)

                # Derived flag: did any fan reading exceed the fan's own
                # declared ceiling? Recorded rather than corrected.
                bad = 0
                for i, claim in ((1, 3900), (3, 3500)):
                    raw = vals.get(f"rpm{i}", "")
                    try:
                        if raw and int(raw) > claim:
                            bad = 1
                    except ValueError:
                        pass
                if "rpm_fault" in vals:
                    vals["rpm_fault"] = str(bad)

                row = {
                    "ts_utc": datetime.now(UTC).isoformat(),
                    "tier": cfg.tier.value,
                    "run_id": cfg.run_id,
                    "tick": str(tick),
                    "elapsed_s": f"{t0 - t_start:.3f}",
                }
                row.update({k: vals.get(k, "") for k in names})
                # Deltas for the cumulative counters. A counter that went
                # backwards (a reboot) contributes 0, not a negative number:
                # the events before the reboot are in the previous row, and a
                # negative delta would be a fiction.
                for name in counter_names:
                    raw = vals.get(name, "")
                    delta = ""
                    try:
                        current = int(raw)
                    except (TypeError, ValueError):
                        current = None
                    if current is not None:
                        last = previous.get(name)
                        delta = str(0 if last is None else max(0, current - last))
                        previous[name] = current
                    row[f"{name}_delta"] = delta
                w.writerow({c: row.get(c, "") for c in cols})
                fh.flush()

                tick += 1
                write_status(out_dir, cfg, active=True, tick=tick)
                spent = time.time() - t0
                if deadline is not None and time.time() >= deadline:
                    break
                time.sleep(max(0.0, cfg.interval_s - spent))
        except KeyboardInterrupt:
            write_status(out_dir, cfg, active=False, tick=tick, message="interrupted")
        except _Stopped:
            # SIGTERM from a supervisor. Python does not convert SIGTERM into
            # KeyboardInterrupt, so without this the process would die with
            # status.json still saying active=true and the applet would show a
            # phantom COLLECTING banner indefinitely.
            write_status(out_dir, cfg, active=False, tick=tick, message="stopped (SIGTERM)")
        finally:
            write_status(out_dir, cfg, active=False, tick=tick,
                         message=f"complete: {tick} ticks")

    print(f"wrote {rows_path}")
    print(f"manifest {man}")
    return 0


def validate_dataset(run_dir: Path) -> tuple[bool, str]:
    """Gate the analysis step on provenance. Deliberately strict."""
    man = run_dir / "manifest.json"
    rows = run_dir / "rows.csv"
    if not man.exists():
        return False, "no manifest.json — this dataset has no provenance and is not analysable"
    if not rows.exists():
        return False, "no rows.csv"
    try:
        m = json.loads(man.read_text())
    except (OSError, ValueError) as f:
        return False, f"unreadable manifest: {f}"
    version = m.get("schema_version")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        return False, (
            f"schema_version {version} is not one of "
            f"{list(SUPPORTED_SCHEMA_VERSIONS)}; regenerate or migrate rather than guess"
        )
    for key in ("run_id", "tier", "columns", "sources", "commit", "machine"):
        if key not in m:
            return False, f"manifest missing required field {key!r}"
    with rows.open(encoding="utf-8") as fh:
        header = next(csv.reader(fh), None)
    if header != m["columns"]:
        return False, "rows.csv header does not match manifest columns"
    return True, "ok"


def main(argv: list[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(
        prog="data_collect",
        description="Tiered sensor collection for the fan degradation study. "
                    "Read packages/data-collect/CONSENT.md first.",
    )
    p.add_argument("--tier", choices=[t.value for t in Tier], default=None,
                   help="collection depth (no default; must be stated)")
    p.add_argument("--interval", type=float, default=5.0, help="seconds between ticks")
    p.add_argument("--duration", type=float, default=None, help="seconds; omit to run until Ctrl-C")
    p.add_argument("--count", type=int, default=None, help="alternative to --duration")
    p.add_argument("--audio-seconds", type=float, default=0.5, help="0 disables audio")
    p.add_argument("--label", default="run")
    p.add_argument("--out", default=None, help="output root (default: <repo>/data)")
    p.add_argument("--i-have-permission", action="store_true",
                   help="I own this machine or have explicit permission to instrument it")
    p.add_argument("--camera-ok", action="store_true",
                   help="tier 'full' activates /dev/video0; separate from general permission")
    a = p.parse_args(argv)

    if a.tier is None:
        print("refusing to collect: --tier is required (light|medium|full)", file=sys.stderr)
        print(describe_plan(Tier.LIGHT), file=sys.stderr)
        return 2

    c = resolve(a.tier, permission=a.i_have_permission, camera_ok=a.camera_ok)
    if not c.granted:
        print(c.refusal(), file=sys.stderr)
        print("", file=sys.stderr)
        print(describe_plan(c.tier), file=sys.stderr)
        return 3

    repo = _repo_root()
    out = Path(a.out) if a.out else repo / "data"
    duration = a.duration
    if a.count is not None:
        duration = a.count * a.interval

    cfg = RunConfig(
        tier=c.tier,
        interval_s=a.interval,
        duration_s=duration,
        audio_seconds=a.audio_seconds,
        out_root=out,
        label=a.label,
    )
    print(f"consent granted: tier={c.tier.value} permission={c.permission_ok} camera={c.camera_ok}")
    return collect(cfg, repo=repo)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
