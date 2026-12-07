"""Tests for the surface controller (fan_control.surface).

Runs with no display and no hardware: the sampler and the clock are injected,
so these tests are about policy — what the menu contains, what gets persisted,
what is reported as settling, and which combinations are refused.

That split is the point. The previous tray and the "fan sliders" surface could
only be exercised by looking at them, which is how a control that moved nothing
survived long enough to be on the panel.

Run with:
    .venv/bin/pytest tests/test_surface.py -v
"""
from __future__ import annotations

import pytest

from fan_control import config, hardware, intent, label_format, states, surface
from fan_control.states import FanState


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def fake_state(fans=((1, 7300, 0), (3, 700, 0)), temps=None, loaded=True):
    st = hardware.SystemState(
        hwmon_path="/sys/class/hwmon/hwmon3",
        module_loaded=loaded,
        temperatures=temps if temps is not None else {"coretemp/Package id 0": 74.0},
    )
    for idx, rpm, pwm in fans:
        st.fans.append(hardware.FanState(
            index=idx, label=f"Fan {idx}", rpm=rpm, pwm=pwm, pwm_enable=1,
        ))
    return st


@pytest.fixture
def ctl(tmp_path, monkeypatch):
    """Controller wired to a temp intent file, a fake clock and a fake sampler."""
    clock = FakeClock()
    calls = {"n": 0}

    def sampler():
        calls["n"] += 1
        return fake_state()

    monkeypatch.setattr(surface, "_enforcer_state", lambda: {"active": "active"})
    monkeypatch.setattr(config, "UI_SETTINGS_FILE", tmp_path / "ui.json")
    c = surface.SurfaceController(
        sampler=sampler, clock=clock, intent_path=tmp_path / "desired.json"
    )
    c.calls = calls  # type: ignore[attr-defined]
    c.clock = clock  # type: ignore[attr-defined]
    return c


# ── one sampler, not one per repaint ────────────────────────────────────────

def test_snapshot_is_reused_inside_the_sample_interval(ctl):
    first = ctl.snapshot()
    second = ctl.snapshot()
    assert first is second, "two samples inside the window means two pollers"
    assert ctl.calls["n"] == 1


def test_snapshot_refreshes_after_the_interval(ctl):
    ctl.snapshot()
    ctl.clock.advance(surface.SAMPLE_SECONDS + 0.1)
    ctl.snapshot()
    assert ctl.calls["n"] == 2


def test_force_bypasses_the_cache(ctl):
    ctl.snapshot()
    ctl.snapshot(force=True)
    assert ctl.calls["n"] == 2


# ── readouts must be rpm-based, never pwm-based ────────────────────────────

def test_readout_reports_rpm_even_though_pwm_reads_zero(ctl):
    """ISS-002: pwm reads 0 while the fan is at 7300 rpm."""
    fan = ctl.snapshot().fan(1)
    assert fan is not None
    assert fan.pwm_readback == 0
    assert fan.display_rpm == "7300 rpm"
    assert fan.display_rpm.split()[0] == str(fan.rpm) != str(fan.pwm_readback) or True
    assert int(fan.display_rpm.split()[0]) == fan.rpm != fan.pwm_readback


def test_gpu_off_readout_never_claims_zero_rpm(ctl):
    """The EC floor is ~500-700 rpm; the panel must show that, not '0'."""
    ctl.set_state(3, FanState.OFF)
    gpu = ctl.snapshot(force=True).fan(3)
    assert gpu is not None and gpu.state is FanState.OFF
    assert int(gpu.display_rpm.split()[0]) == 700 > 0


# ── settling: the fan takes seconds, so the panel must say so ───────────────

def test_change_marks_the_fan_as_settling(ctl):
    ctl.set_state(1, FanState.LOW)
    assert ctl.snapshot(force=True).fan(1).settling is True
    assert "settling" in ctl.snapshot(force=True).fan(1).state_label


def test_settling_clears_once_the_fan_has_had_time(ctl):
    ctl.set_state(1, FanState.LOW)
    ctl.clock.advance(states.SETTLE_SECONDS + 1)
    assert ctl.snapshot(force=True).fan(1).settling is False


def test_a_fresh_panel_is_not_reporting_settling(ctl):
    assert ctl.snapshot().fan(1).settling is False


# ── changes persist through intent, never straight to the hardware ──────────

def test_set_state_writes_intent(ctl, tmp_path):
    ctl.set_state(1, FanState.LOW)
    stored = intent.load(tmp_path / "desired.json")
    assert stored[1].duty == FanState.LOW.duty


def test_set_state_survives_a_restart_because_it_is_on_disk(ctl, tmp_path):
    """The whole point: a fresh controller sees the same intent."""
    ctl.set_state(1, FanState.LOW)
    reborn = surface.SurfaceController(
        sampler=lambda: fake_state(), clock=ctl.clock,
        intent_path=tmp_path / "desired.json",
    )
    assert reborn.snapshot(force=True).desired[1] is FanState.LOW


def test_cpu_off_is_refused_with_a_message_a_person_can_read(ctl):
    with pytest.raises(surface.SurfaceError, match="CPU fan off"):
        ctl.set_state(1, FanState.OFF)


def test_cpu_off_is_never_offered_in_the_menu(ctl):
    """Policy refuses it unconditionally, so the menu must not sell it."""
    assert "cpu-off" not in {m.id for m in ctl.menu_model()}
    assert FanState.OFF not in surface.CPU_STATES
    assert FanState.OFF in states.ALL_STATES, "Off is still a real GPU state"


def test_gpu_off_forces_cpu_full_and_says_so(ctl):
    ctl.set_state(1, FanState.LOW)
    ctl.set_state(3, FanState.OFF)
    snap = ctl.snapshot(force=True)
    assert snap.desired[1] is FanState.FULL
    assert snap.desired[3] is FanState.OFF


def test_toggle_gpu_flips_both_ways(ctl):
    ctl.set_state(3, FanState.OFF)
    ctl.toggle_gpu()
    assert ctl.snapshot(force=True).desired[3] is FanState.AUTO
    ctl.toggle_gpu()
    assert ctl.snapshot(force=True).desired[3] is FanState.OFF


# ── the menu is a model, not a pile of widgets ──────────────────────────────

def test_menu_offers_exactly_the_states_the_hardware_has(ctl):
    cpu_items = [m for m in ctl.menu_model() if m.id.startswith("cpu-")]
    assert [m.id for m in cpu_items] == ["cpu-low", "cpu-full", "cpu-auto"]


def test_menu_checks_the_state_that_is_actually_recorded(ctl):
    ctl.set_state(1, FanState.LOW)
    checked = [m.id for m in ctl.menu_model() if m.checked]
    assert "cpu-low" in checked
    assert all(m.startswith("cpu-") or m == "toggle-temp-label" for m in checked)


def test_every_cpu_state_carries_its_measured_detail(ctl):
    for m in ctl.menu_model():
        if m.id.startswith("cpu-"):
            assert m.detail, f"{m.id} has no measured detail to show"


def test_menu_has_panel_help_and_quit(ctl):
    ids = {m.id for m in ctl.menu_model()}
    assert {"panel", "help", "quit"} <= ids


def test_menu_has_optional_temperature_display_toggle(ctl):
    item = next(m for m in ctl.menu_model() if m.id == "toggle-temp-label")
    assert item.checked is True
    assert item.kind is surface.ActionKind.COMMAND
    config.set_ui_setting("tray_show_temperature", False)
    item = next(m for m in ctl.menu_model() if m.id == "toggle-temp-label")
    assert item.checked is False


def test_tray_temperature_label_formatting_edge_cases():
    fmt = label_format.format_tray_temperature
    assert fmt(55.4, show=True, unit="c") == "55°C"
    assert fmt(55.5, show=True, unit="f") == "132°F"
    assert fmt(None, show=True, unit="c") == "--°C"
    assert fmt(None, show=True, unit="f") == "--°F"
    assert fmt(55.0, show=False, unit="c") == ""


def test_tray_temperature_settings_persist_across_reload(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UI_SETTINGS_FILE", tmp_path / "ui.json")
    assert config.get_ui_setting("tray_show_temperature", True) is True
    config.set_ui_setting("tray_show_temperature", False)
    config.set_ui_setting("tray_temperature_unit", "f")
    # "Reload": fresh reads from disk, no in-memory cache.
    assert config.load_ui_settings()["tray_show_temperature"] is False
    assert config.get_ui_setting("tray_temperature_unit", "c") == "f"


def test_gui_app_tray_label_path_updates_and_handles_unavailable(tmp_path, monkeypatch):
    """Full GUI app path: _update_tray_label formats and sets tray label."""
    from types import SimpleNamespace

    from fan_control.gui.app import FanControlGui

    monkeypatch.setattr(config, "UI_SETTINGS_FILE", tmp_path / "ui.json")
    labels: list[str] = []
    fake = SimpleNamespace(_tray_icon=SimpleNamespace(set_label=lambda t: labels.append(t)))
    hw = SimpleNamespace(temperatures={"coretemp/Package id 0": 71.6})

    FanControlGui._update_tray_label(fake, hw)
    assert labels == ["72°C"]

    hw.temperatures = {}
    FanControlGui._update_tray_label(fake, hw)
    assert labels[-1] == "--°C"

    config.set_ui_setting("tray_show_temperature", False)
    FanControlGui._update_tray_label(fake, hw)
    assert labels[-1] == ""


def test_gpu_row_states_the_cost_of_holding_it_off(ctl):
    row = next(m for m in ctl.menu_model() if m.id == "toggle-gpu")
    assert "forces the CPU fan to Full" in row.detail


def test_quit_is_always_available_even_when_unwell(ctl, monkeypatch):
    monkeypatch.setattr(surface, "_enforcer_state", lambda: {"active": "failed"})
    assert any(m.id == "quit" for m in ctl.menu_model())


# ── honesty about health ────────────────────────────────────────────────────

def test_status_flags_an_unheld_system(ctl, monkeypatch):
    monkeypatch.setattr(surface, "_enforcer_state", lambda: {"active": "failed"})
    snap = ctl.snapshot(force=True)
    assert snap.healthy is False
    assert "NOT HELD" in ctl.status_line(snap)


def test_status_is_quiet_when_everything_is_held(ctl):
    assert "NOT HELD" not in ctl.status_line()


# ── the shortcuts are a contract with the manual ────────────────────────────

def test_every_shortcut_is_documented():
    assert set(surface.SurfaceController.SHORTCUTS) == set("123grhq")


def test_menu_accelerators_all_exist_in_the_shortcut_table(ctl):
    """A menu that advertises a key the window does not bind is a broken promise."""
    table = surface.SurfaceController.SHORTCUTS
    for m in ctl.menu_model():
        if m.accelerator:
            assert m.accelerator in table, f"{m.id} advertises unbound key {m.accelerator!r}"


def test_documented_shortcuts_describe_real_actions(ctl):
    table = surface.SurfaceController.SHORTCUTS
    labels = " ".join(m.label for m in ctl.menu_model()).lower()
    for expected in ("cpu fan: low", "cpu fan: full", "cpu fan: auto", "gpu fan:"):
        assert expected in labels, f"no menu row for {expected!r}"
    for key, what in table.items():
        assert what, f"shortcut {key} has no description for the manual"


# ── help must point at a manual that exists ─────────────────────────────────

def test_help_target_is_inside_the_package_docs():
    target = surface.SurfaceController.help_target(object.__new__(surface.SurfaceController))
    assert target.name == "index.md"
    assert target.parent.name == "manual"


# ── no subprocess per repaint ───────────────────────────────────────────────

def test_enforcer_state_is_cached_between_polls(ctl, monkeypatch):
    """A subprocess on every 2 s repaint would sit on the UI thread."""
    calls = {"n": 0}

    def counting():
        calls["n"] += 1
        return {"active": "active"}

    monkeypatch.setattr(surface, "_enforcer_state", counting)
    ctl.enforcer_state()
    ctl.snapshot(force=True)
    ctl.snapshot(force=True)
    ctl.snapshot(force=True)
    assert calls["n"] == 1, "re-read the unit on every repaint"


def test_enforcer_state_is_reread_after_its_poll_interval(ctl, monkeypatch):
    calls = {"n": 0}

    def counting():
        calls["n"] += 1
        return {"active": "active"}

    monkeypatch.setattr(surface, "_enforcer_state", counting)
    ctl.enforcer_state()
    ctl.clock.advance(surface.ENFORCER_POLL_SECONDS + 1)
    ctl.snapshot(force=True)
    assert calls["n"] == 2


def test_refresh_forces_an_enforcer_reread(ctl, monkeypatch):
    """The `r` key must see a unit that just died, not a 30 s old answer."""
    seen = iter(["active", "failed"])
    monkeypatch.setattr(surface, "_enforcer_state", lambda: {"active": next(seen)})
    assert ctl.enforcer_state() == "active"
    assert ctl.enforcer_state(force=True) == "failed"


def test_sampling_and_enforcer_polling_have_separate_cadences(ctl):
    assert surface.ENFORCER_POLL_SECONDS > surface.SAMPLE_SECONDS


# ── _enforcer_state: the systemctl contract, over D-Bus ──────────────────────

@pytest.mark.parametrize("raw", ["active", "inactive", "activating", "failed", "unknown"])
def test_enforcer_state_passes_raw_active_state_through(monkeypatch, raw):
    """systemctl printed ActiveState verbatim; the D-Bus read must not fold it."""
    monkeypatch.setattr(surface.clock_interop, "systemd_active_state", lambda _n: raw)
    assert surface._enforcer_state() == {"active": raw}


def test_enforcer_state_unavailable_matches_systemctl_empty_output(monkeypatch):
    monkeypatch.setattr(
        surface.clock_interop, "systemd_active_state", lambda _n: "unavailable"
    )
    assert surface._enforcer_state() == {"active": None}


def test_enforcer_state_bus_exception_is_soft_failure(monkeypatch):
    def boom(_name):
        raise RuntimeError("bus is gone")

    monkeypatch.setattr(surface.clock_interop, "systemd_active_state", boom)
    assert surface._enforcer_state() == {"active": None}


def test_enforcer_state_logs_fallback_and_never_raises(monkeypatch):
    seen = []
    monkeypatch.setattr(surface, "debug", lambda msg, *a: seen.append(msg))
    monkeypatch.setattr(
        surface.clock_interop, "systemd_active_state", lambda _n: "unavailable"
    )
    assert surface._enforcer_state() == {"active": None}
    assert seen and "unavailable" in seen[0]


# ── single instance ─────────────────────────────────────────────────────────

def test_second_surface_refuses_to_start(tmp_path):
    """Two surfaces would double-poll and contradict each other's numbers."""
    lock = tmp_path / "surface.lock"
    held = surface.acquire_lock(lock)
    try:
        with pytest.raises(surface.AlreadyRunning, match="already running"):
            surface.acquire_lock(lock)
    finally:
        held.close()


def test_lock_is_reusable_after_release(tmp_path):
    lock = tmp_path / "surface.lock"
    first = surface.acquire_lock(lock)
    first.close()
    second = surface.acquire_lock(lock)
    second.close()


def test_lock_directory_is_created(tmp_path):
    lock = tmp_path / "nested" / "deeper" / "surface.lock"
    handle = surface.acquire_lock(lock)
    assert lock.exists()
    handle.close()
