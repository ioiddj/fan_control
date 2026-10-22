"""Tests for the supervised long-run wrapper.

Written because the previous bash implementation produced two real bugs in one
afternoon, neither obvious at the call site:

* it invoked the collector by file path, which fails on relative imports
* argument handling and string assembly in shell were wrong in ways that
  produced misleading errors

The properties that matter here are the consent and fan-control invariants.
Anything that mutates must go through the same gates, and the tests assert the
refusals rather than the happy path alone.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_collect import long_run  # noqa: E402


# ── options / argument parsing ──────────────────────────────────────────────

def test_start_defaults_are_conservative():
    p = long_run.build_parser()
    a = p.parse_args(["start"])
    assert a.tier == "light"
    assert a.interval == 5.0
    assert a.hours == 24.0
    # the long-run posture must be opt-in, never the default
    assert a.stop_fan_control is False
    assert a.camera_ok is False


def test_stop_fan_control_is_opt_in_only():
    a = long_run.build_parser().parse_args(["start", "--stop-fan-control"])
    assert a.stop_fan_control is True


def test_full_tier_requires_the_camera_flag_explicitly():
    a = long_run.build_parser().parse_args(["start", "--tier", "full", "--camera-ok"])
    assert a.tier == "full" and a.camera_ok is True
    b = long_run.build_parser().parse_args(["start", "--tier", "full"])
    assert b.camera_ok is False


def test_unknown_tier_is_rejected_by_the_parser():
    with pytest.raises(SystemExit):
        long_run.build_parser().parse_args(["start", "--tier", "mongodb"])


def test_duration_is_derived_from_hours():
    o = long_run.Options("light", 5.0, 2.0, "x", False, False)
    assert o.duration_s == 7200.0


def test_command_is_required():
    with pytest.raises(SystemExit):
        long_run.build_parser().parse_args([])


# ── consent: the load-bearing invariant ─────────────────────────────────────

def test_start_refuses_without_consent_env(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.delenv("DATA_COLLECT_CONSENT", raising=False)
    monkeypatch.setattr(long_run, "running_pid", lambda: None)
    with pytest.raises(long_run.Refusal) as e:
        long_run.cmd_start(long_run.Options("light", 5.0, 1.0, "x", False, False))
    assert "DATA_COLLECT_CONSENT" in str(e.value)


def test_start_refuses_when_already_running(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATA_COLLECT_CONSENT", "1")
    monkeypatch.setattr(long_run, "running_pid", lambda: 4242)
    with pytest.raises(long_run.Refusal) as e:
        long_run.cmd_start(long_run.Options("light", 5.0, 1.0, "x", False, False))
    assert "already running" in str(e.value)


def test_preflight_aborts_when_the_gate_would_not_refuse(monkeypatch: pytest.MonkeyPatch):
    """The whole point: a long run must not start against a broken consent gate."""
    class R:
        returncode = 0  # the gate accepted - catastrophic
    monkeypatch.setattr(long_run.subprocess, "run", lambda *a, **k: R())
    with pytest.raises(long_run.Refusal) as e:
        long_run._preflight("light")
    assert "PREFLIGHT FAILED" in str(e.value)


def test_preflight_passes_when_the_gate_refuses(monkeypatch: pytest.MonkeyPatch):
    class R:
        returncode = 3
    monkeypatch.setattr(long_run.subprocess, "run", lambda *a, **k: R())
    long_run._preflight("light")  # must not raise


# ── fan-control posture ─────────────────────────────────────────────────────

def test_enforcer_is_left_running_by_default(monkeypatch: pytest.MonkeyPatch, capsys):
    """Default must not stop cooling. This machine's CPU fan has hit 100C."""
    monkeypatch.setenv("DATA_COLLECT_CONSENT", "1")
    monkeypatch.setattr(long_run, "running_pid", lambda: None)
    monkeypatch.setattr(long_run, "_preflight", lambda tier: None)
    stopped: list[str] = []
    monkeypatch.setattr(long_run, "_stop_unit", lambda u: stopped.append(u) or True)
    monkeypatch.setattr(long_run, "_is_active", lambda u: True)

    class P:
        pid = 999
        def wait(self): return 0
    monkeypatch.setattr(long_run.subprocess, "Popen", lambda *a, **k: P())

    long_run.cmd_start(long_run.Options("light", 5.0, 0.01, "t", False, False))
    assert not stopped, "the enforcer must not be stopped unless asked"
    assert "left RUNNING" in capsys.readouterr().out


def test_stop_fan_control_does_stop_it(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DATA_COLLECT_CONSENT", "1")
    monkeypatch.setattr(long_run, "running_pid", lambda: None)
    monkeypatch.setattr(long_run, "_preflight", lambda tier: None)
    stopped: list[str] = []
    monkeypatch.setattr(long_run, "_stop_unit", lambda u: stopped.append(u) or True)
    monkeypatch.setattr(long_run, "_is_active", lambda u: True)
    restarted: list[str] = []
    monkeypatch.setattr(long_run, "_start_unit", lambda u: restarted.append(u) or True)

    class P:
        pid = 999
        def wait(self): return 0
    monkeypatch.setattr(long_run.subprocess, "Popen", lambda *a, **k: P())

    long_run.cmd_start(long_run.Options("light", 5.0, 0.01, "t", False, True))
    assert "fan-enforcer" in stopped
    assert "fan-enforcer" in restarted, "posture must be restored on exit"


# ── pid handling ────────────────────────────────────────────────────────────

def test_running_pid_returns_none_without_pidfile(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(long_run, "PIDFILE", tmp_path / "nope")
    assert long_run.running_pid() is None


def test_stale_pidfile_is_cleaned(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """A pidfile left by a killed process must not read as 'running'."""
    pf = tmp_path / ".collect.pid"
    pf.write_text("999999")  # no such process
    monkeypatch.setattr(long_run, "PIDFILE", pf)
    assert long_run.running_pid() is None
    assert not pf.exists(), "stale pidfile should be removed"


def test_corrupt_pidfile_is_cleaned(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    pf = tmp_path / ".collect.pid"
    pf.write_text("not-a-pid")
    monkeypatch.setattr(long_run, "PIDFILE", pf)
    assert long_run.running_pid() is None
    assert not pf.exists()


def test_stop_is_a_noop_when_not_running(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setattr(long_run, "running_pid", lambda: None)
    assert long_run.cmd_stop() == 0
    assert "not running" in capsys.readouterr().out
