"""Tests for the intent store (fan_control.intent).

The store is the persistence spine: whatever a control surface writes here is
what the root enforcer holds. So the tests care less about the happy path
than about the ways it could lie — a silently clamped map, a partial write, a
torn file, or a legacy file silently taking precedence.

Run with:
    .venv/bin/pytest tests/test_intent.py -v
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from fan_control import intent


@pytest.fixture
def store(tmp_path):
    return tmp_path / "desired.json"


# ── round trip ─────────────────────────────────────────────────────────────

def test_from_map_encodes_auto_off_and_duty():
    got = intent.from_map({1: 255, 3: 0, 5: -1})
    assert got[1].duty == 255 and not got[1].off and not got[1].auto
    assert got[3].duty == 0 and got[3].off
    assert got[5].duty == -1 and got[5].auto


def test_duty_is_clamped_to_the_pwm_range():
    assert intent.from_map({1: 9999})[1].pwm == 255
    assert intent.from_map({1: -40})[1].auto is True


def test_round_trip_through_disk(store):
    original = intent.from_map({1: 255, 3: 0})
    intent.save(original, path=store)
    assert intent.load(store) == original


def test_saved_file_is_world_readable_and_stable(store):
    intent.save(intent.from_map({1: 255, 3: 0}), path=store)
    assert oct(store.stat().st_mode)[-3:] == "644"
    # No temp files left behind.
    leftovers = [p.name for p in store.parent.iterdir() if p.name != store.name]
    assert leftovers == []


def test_dumps_is_deterministic(store):
    a = intent.from_map({3: 0, 1: 255})
    b = intent.from_map({1: 255, 3: 0})
    assert intent.dumps(a) == intent.dumps(b)


# ── safety policy is enforced at the persistence boundary ──────────────────

def test_save_refuses_cpu_fan_off(store):
    with pytest.raises(intent.IntentRefused):
        intent.save(intent.from_map({1: 0, 3: 255}), path=store)
    assert not store.exists(), "a refused intent must not reach the disk"


def test_commit_refuses_cpu_fan_off(store):
    with pytest.raises(intent.IntentRefused):
        intent.commit({1: 0, 3: 255}, path=store)
    assert not store.exists()


def test_commit_persists_the_compensated_map_not_the_request(store):
    # GPU off with CPU merely on must store CPU at max, because that is what
    # the enforcer will actually hold.
    got = intent.commit({1: 120, 3: 0}, path=store)
    assert got[1].duty == 255
    assert intent.load(store)[1].duty == 255


# ── robustness: the file is read by a root daemon, unattended ──────────────

def test_corrupt_file_reads_as_no_intent(store, monkeypatch):
    monkeypatch.setattr(intent, "INTENT_PATH", store)
    monkeypatch.setattr(intent, "LEGACY_PATH", store.parent / "absent.json")
    store.write_text("{not json")
    assert intent.load(store) == {}


def test_explicit_path_is_never_substituted(store, tmp_path, monkeypatch):
    """Naming a file is a claim about which file is meant — honour it."""
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"fans": {"1": {"pwm": 111, "off": False, "auto": False}}}))
    monkeypatch.setattr(intent, "INTENT_PATH", store)
    monkeypatch.setattr(intent, "LEGACY_PATH", other)
    store.write_text("{not json")
    assert intent.load(store) == {}
    assert intent.load()[1].duty == 111


def test_corrupt_primary_falls_through_to_legacy(tmp_path, store, monkeypatch):
    store.write_text("{not json")
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"fans": {"1": {"pwm": 200, "off": False, "auto": False}}}))
    monkeypatch.setattr(intent, "INTENT_PATH", store)
    monkeypatch.setattr(intent, "LEGACY_PATH", legacy)
    assert intent.load()[1].duty == 200


def test_legacy_bare_map_is_still_understood(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"fans": {"1": 255, "3": 0}}))
    monkeypatch.setattr(intent, "INTENT_PATH", tmp_path / "absent.json")
    monkeypatch.setattr(intent, "LEGACY_PATH", legacy)
    got = intent.load()
    assert got[1].duty == 255 and got[3].off is True


def test_unparseable_keys_are_skipped_not_fatal(store):
    store.write_text(json.dumps({"fans": {"1": {"pwm": 255}, "bogus": {"pwm": 1}}}))
    got = intent.load(store)
    assert set(got) == {1}


def test_a_failed_write_leaves_the_previous_intent_intact(store, monkeypatch):
    intent.save(intent.from_map({1: 255, 3: 0}), path=store)
    before = store.read_text()
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        intent.save(intent.from_map({1: 200, 3: 255}), path=store)
    assert store.read_text() == before
    assert [p for p in store.parent.iterdir() if p.name != store.name] == []


def test_missing_directories_are_created(tmp_path):
    nested = tmp_path / "a" / "b" / "desired.json"
    intent.save(intent.from_map({1: 255}), path=nested)
    assert nested.exists()


# ── the enforcer's own file format must stay loadable ──────────────────────

def test_reads_the_file_shipped_on_this_machine():
    """The real /etc file must load; format drift here breaks the daemon."""
    real = Path("/etc/fan-control/desired.json")
    if not real.exists():
        pytest.skip("no system intent file on this host")
    got = intent.load(real)
    assert got, f"{real} exists but parsed as empty"
    assert all(isinstance(i.duty, int) for i in got.values())


def test_describe_is_readable():
    assert intent.describe(intent.from_map({1: 255, 3: 0})) == "fan1 pwm=255, fan3 off"
    assert intent.describe({}) == "no intent recorded"
