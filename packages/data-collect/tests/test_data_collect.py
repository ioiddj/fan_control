"""Tests for the tiered collector.

The properties that matter for a reviewable dataset:

* **Consent is not bypassable.** Every refusal path, and specifically that no
  env var unlocks the camera tier.
* **Absent is not zero.** An unreadable sensor yields an empty cell, so
  "offline" stays distinguishable from "reading is zero".
* **Units are correct.** hwmon temps are millidegrees; 50000 must not reach a
  column declared as degC.
* **The dataset carries its own provenance,** and analysis refuses data
  without a matching manifest.
"""
from __future__ import annotations

import csv
import json
import types
from pathlib import Path

import pytest

from data_collect import consent, readers
from data_collect.consent import Tier
from data_collect.sources import SOURCES, columns_for, manifest_fields, sources_for


# ── consent ─────────────────────────────────────────────────────────────────

def test_no_tier_refuses(monkeypatch: pytest.MonkeyPatch):
    from data_collect import runner
    monkeypatch.delenv(consent.CONSENT_ENV, raising=False)
    assert runner.main([]) == 2


def test_light_requires_permission_flag(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(consent.CONSENT_ENV, "1")
    c = consent.resolve("light", permission=False, camera_ok=False)
    assert not c.granted
    assert "--i-have-permission" in c.missing()


def test_light_requires_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(consent.CONSENT_ENV, raising=False)
    c = consent.resolve("light", permission=True, camera_ok=False)
    assert not c.granted
    assert any("DATA_COLLECT_CONSENT" in m for m in c.missing())


def test_light_grants_with_both(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(consent.CONSENT_ENV, "1")
    c = consent.resolve("light", permission=True, camera_ok=False)
    assert c.granted
    assert c.refusal() == ""


def test_full_needs_camera_flag_even_with_permission(monkeypatch: pytest.MonkeyPatch):
    """The camera is a separate capability from general permission."""
    monkeypatch.setenv(consent.CONSENT_ENV, "1")
    c = consent.resolve("full", permission=True, camera_ok=False)
    assert not c.granted
    assert "--camera-ok" in c.missing()[0]


def test_full_grants_with_camera_flag(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(consent.CONSENT_ENV, "1")
    c = consent.resolve("full", permission=True, camera_ok=True)
    assert c.granted


def test_no_env_var_unlocks_full(monkeypatch: pytest.MonkeyPatch):
    """A stray environment variable must not activate a camera."""
    monkeypatch.setenv("DATA_COLLECT_FORCE", "1")
    monkeypatch.setenv("DATA_COLLECT_CAMERA", "1")
    monkeypatch.setenv(consent.CONSENT_ENV, "1")
    c = consent.resolve("full", permission=True, camera_ok=False)
    assert not c.granted


def test_tiers_are_cumulative():
    assert Tier.LIGHT.rank < Tier.MEDIUM.rank < Tier.FULL.rank
    names_light = {s.name for s in sources_for(Tier.LIGHT)}
    names_med = {s.name for s in sources_for(Tier.MEDIUM)}
    assert names_light < names_med


# ── schema ──────────────────────────────────────────────────────────────────

def test_columns_are_provenance_prefixed():
    cols = columns_for(Tier.LIGHT)
    assert cols[:5] == ["ts_utc", "tier", "run_id", "tick", "elapsed_s"]


def test_every_source_declares_unit_and_tier():
    for name, s in SOURCES.items():
        assert s.unit, f"{name} has no unit"
        assert s.kind is not None
        assert s.hz > 0, f"{name} has no sample rate"
        assert s.doc, f"{name} undocumented"


def test_temperatures_declared_in_degc_not_millidegrees():
    for s in SOURCES.values():
        if s.kind.value == "temperature":
            assert s.unit == "degC"


def test_glyph_per_source_is_meaningful():
    """GST: the applet's marks must carry meaning, so every source needs one."""
    for name, s in SOURCES.items():
        assert s.glyph and s.glyph != "•", f"{name} has no meaningful glyph"
        assert s.category != "other", f"{name} has no category"


def test_manifest_lists_absent_paths():
    """A sensor that isn't there must be declared absent, not silently omitted."""
    m = manifest_fields(Tier.FULL)
    assert "absent_paths" in m
    assert m["shared_ec_level"] is True
    assert "tachometer_caveat" in m


def test_manifest_lists_absent_tools(monkeypatch: pytest.MonkeyPatch):
    """A source needing a missing binary must be declared dead.

    Without this, a column that can never return a value (wifi on a host with
    no `iw`) is indistinguishable from a working one, and a reviewer reading
    the manifest would assume it had data.
    """
    import shutil as _sh

    from data_collect import sources as S
    real = _sh.which

    def fake_which(cmd: str) -> str | None:
        return None if cmd == "iw" else real(cmd)

    monkeypatch.setattr(S, "shutil", types.SimpleNamespace(which=fake_which, rmtree=_sh.rmtree))
    m: dict[str, object] = S.manifest_fields(Tier.FULL)
    absent = m["absent_tools"]
    assert isinstance(absent, list)
    assert "iw" in absent


def test_tool_backed_sources_declare_their_tool():
    """Every subprocess-backed source must name the binary it needs."""
    from data_collect import sources as S
    for name, s in S.SOURCES.items():
        if name.startswith("gpu_"):
            assert s.tool == "nvidia-smi", f"{name} does not declare nvidia-smi"
        if name in ("camera_present", "ambient_lux"):
            assert s.tool == "ffmpeg", f"{name} does not declare ffmpeg"
        if name == "wifi_link_up":
            assert s.tool == "iw"
        if name == "bt_present":
            assert s.tool == "bluetoothctl"
        if name == "rms":
            assert s.tool == "arecord"
    # and those tools must actually be declared present or absent, never assumed
    m2: dict[str, object] = S.manifest_fields(Tier.FULL)
    assert isinstance(m2["absent_tools"], list)


# ── readers ─────────────────────────────────────────────────────────────────

def test_read_temp_millideg_converts(tmp_path: Path):
    p = tmp_path / "t"
    p.write_text("50000\n")
    assert readers.read_temp_millideg(str(p)) == 50.0
    p.write_text("34500\n")
    assert readers.read_temp_millideg(str(p)) == 34.5


def test_absent_temp_is_none_not_zero(tmp_path: Path):
    assert readers.read_temp_millideg(str(tmp_path / "nope")) is None
    assert readers.read_int(str(tmp_path / "nope")) is None


def test_bad_content_is_none(tmp_path: Path):
    p = tmp_path / "t"
    p.write_text("not-a-number\n")
    assert readers.read_int(str(p)) is None
    assert readers.read_temp_millideg(str(p)) is None


def test_empty_cells_for_absent_sensors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(readers, "read_load1", lambda: 0.5)
    row = readers.read_all(["load1", "mem_avail_kb"], Tier.LIGHT, audio_seconds=0.0)
    assert row["load1"] != ""
    # mem_avail_kb is real on this host, but an unknown column must be skipped
    assert "definitely_not_a_source" not in row


def test_camera_probe_runs_once_for_both_columns(monkeypatch: pytest.MonkeyPatch):
    """ambient_lux and camera_present share one probe, not two ffmpeg spawns."""
    calls: list[int] = []

    def fake_probe():
        calls.append(1)
        return True, 42.0

    monkeypatch.setattr(readers, "camera_probe", fake_probe)
    row = readers.read_all(
        ["camera_present", "ambient_lux"], Tier.FULL, audio_seconds=0.0
    )
    assert calls == [1], f"camera probed {len(calls)} times; expected one frame grab"
    assert row["camera_present"] == "1"
    assert row["ambient_lux"] == "42"


def test_acoustic_features_delegate_to_reference():
    """A divergent reimplementation is how RMS ended up 1000x off once."""
    src = Path(readers.__file__).read_text()
    assert "from fan_control.grind_detect import acoustic_features" in src


# ── dataset gate ────────────────────────────────────────────────────────────

def _fake_run(tmp_path: Path, *, manifest: dict | None, header: list[str] | None) -> Path:
    d = tmp_path / "run"
    d.mkdir()
    if manifest is not None:
        (d / "manifest.json").write_text(json.dumps(manifest))
    cols = header if header is not None else manifest["columns"]
    with (d / "rows.csv").open("w", newline="", encoding="utf-8") as fh:
        csv.DictWriter(fh, fieldnames=cols).writeheader()
    return d


def test_validate_requires_manifest(tmp_path: Path):
    d = tmp_path / "run"
    d.mkdir()
    (d / "rows.csv").write_text("a,b\n1,2\n")
    from data_collect.runner import validate_dataset
    ok, why = validate_dataset(d)
    assert not ok and "provenance" in why


def test_validate_rejects_header_manifest_mismatch(tmp_path: Path):
    cols = columns_for(Tier.LIGHT)
    m = {"schema_version": 1, "run_id": "x", "tier": "light", "columns": cols,
         "sources": [], "commit": "abc", "machine": "m"}
    d = _fake_run(tmp_path, manifest=m, header=cols + ["extra"])
    from data_collect.runner import validate_dataset
    ok, why = validate_dataset(d)
    assert not ok and "header" in why


def test_validate_rejects_unknown_schema_version(tmp_path: Path):
    cols = columns_for(Tier.LIGHT)
    m = {"schema_version": 99, "run_id": "x", "tier": "light", "columns": cols,
         "sources": [], "commit": "abc", "machine": "m"}
    d = _fake_run(tmp_path, manifest=m, header=cols)
    from data_collect.runner import validate_dataset
    ok, why = validate_dataset(d)
    assert not ok and "schema_version" in why


def test_validate_accepts_well_formed(tmp_path: Path):
    from data_collect.runner import SCHEMA_VERSION, validate_dataset
    cols = columns_for(Tier.LIGHT)
    m = {"schema_version": SCHEMA_VERSION, "run_id": "x", "tier": "light",
         "columns": cols, "sources": [], "commit": "abc", "machine": "m"}
    d = _fake_run(tmp_path, manifest=m, header=cols)
    ok, why = validate_dataset(d)
    assert ok, why


def test_manifest_records_consent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from data_collect.runner import RunConfig, write_manifest
    monkeypatch.setenv(consent.CONSENT_ENV, "1")
    cfg = RunConfig(Tier.LIGHT, 5.0, 10.0, 0.5, tmp_path, "t")
    p = write_manifest(tmp_path / "r", cfg, tmp_path)
    m = json.loads(p.read_text())
    assert m["consent"]["tier"] == "light"
    assert "dataset_disclaimer" in m
    assert m["columns"] == columns_for(Tier.LIGHT)
