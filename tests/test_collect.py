"""Tests for the sensor collector.

The collector is the input to the grind/thermal study, so what matters is that
a row is faithful. Two failure modes drove these tests:

* ``0`` coerced to ``""`` — the EC level 0 (both fans off) is the single most
  informative value in the whole dataset, and an ``or ""`` idiom erased it.
* Tachometer values above the fan's own declared maximum, which on this machine
  are a known sensor fault rather than a real reading.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from fan_control import collect


def _row(headers: list[str], values: dict[str, str]) -> dict[str, str]:
    return {c: values.get(c, "") for c in headers}


def test_schema_extends_legacy_exp_columns():
    """Old exp_*.csv files must stay comparable with collected rows."""
    legacy = [
        "ts", "label", "pkg_c", "cpu_c", "gpu_c", "rpm1", "rpm3",
        "pwm1", "pwm3", "en1", "en3", "lvl1", "lvl3", "load1",
    ]
    assert list(collect.COLUMNS[: len(legacy)]) == legacy


def test_zero_level_is_recorded_not_blanked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """EC level 0 is a real, critical reading. It must never become ''."""
    hwmon = tmp_path / "hwmon"
    hwmon.mkdir()
    (hwmon / "fan1_input").write_text("0\n")
    (hwmon / "fan3_input").write_text("0\n")
    (hwmon / "pwm1").write_text("0\n")
    (hwmon / "pwm3").write_text("0\n")
    (hwmon / "pwm1_enable").write_text("1\n")
    (hwmon / "pwm3_enable").write_text("1\n")
    monkeypatch.setattr(collect, "LEVEL_NODES", {1: tmp_path / "cd1", 3: tmp_path / "cd3"})
    for node in (tmp_path / "cd1", tmp_path / "cd3"):
        node.mkdir()
        (node / "cur_state").write_text("0\n")

    s = collect.take_sample(hwmon, "test", audio_seconds=0.0)
    assert s.values["lvl1"] == "0"
    assert s.values["lvl3"] == "0"
    assert s.values["pwm1"] == "0"
    assert s.values["en1"] == "1"


def test_implausible_rpm_is_flagged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """fan3 has reported 4800 rpm against a 3500 max. Flag, do not launder."""
    hwmon = tmp_path / "hwmon"
    hwmon.mkdir()
    (hwmon / "fan3_input").write_text("4800\n")
    monkeypatch.setattr(collect, "LEVEL_NODES", {})
    s = collect.take_sample(hwmon, "test", audio_seconds=0.0)
    assert s.values["rpm3_implausible"] == "1"


def test_plausible_rpm_not_flagged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    hwmon = tmp_path / "hwmon"
    hwmon.mkdir()
    (hwmon / "fan3_input").write_text("2900\n")
    monkeypatch.setattr(collect, "LEVEL_NODES", {})
    s = collect.take_sample(hwmon, "test", audio_seconds=0.0)
    assert s.values["rpm3_implausible"] == "0"


def test_shared_level_flag_is_always_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A future analyst must not read lvl3 as an independent GPU-fan control."""
    hwmon = tmp_path / "hwmon"
    hwmon.mkdir()
    monkeypatch.setattr(collect, "LEVEL_NODES", {})
    s = collect.take_sample(hwmon, "test", audio_seconds=0.0)
    assert s.values["lvl_shared"] == "1"


def test_missing_hwmon_does_not_raise(tmp_path: Path):
    """No dell_smm (e.g. another machine) must yield a row, not a crash."""
    s = collect.take_sample(None, "no-hwmon", audio_seconds=0.0)
    assert s.values["label"] == "no-hwmon"
    assert s.values["rpm1"] == ""


def test_collector_writes_header_and_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(collect, "LEVEL_NODES", {})
    repo = tmp_path / "repo"
    repo.mkdir()
    with collect.Collector(repo, "unit", audio_seconds=0.0) as col:
        for _ in range(3):
            col.tick(None)
    text = col.csv_path.read_text()
    assert text.count("\n") == 4  # header + 3
    assert col.manifest_path.exists()


def test_manifest_records_reproducibility_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(collect, "LEVEL_NODES", {})
    repo = tmp_path / "repo"
    repo.mkdir()
    m = collect.manifest(repo)
    assert "fossil_trunk" in m
    assert "kernel" in m
    assert "shared_ec_level" in m
    assert m["shared_ec_level"] is True
    assert "tachometer_caveat" in m
    assert list(m["schema_columns"]) == list(collect.COLUMNS)


def test_throttle_delta_is_a_real_increment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Throttle events are the strongest ground-truth label of 'too hot'."""
    counter = tmp_path / "pkg_count"
    counter.write_text("100\n")
    monkeypatch.setattr(collect, "THROTTLE_PKG", counter)
    monkeypatch.setattr(collect, "LEVEL_NODES", {})
    repo = tmp_path / "repo"
    repo.mkdir()
    with collect.Collector(repo, "unit", audio_seconds=0.0) as col:
        col.tick(None)
        counter.write_text("107\n")
        s = col.tick(None)
    assert s.values["throttle_pkg_delta"] == "7"


def test_written_row_has_exactly_the_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(collect, "LEVEL_NODES", {})
    repo = tmp_path / "repo"
    repo.mkdir()
    with collect.Collector(repo, "unit", audio_seconds=0.0) as col:
        col.tick(None)
    with col.csv_path.open(encoding="utf-8") as fh:
        got = next(csv.reader(fh))
    assert got == list(collect.COLUMNS)
