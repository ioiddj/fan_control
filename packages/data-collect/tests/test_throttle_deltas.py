"""The throttle event counters: durable, and recorded as deltas.

Two things this file pins, because both were broken in a way that produced no
error at all:

1. **The event series must survive a reboot.** The counters live in sysfs and
   reset at boot; the *history* was written to /tmp, which is a tmpfs on this
   host. So the series — the thing the study actually needs — died with the
   machine, silently.
2. **The sampler must record deltas.** A cumulative counter says "how many
   since boot", which is not the quantity the study asks for ("how many
   throttling events during this run"), and it is nonsense across a reboot in
   the middle of a run.

The guard's log line format is asserted too, because a timestamp without a
date cannot be placed on a timeline that crosses midnight.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from data_collect.consent import Tier
from data_collect.sources import SOURCES, columns_for, sources_for


# ── the collector records deltas ────────────────────────────────────────────

def test_every_counter_gets_a_delta_column():
    cols = columns_for(Tier.LIGHT)
    counters = [s.name for s in sources_for(Tier.LIGHT) if s.kind.value == "counter"]
    assert counters, "no counter sources at all"
    for name in counters:
        assert name in cols
        assert f"{name}_delta" in cols, f"{name} has no delta column"


def test_the_throttle_counters_are_counters():
    """Both the package and the per-core totals are recorded.

    The package counter answers "was the package throttled"; the core total
    answers "how much of the machine was throttling", which is a different
    question and a different number.
    """
    pkg = SOURCES["throttle_pkg"]
    core = SOURCES["throttle_core"]
    assert pkg.kind.value == "counter"
    assert core.kind.value == "counter"
    assert "package_throttle_count" in (pkg.path or "")
    assert core.derived, "the core total is summed across cpus, so it is derived"


def _run_with_rows(tmp_path: Path, rows: list[dict[str, str]], monkeypatch) -> Path:
    """Run the collector over a fixed sequence of readings."""
    from data_collect import runner
    from data_collect.consent import Tier as T

    seq = list(rows)

    def fake_read_all(names, tier, *, audio_seconds):
        return dict(seq.pop(0)) if seq else {}

    monkeypatch.setattr(runner.readers, "read_all", fake_read_all)
    cfg = runner.RunConfig(T.LIGHT, 0.01, 0.2, 0.0, tmp_path, "deltatest")
    runner.collect(cfg, repo=tmp_path)
    out = next(tmp_path.glob("collect_*"))
    return out


def test_the_delta_is_the_difference_between_ticks(tmp_path: Path, monkeypatch):
    rows = [
        {"throttle_pkg": "100", "throttle_core": "10"},
        {"throttle_pkg": "103", "throttle_core": "12"},
        {"throttle_pkg": "103", "throttle_core": "12"},
    ]
    out = _run_with_rows(tmp_path, rows, monkeypatch)
    with (out / "rows.csv").open(newline="", encoding="utf-8") as fh:
        data = list(csv.DictReader(fh))
    # Only the ticks where the counter was actually read carry a delta.
    rows_with_readings = [r for r in data if r.get("throttle_pkg")]
    deltas = [r["throttle_pkg_delta"] for r in rows_with_readings]
    assert deltas[0] == "0", "the first tick has nothing to compare against"
    assert deltas[1] == "3", f"the 100->103 step is wrong: {deltas}"
    assert deltas[2] == "0", f"an unchanged counter must give 0, not {deltas}"


def test_a_counter_reset_gives_zero_not_a_negative(tmp_path: Path, monkeypatch):
    """A reboot in the middle of a run resets the counter.

    The events before the reboot are already in the earlier row, so the delta
    across the reset is 0. A negative number would be a fiction: those events
    did not happen in the interval.
    """
    rows = [
        {"throttle_pkg": "500", "throttle_core": "50"},
        {"throttle_pkg": "3", "throttle_core": "1"},
    ]
    out = _run_with_rows(tmp_path, rows, monkeypatch)
    with (out / "rows.csv").open(newline="", encoding="utf-8") as fh:
        data = list(csv.DictReader(fh))
    read = [r for r in data if r.get("throttle_pkg")]
    assert read[-1]["throttle_pkg_delta"] == "0"
    assert read[-1]["throttle_core_delta"] == "0"


def test_an_absent_counter_leaves_the_delta_empty(tmp_path: Path, monkeypatch):
    """Absent is not zero: an unreadable counter yields an empty cell.

    Writing 0 would say "no throttling happened", which is a different claim
    from "the counter could not be read".
    """
    rows = [
        {"throttle_pkg": "", "throttle_core": ""},
        {"throttle_pkg": "7", "throttle_core": "2"},
    ]
    out = _run_with_rows(tmp_path, rows, monkeypatch)
    with (out / "rows.csv").open(newline="", encoding="utf-8") as fh:
        data = list(csv.DictReader(fh))
    read = [r for r in data if r.get("throttle_pkg")]
    # The first *readable* value establishes the baseline, so the next one
    # has something to compare against.
    assert read[0]["throttle_pkg_delta"] == "0"
    # A tick where the counter could not be read says nothing about its delta.
    blank = [r for r in data if not r.get("throttle_pkg")]
    if blank:
        assert blank[0]["throttle_pkg_delta"] == ""


def test_the_manifest_records_the_new_schema(tmp_path: Path, monkeypatch):
    from data_collect import runner
    from data_collect.consent import Tier as T

    cfg = runner.RunConfig(T.LIGHT, 0.01, 0.05, 0.0, tmp_path, "v")
    path = runner.write_manifest(tmp_path / "r", cfg, tmp_path)
    man = json.loads(path.read_text())
    assert man["schema_version"] == runner.SCHEMA_VERSION
    assert man["columns"] == columns_for(T.LIGHT)
    assert "throttle_pkg_delta" in man["columns"]


def test_an_older_dataset_is_still_readable(tmp_path: Path):
    """A schema-1 dataset has no delta columns; it is still a valid dataset."""
    from data_collect.runner import validate_dataset

    cols = columns_for(Tier.LIGHT)
    old_cols = [c for c in cols if not c.endswith("_delta")]
    d = tmp_path / "run"
    d.mkdir()
    man = {"schema_version": 1, "run_id": "x", "tier": "light", "columns": old_cols,
           "sources": [], "commit": "abc", "machine": "m"}
    (d / "manifest.json").write_text(json.dumps(man))
    with (d / "rows.csv").open("w", newline="", encoding="utf-8") as fh:
        csv.DictWriter(fh, fieldnames=old_cols).writeheader()
    ok, why = validate_dataset(d)
    assert ok, why


# ── the guard's log is durable, and stamps the throttle counters ────────────

def test_the_guard_log_lives_outside_tmpfs():
    """A log in /tmp is a log that dies with the boot.

    The throttle event series is the dataset the study needs, and /tmp is a
    tmpfs on this host, so the log path is asserted to be somewhere durable.
    """
    from fan_control import thermal_guard

    assert "/tmp" not in str(thermal_guard.LOG_PATH), (
        f"the guard's event log is in tmpfs: {thermal_guard.LOG_PATH}"
    )
    assert thermal_guard.FALLBACK_LOG_PATH != thermal_guard.LOG_PATH


def test_the_log_line_carries_a_date(monkeypatch, tmp_path):
    """A time without a date cannot be placed on a timeline crossing midnight."""
    from fan_control import thermal_guard

    monkeypatch.setattr(thermal_guard, "LOG_PATH", tmp_path / "guard.log")
    monkeypatch.setattr(thermal_guard, "FALLBACK_LOG_PATH", tmp_path / "unused.log")
    thermal_guard.log("THROTTLE pkg=1 core=0")
    text = (tmp_path / "guard.log").read_text()
    assert "THROTTLE pkg=1 core=0" in text
    assert text.startswith("[20"), f"no ISO date in the log line: {text!r}"


def test_the_throttle_counters_are_read_from_the_kernel():
    from fan_control import thermal_guard

    package, core = thermal_guard.read_throttle_counts()
    # On this host both exist; on a machine without them they are None, and
    # the guard must not crash on that.
    assert package is None or isinstance(package, int)
    assert core is None or isinstance(core, int)
