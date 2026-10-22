"""G4 integration tests for panel label formatting and panel_state CLI.

Red until label_format / panel_state are implemented (stubs raise).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fan_control import label_format as lf
from fan_control import panel_state as ps


def test_unit_label_c_f_and_rejects():
    assert lf.unit_label("c") == "C"
    assert lf.unit_label("F") == "F"
    with pytest.raises(ValueError):
        lf.unit_label("k")


def test_c_to_display_round_and_none():
    assert lf.c_to_display(88.4, "c") == 88
    # 88.4 C → 191 F
    assert lf.c_to_display(88.4, "f") == 191
    assert lf.c_to_display(None, "c") is None
    with pytest.raises(ValueError):
        lf.c_to_display(80.0, "k")


def test_render_label_tokens_and_unknown():
    out = lf.render_label(
        "{cpu}°{unit} · CPU {rpm1} · {health}",
        {"cpu": 88.4, "rpm1": 7400, "health": "green"},
        unit="c",
    )
    assert out == "88°C · CPU 7400 · green"
    unknown = lf.render_label("{foo}{cpu}", {"cpu": 1}, unit="c")
    assert "foo" not in unknown
    assert "1" in unknown
    long = lf.render_label("x" * 60, {}, unit="c")
    assert len(long) <= 48


def test_render_label_rejects_format_spec():
    # No crash; format specs are not honored as arbitrary conversions
    out = lf.render_label("{cpu:.2f}", {"cpu": 88.4}, unit="c")
    assert isinstance(out, str)
    assert "88.40" not in out  # format spec ignored or token stripped


def test_trend_rising_falling_stable_unknown():
    assert lf.trend_of([80.0, 81.5]) == "rising"
    assert lf.trend_of([81.5, 80.0]) == "falling"
    assert lf.trend_of([80.0, 80.2]) == "stable"
    assert lf.trend_of([80.0]) == "unknown"
    assert lf.trend_of([]) == "unknown"


def test_health_light_thresholds():
    assert lf.health_light(None, level=0, apply_ok=True) == "gray"
    assert lf.health_light(88.0, level=0, apply_ok=True) == "green"
    assert lf.health_light(91.0, level=0, apply_ok=True) == "yellow"
    assert lf.health_light(97.0, level=0, apply_ok=True) == "red"
    assert lf.health_light(88.0, level=4, apply_ok=True) == "red"
    assert lf.health_light(88.0, level=0, apply_ok=False) == "red"


def test_meter_fill_bounds():
    assert lf.meter_fill(None) == 0
    assert lf.meter_fill(600) >= 1
    assert lf.meter_fill(8000) == 5
    assert lf.meter_fill(8000, segments=8) == 8
    assert lf.meter_fill(0, max_rpm=0) == 0
    with pytest.raises(ValueError):
        lf.meter_fill(1000, segments=0)


def _write_thermal(path: Path, **over) -> None:
    data = {
        "ts": 1.0,
        "level": 2,
        "pkg_c": 91.0,
        "gpu_c": 80.0,
        "actions": {"max_perf": 60, "no_turbo": 1},
        "cool_since": 0.0,
        "apply_ok": True,
    }
    data.update(over)
    path.write_text(json.dumps(data))


def _write_desired(path: Path, gpu_off: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "fans": {
                    "1": {"pwm": 255, "off": False, "auto": False},
                    "3": {"pwm": 0, "off": gpu_off, "auto": False},
                }
            }
        )
    )


def test_collect_panel_state_from_fixtures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    thermal = tmp_path / "thermal.json"
    desired = tmp_path / "desired.json"
    hist = tmp_path / "hist.json"
    _write_thermal(thermal)
    _write_desired(desired, gpu_off=True)
    monkeypatch.setattr(ps, "THERMAL_STATE_PATH", thermal)
    monkeypatch.setattr(ps.intent, "INTENT_PATH", desired)
    monkeypatch.setattr(ps.intent, "LEGACY_PATH", tmp_path / "no_legacy.json")

    state = ps.collect_panel_state(template="{cpu}°{unit} {level}", unit="c", history_path=hist)
    assert state.level == 2
    assert state.gpu_fan_on is False
    assert state.health == "yellow"
    assert state.label.startswith("91°C")
    assert len(state.fans) >= 2
    assert hist.exists()


def test_collect_panel_state_degraded_missing_thermal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(ps, "THERMAL_STATE_PATH", tmp_path / "nope.json")
    monkeypatch.setattr(ps.intent, "INTENT_PATH", tmp_path / "no_desired.json")
    monkeypatch.setattr(ps.intent, "LEGACY_PATH", tmp_path / "no_legacy.json")
    state = ps.collect_panel_state(history_path=tmp_path / "h.json")
    assert state.level == 0
    assert state.health == "gray"
    assert state.pkg_c is None


def test_panel_state_cli_json(capsys: pytest.CaptureFixture[str]):
    rc = ps.main(["--unit", "c", "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    for key in ("label", "trend", "health", "fans", "level", "unit"):
        assert key in data


def test_settings_schema_valid():
    schema_path = (
        Path(__file__).resolve().parents[1]
        / "assets"
        / "cinnamon"
        / "fan-control@local"
        / "settings-schema.json"
    )
    schema = json.loads(schema_path.read_text())
    assert schema["unit"]["type"] == "radiogroup"
    assert schema["unit"]["options"] == {"Celsius": "c", "Fahrenheit": "f"}
    assert schema["label_template"]["default"] == lf.DEFAULT_LABEL_TEMPLATE
    assert "panel_icon" in schema
    assert schema["launch_cli"]["default"] is True


def test_thermal_guard_once_script_fixed_argv():
    script = (
        Path(__file__).resolve().parents[3] / "scripts" / "thermal-guard-once"
    )
    text = script.read_text()
    assert "sudo -n" in text
    assert "--once" in text
    assert "pkexec" not in text
    assert "bash -c" not in text
