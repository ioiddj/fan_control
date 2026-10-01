"""Status must not report a file that is not in force, nor an impossible rpm.

Three defects made the control surface lie while the machine was in a known-bad
posture (project ISS-010, ISS-011, ISS-013):

1. ``ctl._desired_candidates()`` ordered the legacy home copy *before* the
   system file the enforcer actually reads, so ``fanctl status`` printed
   ``desired=~/.config/fan_control/desired.json`` — a file nothing wrote any
   more, and not the one in force. The enforcer is pinned to
   ``FAN_DESIRED_STATE=/etc/fan-control/desired.json`` by its unit. Two
   candidate lists existed in two trees; only one had the right order.

2. ``fan1_input`` reads 7100-7300 rpm against a stated ``fan1_max`` of 3900.
   That is physically impossible, and status printed it as evidence of health.
   The same is true of ``fan3`` at times. A reading above the fan's own
   reported maximum is not evidence of anything except that the register pair
   is untrustworthy.

3. Because the rpm was reported uncritically, ``fanctl triage`` -- the
   emergency-debugging entry point -- scored "spinning" from a number that
   cannot be true, so a stopped fan could read healthy.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from fan_control import ctl, hardware, intent


# ── 1. the in-force intent path ────────────────────────────────────────────

def test_intent_candidates_put_ssot_before_legacy():
    """The SSOT is the system file; the home copy is a fallback only."""
    order = [str(p) for p in intent.candidates()]
    assert str(intent.INTENT_PATH) in order
    assert str(intent.LEGACY_PATH) in order
    assert order.index(str(intent.INTENT_PATH)) < order.index(str(intent.LEGACY_PATH))


def test_ctl_candidate_order_matches_intent_ssot(monkeypatch, tmp_path):
    """ctl must not keep a second, differently-ordered copy of this list.

    Patches ``intent``'s own paths, so this exercises the live delegation
    rather than any fallback branch -- a gate that a bypassable branch can
    satisfy is not a gate.
    """
    ssot = tmp_path / "etc-desired.json"
    legacy = tmp_path / "home-desired.json"
    monkeypatch.setattr(intent, "INTENT_PATH", ssot)
    monkeypatch.setattr(intent, "LEGACY_PATH", legacy)

    paths = [str(p) for p in ctl._desired_candidates()]
    assert paths.index(str(ssot)) < paths.index(str(legacy))


def test_ctl_does_not_hardcode_a_candidate_list():
    """The order must come from intent, so ctl must not carry its own list.

    A literal second list in ctl is the exact defect ISS-013 records, and it
    can drift back in without failing anything else.
    """
    src = Path(ctl.__file__).read_text()
    assert "[USER_DESIRED_PATH, DESIRED_PATH]" not in src
    assert "[DESIRED_PATH, USER_DESIRED_PATH]" not in src


def test_enforcer_info_names_the_ssot_when_both_exist(tmp_path, monkeypatch):
    """With both copies present, the reported path must be the one in force."""
    ssot = tmp_path / "desired.json"
    legacy = tmp_path / "legacy.json"
    body = '{"version": 2, "fans": {"1": {"pwm": 128, "off": false, "auto": false}}}'
    ssot.write_text(body)
    legacy.write_text(body)
    monkeypatch.setattr(intent, "INTENT_PATH", ssot)
    monkeypatch.setattr(intent, "LEGACY_PATH", legacy)

    info = ctl._enforcer_info()
    assert info["desired_path"] == str(ssot)


# ── 2. an rpm above the fan's own max is not health ────────────────────────

def test_rpm_implausible_when_above_reported_max():
    f = hardware.FanState(index=1, rpm=7300, rpm_max=3900)
    assert f.rpm_implausible is True


def test_rpm_not_implausible_at_or_below_max():
    f = hardware.FanState(index=1, rpm=3900, rpm_max=3900)
    assert f.rpm_implausible is False


def test_rpm_not_flagged_when_max_unknown():
    """rpm_max defaults to 0 (register absent); absence is not evidence."""
    f = hardware.FanState(index=1, rpm=7300)
    assert f.rpm_max == 0
    assert f.rpm_implausible is False


def test_rpm_zero_is_never_implausible():
    """A stopped fan reads 0, which is a real reading, not an impossible one."""
    f = hardware.FanState(index=3, rpm=0, rpm_max=3500)
    assert f.rpm_implausible is False


def test_discover_reads_rpm_max(tmp_path, monkeypatch):
    """fanN_max must be read from hwmon so the flag has something to compare to."""
    hw = tmp_path / "hwmon9"
    hw.mkdir()
    (hw / "name").write_text("dell_smm\n")
    (hw / "fan1_input").write_text("7300\n")
    (hw / "fan1_max").write_text("3900\n")
    (hw / "fan1_label").write_text("Processor Fan\n")
    (hw / "pwm1").write_text("255\n")
    (hw / "pwm1_enable").write_text("1\n")
    (hw / "pwm1_max").write_text("255\n")
    (hw / "pwm1_min").write_text("0\n")

    monkeypatch.setattr(hardware, "HWMON_GLOB", str(tmp_path / "hwmon*"))
    monkeypatch.setattr(hardware, "_find_hwmon", lambda: hw)
    monkeypatch.setattr(hardware, "is_module_loaded", lambda: True)

    state = hardware.discover()
    assert len(state.fans) == 1
    assert state.fans[0].rpm_max == 3900
    assert state.fans[0].rpm_implausible is True


# ── 3. status surfaces it instead of printing it as health ────────────────

def _implausible_state() -> hardware.SystemState:
    return hardware.SystemState(
        hwmon_path="/sys/class/hwmon/hwmon3",
        fans=[
            hardware.FanState(index=1, label="Processor Fan",
                              rpm=7300, rpm_max=3900, pwm=255, pwm_enable=1),
            hardware.FanState(index=3, label="Video Fan",
                              rpm=600, rpm_max=3500, pwm=255, pwm_enable=1),
        ],
        temperatures={"coretemp/Package id 0": 81.0},
        module_loaded=True,
    )


def _enforcer_stub() -> dict:
    return {"unit": "fan-enforcer.service", "active": "active",
            "desired_path": "/etc/fan-control/desired.json",
            "desired_exists": True, "desired": None}


def test_status_json_carries_rpm_max_and_flag(capsys):
    with patch.object(hardware, "discover", return_value=_implausible_state()), \
         patch.object(hardware, "get_fan_level", return_value=2), \
         patch.object(ctl, "_enforcer_info", return_value=_enforcer_stub()):
        code = ctl.main(["status", "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    fan1 = next(f for f in data["fans"] if f["index"] == 1)
    fan3 = next(f for f in data["fans"] if f["index"] == 3)
    assert fan1["rpm_max"] == 3900
    assert fan1["rpm_implausible"] is True
    assert fan3["rpm_implausible"] is False
    assert data["rpm_unreliable"] is True


def test_status_text_warns_rather_than_asserting_health(capsys):
    with patch.object(hardware, "discover", return_value=_implausible_state()), \
         patch.object(hardware, "get_fan_level", return_value=2), \
         patch.object(ctl, "_enforcer_info", return_value=_enforcer_stub()):
        ctl.main(["status"])
    out = capsys.readouterr().out
    assert "implausible" in out.lower()
    assert "rpm_max" in out


def test_status_json_clean_when_all_rpm_plausible(capsys):
    good = hardware.SystemState(
        hwmon_path="/sys/class/hwmon/hwmon3",
        fans=[
            hardware.FanState(index=1, label="Processor Fan",
                              rpm=3000, rpm_max=3900, pwm=255, pwm_enable=1),
            hardware.FanState(index=3, label="Video Fan",
                              rpm=2500, rpm_max=3500, pwm=255, pwm_enable=1),
        ],
        temperatures={"coretemp/Package id 0": 81.0},
        module_loaded=True,
    )
    with patch.object(hardware, "discover", return_value=good), \
         patch.object(hardware, "get_fan_level", return_value=2), \
         patch.object(ctl, "_enforcer_info", return_value=_enforcer_stub()):
        code = ctl.main(["status", "--json"])
    assert code == ctl.EX_OK
    data = json.loads(capsys.readouterr().out)
    assert data["rpm_unreliable"] is False
    assert all(f["rpm_implausible"] is False for f in data["fans"])


# ── the panel display had a third copy of the same list ─────────────────────

def test_panel_reads_the_intent_file_in_force(tmp_path, monkeypatch):
    """panel_state used to hardcode the legacy home file for display.

    The panel therefore showed intent the enforcer was not holding, which is
    part of why the control surface "did not work" while looking configured.
    """
    from fan_control import panel_state as ps

    ssot = tmp_path / "etc-desired.json"
    legacy = tmp_path / "home-desired.json"
    ssot.write_text('{"fans": {}}')
    legacy.write_text('{"fans": {}}')
    monkeypatch.setattr(ps.intent, "INTENT_PATH", ssot)
    monkeypatch.setattr(ps.intent, "LEGACY_PATH", legacy)

    assert ps.desired_path() == ssot


def test_panel_falls_back_to_ssot_when_neither_exists(tmp_path, monkeypatch):
    """No candidate exists: name the SSOT rather than a path that may not."""
    from fan_control import panel_state as ps

    ssot = tmp_path / "etc-desired.json"
    monkeypatch.setattr(ps.intent, "INTENT_PATH", ssot)
    monkeypatch.setattr(ps.intent, "LEGACY_PATH", tmp_path / "gone.json")
    assert ps.desired_path() == ssot


def test_panel_state_consults_the_in_force_file(tmp_path, monkeypatch):
    """Assert *which path* is read, not a value derived from it.

    Two earlier drafts of this check were unfalsifiable in practice: one
    asserted `desired_path()` in isolation (a mutation pointing
    `collect_panel_state` straight back at the legacy file stayed green), and
    one asserted a derived value, which a mutation stayed green on because it
    read the *real* ~/.config file, whose contents happened to agree with the
    fixture. Spying on the read makes it hermetic: any other path fails.
    """
    from fan_control import panel_state as ps

    ssot = tmp_path / "etc-desired.json"
    legacy = tmp_path / "home-desired.json"
    ssot.write_text('{"fans": {}}')
    legacy.write_text('{"fans": {}}')
    monkeypatch.setattr(ps, "THERMAL_STATE_PATH", tmp_path / "none.json")
    monkeypatch.setattr(ps.intent, "INTENT_PATH", ssot)
    monkeypatch.setattr(ps.intent, "LEGACY_PATH", legacy)

    asked: list[Path] = []
    real_read_json = ps._read_json

    def spy(path):
        asked.append(Path(path))
        return real_read_json(path)

    monkeypatch.setattr(ps, "_read_json", spy)
    ps.collect_panel_state(history_path=tmp_path / "h.json")

    assert ssot in asked, f"panel did not read the in-force file; asked={asked}"
    assert legacy not in asked, (
        f"panel read the legacy home file, which the enforcer does not: {asked}"
    )
