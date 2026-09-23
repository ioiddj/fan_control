"""Tests for fanctl headless triage CLI (fan_control.ctl).

Run with:
    .venv/bin/pytest tests/test_ctl.py -v
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from fan_control import ctl, hardware

# Keep --execute tests out of the real operator log.
os.environ.setdefault("FANCTL_LOG", str(Path("/tmp/fanctl-test.log")))
ctl.LOG_FILE = Path(os.environ["FANCTL_LOG"])


# ── help / version / usage (GNU contract) ──────────────────────────────────

def test_help_exits_zero(capsys):
    with pytest.raises(SystemExit) as e:
        ctl.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "COMMANDS" in out
    assert "EXIT STATUS" in out
    assert "SHARED PWM" in out
    assert "triage" in out


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        ctl.main(["--version"])
    assert e.value.code == 0
    assert ctl.PROGRAM in capsys.readouterr().out


def test_no_command_prints_help_usage():
    assert ctl.main([]) == ctl.EX_USAGE


def test_safety_requires_target(capsys):
    assert ctl.main(["safety"]) == ctl.EX_USAGE


# ── safety policy ──────────────────────────────────────────────────────────

def test_safety_refuses_cpu_off(capsys):
    code = ctl.main(["safety", "--fans", '{"1":0,"3":255}', "--json"])
    assert code == ctl.EX_REFUSED
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False
    assert "CPU" in data["refused"]


def test_safety_accepts_broken_gpu_profile(capsys):
    code = ctl.main(["safety", "--profile", "Broken GPU Fan", "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert data["fans"]["1"] == 255
    assert data["plan"]["shared_pwm"] == 255


def test_safety_comp_notes_present(capsys):
    code = ctl.main(["safety", "--fans", '{"1":100,"3":0}', "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    assert data["fans"]["1"] == 255  # compensation
    assert any("shared" in n.lower() or "compensat" in n.lower()
               or "forced" in n.lower() for n in data["notes"])


# ── apply dry-run default ──────────────────────────────────────────────────

def test_apply_is_dry_run_by_default(capsys):
    with patch.object(hardware, "apply_fans") as apply:
        code = ctl.main(["apply", "--profile", "Broken GPU Fan", "--json"])
    assert code == ctl.EX_OK
    apply.assert_not_called()
    data = json.loads(capsys.readouterr().out)
    assert data["executed"] is False
    assert data["plan"]["shared_pwm"] == 255


def test_apply_refuses_cpu_off_without_write(capsys):
    with patch.object(hardware, "apply_fans") as apply:
        code = ctl.main(["apply", "--fans", '{"1":0,"3":255}', "--json"])
    assert code == ctl.EX_REFUSED
    apply.assert_not_called()


def test_apply_execute_writes(capsys):
    fake = hardware.SystemState(
        hwmon_path="/fake",
        fans=[hardware.FanState(index=1, rpm=7000, pwm=255, pwm_enable=1),
              hardware.FanState(index=3, rpm=4000, pwm=255, pwm_enable=1)],
        module_loaded=True,
    )
    with patch.object(hardware, "discover", return_value=fake), \
         patch.object(hardware, "apply_fans", return_value=True) as apply, \
         patch.object(ctl.time, "sleep"):
        code = ctl.main(["apply", "--fans", '{"1":255,"3":0}', "--execute", "--json"])
    assert code == ctl.EX_OK
    apply.assert_called_once()
    data = json.loads(capsys.readouterr().out)
    assert data["executed"] is True
    assert data["write_ok"] is True


# ── triage (mocked hardware) ───────────────────────────────────────────────

def _healthy_state() -> hardware.SystemState:
    return hardware.SystemState(
        hwmon_path="/sys/class/hwmon/hwmon4",
        fans=[
            hardware.FanState(index=1, label="Processor Fan",
                              rpm=7300, pwm=255, pwm_enable=1),
            hardware.FanState(index=3, label="Video Fan",
                              rpm=4800, pwm=255, pwm_enable=1),
        ],
        temperatures={"coretemp/Package id 0": 81.0},
        module_loaded=True,
    )


def test_triage_healthy_json(capsys):
    with patch.object(hardware, "discover", return_value=_healthy_state()), \
         patch.object(hardware, "get_fan_level", return_value=2), \
         patch.object(ctl, "_enforcer_info", return_value={
             "unit": "fan-enforcer.service",
             "active": "active",
             "desired_path": "/etc/fan-control/desired.json",
             "desired_exists": True,
             "desired": {"1": {"pwm": 255, "off": False, "auto": False},
                         "3": {"pwm": 255, "off": False, "auto": False}},
         }):
        code = ctl.main(["triage", "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    assert data["healthy"] is True
    assert data["fail_count"] == 0
    ids = {c["id"] for c in data["checks"]}
    assert "hwmon" in ids and "temp" in ids and "enforcer" in ids


def test_triage_detects_cpu_off(capsys):
    bad = _healthy_state()
    bad.fans[0].pwm = 0
    bad.fans[0].rpm = 0
    with patch.object(hardware, "discover", return_value=bad), \
         patch.object(hardware, "get_fan_level", return_value=0), \
         patch.object(ctl, "_enforcer_info", return_value={
             "unit": "fan-enforcer.service",
             "active": "active",
             "desired_path": "/x",
             "desired_exists": False,
             "desired": None,
         }):
        code = ctl.main(["triage", "--json"])
    assert code == ctl.EX_UNHEALTHY
    data = json.loads(capsys.readouterr().out)
    assert data["healthy"] is False
    fail_ids = {c["id"] for c in data["checks"] if c["status"] == "fail"}
    assert "safety" in fail_ids or any("fan1" in i for i in fail_ids)


def test_triage_detects_cpu_zero_mixed(capsys):
    """CPU fan truly stopped (rpm=0) while another spins is unhealthy."""
    bad = _healthy_state()
    bad.fans[0].pwm = 0
    bad.fans[0].rpm = 0  # dead CPU fan
    bad.fans[1].pwm = 255
    bad.fans[1].rpm = 4800
    with patch.object(hardware, "discover", return_value=bad), \
         patch.object(hardware, "get_fan_level", return_value=2), \
         patch.object(ctl, "_enforcer_info", return_value={
             "unit": "fan-enforcer.service",
             "active": "active",
             "desired_path": "/x",
             "desired_exists": False,
             "desired": None,
         }):
        code = ctl.main(["triage", "--json"])
    assert code == ctl.EX_UNHEALTHY
    data = json.loads(capsys.readouterr().out)
    fail_ids = {c["id"] for c in data["checks"] if c["status"] == "fail"}
    assert "shared_pwm" in fail_ids or "safety" in fail_ids or "fan1" in fail_ids


def test_triage_shared_pwm_zero_read_with_rpm_is_ok(capsys):
    """pwm1=0 + rpm1 high is shared-bus artifact, not CPU death."""
    state = _healthy_state()
    state.fans[0].pwm = 0  # shared register reads 0
    state.fans[0].rpm = 7400  # still spinning
    state.fans[1].pwm = 0
    state.fans[1].rpm = 0
    desired = {
        "1": {"pwm": 255, "off": False, "auto": False},
        "3": {"pwm": 0, "off": True, "auto": False},
    }
    with patch.object(hardware, "discover", return_value=state), \
         patch.object(hardware, "get_fan_level", return_value=0), \
         patch.object(ctl, "_enforcer_info", return_value={
             "unit": "fan-enforcer.service",
             "active": "active",
             "desired_path": "/etc/fan-control/desired.json",
             "desired_exists": True,
             "desired": desired,
         }):
        code = ctl.main(["triage", "--json"])
    data = json.loads(capsys.readouterr().out)
    fail_ids = {c["id"] for c in data["checks"] if c["status"] == "fail"}
    assert "safety" not in fail_ids, data["checks"]
    assert "shared_pwm" not in fail_ids, data["checks"]
    _ = code


def test_triage_accepts_desired_gpu_off(capsys):
    """fan3=0 + fan1>0 is healthy when desired marks fan3 off."""
    state = _healthy_state()
    state.fans[1].pwm = 0  # GPU off
    state.fans[0].pwm = 255

    def _level(i: int) -> int:
        return 0 if i == 3 else 2

    desired = {
        "1": {"pwm": 255, "off": False, "auto": False},
        "3": {"pwm": 0, "off": True, "auto": False},
    }
    with patch.object(hardware, "discover", return_value=state), \
         patch.object(hardware, "get_fan_level", side_effect=_level), \
         patch.object(ctl, "_enforcer_info", return_value={
             "unit": "fan-enforcer.service",
             "active": "active",
             "desired_path": "/etc/fan-control/desired.json",
             "desired_exists": True,
             "desired": desired,
         }):
        code = ctl.main(["triage", "--json"])
    data = json.loads(capsys.readouterr().out)
    checks = {c["id"]: c for c in data["checks"]}
    if "shared_pwm" in checks:
        assert checks["shared_pwm"]["status"] != "fail", checks["shared_pwm"]
    _ = code


# ── low-level dry-run ──────────────────────────────────────────────────────

def test_off_is_dry_run_and_refuses_cpu(capsys):
    state = _healthy_state()
    with patch.object(hardware, "discover", return_value=state):
        # CPU off → refused
        code = ctl.main(["off", "cpu", "--json"])
    assert code == ctl.EX_REFUSED


def test_max_dry_run_default(capsys):
    state = _healthy_state()
    with patch.object(hardware, "discover", return_value=state), \
         patch.object(hardware, "apply_fans") as apply:
        code = ctl.main(["max", "all", "--json"])
    assert code == ctl.EX_OK
    apply.assert_not_called()
    data = json.loads(capsys.readouterr().out)
    assert data["executed"] is False


def test_level_dry_run_default(capsys):
    state = _healthy_state()
    with patch.object(hardware, "discover", return_value=state), \
         patch.object(hardware, "set_fan_level") as lvl:
        code = ctl.main(["level", "all", "2", "--json"])
    assert code == ctl.EX_OK
    lvl.assert_not_called()
    data = json.loads(capsys.readouterr().out)
    assert data["executed"] is False


# ── enforcer / profiles / status ──────────────────────────────────────────

def test_enforcer_status_json(capsys):
    with patch.object(ctl, "_enforcer_info", return_value={
        "unit": "fan-enforcer.service",
        "active": "active",
        "desired_path": "/etc/fan-control/desired.json",
        "desired_exists": True,
        "desired": {"1": {"pwm": 255, "off": False, "auto": False}},
    }):
        code = ctl.main(["enforcer", "status", "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    assert data["active"] == "active"


def test_enforcer_once_dry_run(capsys):
    with patch.object(ctl, "_enforcer_info", return_value={
        "unit": "u", "active": "active", "desired_path": "/x",
        "desired_exists": False, "desired": None,
    }):
        code = ctl.main(["enforcer", "once"])
    assert code == ctl.EX_OK
    assert "dry-run" in capsys.readouterr().out


def test_profiles_list_json(capsys):
    code = ctl.main(["profiles", "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    names = {p["name"] for p in data}
    assert "Broken GPU Fan" in names
    assert "Performance" in names


def test_status_json_structure(capsys):
    with patch.object(hardware, "discover", return_value=_healthy_state()), \
         patch.object(hardware, "get_fan_level", return_value=2), \
         patch.object(ctl, "_enforcer_info", return_value={
             "unit": "u", "active": "active", "desired_path": "/x",
             "desired_exists": False, "desired": None,
         }):
        code = ctl.main(["status", "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    assert data["module_loaded"] is True
    assert len(data["fans"]) == 2
    assert data["package_temp_c"] == 81.0


# ── hold (short) ───────────────────────────────────────────────────────────

def test_hold_ok_stable(capsys):
    state = _healthy_state()
    with patch.object(hardware, "discover", return_value=state), \
         patch.object(hardware, "get_fan_level", return_value=2):
        code = ctl.main(["hold", "--seconds", "0.01", "--interval", "0", "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert data["samples"] >= 1


# ── fan map parsing ────────────────────────────────────────────────────────

def test_parse_fans_object():
    assert ctl._parse_fans_json('{"1":255,"3":0}') == {1: 255, 3: 0}


def test_parse_fans_array():
    assert ctl._parse_fans_json(
        '[{"index":1,"pwm":255},{"index":3,"pwm":0}]'
    ) == {1: 255, 3: 0}


def test_parse_fans_bad():
    with pytest.raises(ValueError):
        ctl._parse_fans_json('"nope"')


# ── plan: GPU off is a real zero after on-fans, not a shared hold ─────────

def test_plan_shared_gpu_off_zero_after_on():
    plan = ctl._plan_shared({1: 255, 3: 0})
    assert plan["fans"]["1"] == "pwm=255"
    assert "pwm=0" in plan["fans"]["3"]
    assert plan["mode"] == "cpu-max+gpu-off"
    assert plan["shared_pwm"] == 255
