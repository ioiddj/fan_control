"""Integration tests for the GTK layer (fan_control.gui.surface).

These build the real widget tree and drive the real signal handlers, on a
private Xvfb display supplied by `conftest.gui`. They never touch the real
session's display, the real EC, or the real fan intent.

What is deliberately *not* tested here: pixel appearance and layout. Asserting
on colours or geometry produces failures that say "the theme changed" rather
than "the control is wired to the wrong thing", and it cannot catch the class
of bug that actually bit this project - a control present, enabled, and
correctly rendered that does nothing when clicked. So these tests assert
wiring and effect, and a human looks at the pixels.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from fan_control import hardware, surface as core
from fan_control.states import FanState

pytestmark = pytest.mark.gui


def xvfb_display_of(gui) -> str:
    """The display this app was actually built on."""
    import os
    return os.environ["DISPLAY"]


def wait_for(predicate, timeout: float = 5.0, what: str = "condition") -> None:
    """Poll until predicate() is true.

    Button handlers hand work to a worker thread, so a test that clicks and
    immediately asserts is racing the very thing it is testing. Polling the
    observable result is the honest way to wait.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def stored_duty(tmp_path: Path, index: int) -> int:
    return core.intent.load(tmp_path / "desired.json")[index].duty


def window_notebook(gui):
    """The control window is a Box of notebook + footer; return the notebook."""
    return gui._window.get_child().get_children()[0]


# ── construction ────────────────────────────────────────────────────────────

def test_app_builds_under_a_private_display(gui):
    assert gui._tray is not None
    assert gui._tray.backend in ("xapp", "ayatana")


def test_menu_is_built_from_the_controller(gui):
    model = core.SurfaceController.menu_model
    assert model is not None
    menu = gui._build_menu()
    labels = []
    for row in menu.get_children():
        child = row.get_child()
        labels.append(child.get_label() if child else "")
    assert any("Control Panel" in lab for lab in labels)
    assert any("Quit" in lab for lab in labels)
    assert any("Help" in lab for lab in labels)


def test_menu_refresh_reuses_widgets_and_updates_status(gui):
    """A menu action must not destroy and recreate the whole taskbar menu."""
    first = gui._tray._menu
    first_status = first.get_children()[0].get_child().get_label()
    assert "7200 rpm" in first_status

    def faster_state():
        state = hardware.SystemState(
            hwmon_path="/sys/class/hwmon/hwmonX",
            module_loaded=True,
            temperatures={"coretemp/Package id 0": 70.0},
        )
        state.fans.extend([
            hardware.FanState(index=1, label="Processor Fan", rpm=7300, pwm=0,
                              pwm_enable=1),
            hardware.FanState(index=3, label="Video Fan", rpm=700, pwm=0,
                              pwm_enable=1),
        ])
        return state

    gui.ctl._sampler = faster_state
    gui.ctl.snapshot(force=True)
    gui._refresh_menu()

    assert gui._tray._menu is first
    status = first.get_children()[0].get_child().get_label()
    assert "7300 rpm" in status


def test_menu_marks_the_current_state(gui):
    """The tick is how the operator knows what is already selected."""
    menu = gui._build_menu()
    labels = [
        (r.get_child().get_label() if r.get_child() else "") for r in menu.get_children()
    ]
    # The fixture's intent is CPU=Full, GPU=off.
    assert any(lab.startswith("✓ CPU fan: Full") for lab in labels), labels


def test_menu_exposes_every_shortcut_it_advertises(gui):
    table = core.SurfaceController.SHORTCUTS
    model = core.SurfaceController()
    assert set(table)
    # Whatever the menu advertises must be bindable.
    for item in model.menu_model():
        if item.accelerator:
            assert item.accelerator in table


# ── the window ──────────────────────────────────────────────────────────────

def test_window_has_the_five_tabs(gui):
    gui._show_window()
    nb = window_notebook(gui)
    titles = [
        nb.get_tab_label_text(nb.get_nth_page(i)) for i in range(nb.get_n_pages())
    ]
    assert titles == ["Fans", "Profiles", "Thermal", "Sensors", "Help"]


def test_cpu_offers_no_off_button_but_gpu_does(gui):
    """Policy refuses CPU-off, so shipping the button would be a dead control."""
    gui._show_window()
    cpu = {s for (i, s) in gui._state_buttons if i == 1}
    gpu = {s for (i, s) in gui._state_buttons if i == 3}
    assert FanState.OFF not in cpu
    assert cpu == {FanState.LOW, FanState.FULL, FanState.AUTO}
    assert gpu == set(core.states.ALL_STATES)


def test_active_state_is_highlighted(gui):
    gui._show_window()
    gui._apply_snapshot(gui.ctl.snapshot(force=True))
    active = [
        s for (i, s), btn in gui._state_buttons.items()
        if "suggested-action" in btn.get_style_context().list_classes()
    ]
    assert FanState.FULL in active, "the CPU fan is Full in the fixture intent"
    assert FanState.OFF in active, "the GPU fan is off in the fixture intent"


# ── effect, not appearance ──────────────────────────────────────────────────

def test_clicking_a_state_button_writes_intent(gui, tmp_path):
    """The whole point of the project: a click must reach durable state."""
    gui._show_window()
    # Low is only reachable while the GPU fan is NOT held off: the safety
    # policy forces the CPU to Full whenever GPU is off, because that fan
    # contributes no cooling. The fixture starts with GPU off, so put it on
    # auto first - otherwise this test would be asserting a state the policy
    # refuses, and the "failure" would be the policy working correctly.
    gui._state_buttons[(3, FanState.AUTO)].clicked()
    wait_for(lambda: stored_duty(tmp_path, 3) == -1, what="GPU auto")
    gui._state_buttons[(1, FanState.LOW)].clicked()
    wait_for(lambda: stored_duty(tmp_path, 1) == FanState.LOW.duty,
             what="CPU Low to reach the intent file")
    assert stored_duty(tmp_path, 1) == FanState.LOW.duty


def test_cpu_low_is_coerced_to_full_while_the_gpu_fan_is_held_off(gui, tmp_path):
    """The compensation rule, asserted through the UI rather than around it."""
    gui._show_window()
    gui._state_buttons[(3, FanState.OFF)].clicked()
    wait_for(lambda: stored_duty(tmp_path, 3) == 0, what="GPU off")
    gui._state_buttons[(1, FanState.LOW)].clicked()
    # The click is honoured as far as the policy allows, and no further.
    wait_for(lambda: stored_duty(tmp_path, 1) == 255, what="CPU coerced to Full")
    assert stored_duty(tmp_path, 1) == 255


def test_gpu_button_toggles_and_forces_cpu_full(gui, tmp_path):
    """Holding the grinding GPU fan off must push the CPU to Full, not ignore it."""
    gui._show_window()
    gui._state_buttons[(3, FanState.AUTO)].clicked()
    wait_for(lambda: stored_duty(tmp_path, 3) == -1, what="GPU auto")
    assert stored_duty(tmp_path, 3) == -1, "GPU should be back on auto"

    gui._state_buttons[(3, FanState.OFF)].clicked()
    wait_for(lambda: stored_duty(tmp_path, 3) == 0, what="GPU off")
    assert stored_duty(tmp_path, 3) == 0
    assert stored_duty(tmp_path, 1) == 255, "CPU must be forced to Full to compensate"


def test_tooltip_reports_rpm_not_pwm(gui):
    """pwm reads 0 while the fan spins, so a pwm-based tooltip would say 0%."""
    gui._apply_snapshot(gui.ctl.snapshot(force=True))
    text = gui.ctl.status_line()
    assert "7200 rpm" in text
    assert "700 rpm" in text


def test_change_is_reported_as_settling(gui):
    gui._show_window()          # the readout labels only exist once built
    gui.ctl.set_state(1, FanState.LOW)
    gui._apply_snapshot(gui.ctl.snapshot(force=True))
    assert "settling" in gui._status_labels["fan1"].get_text()


def test_unchanged_snapshot_does_not_reset_slider_adjustments(gui):
    """Setting an unchanged Gtk.Adjustment still causes needless style/layout work."""
    gui._show_window()
    scale, adjustment, choices = gui._fan_sliders[1]

    class CountingAdjustment:
        def __init__(self, wrapped):
            self.wrapped = wrapped
            self.writes = 0

        def get_value(self):
            return self.wrapped.get_value()

        def set_value(self, value):
            self.writes += 1
            self.wrapped.set_value(value)

    counted = CountingAdjustment(adjustment)
    gui._fan_sliders[1] = (scale, counted, choices)
    snap = gui.ctl.snapshot(force=True)
    counted.set_value(float(choices.index(snap.desired[1])))
    counted.writes = 0

    gui._apply_snapshot(snap)
    assert counted.writes == 0


# ── lifecycle ───────────────────────────────────────────────────────────────

def test_initial_idle_refresh_runs_once(gui, tmp_path, monkeypatch):
    """The startup idle source must not become a free-running refresh loop."""
    from fan_control.gui import surface as gui_surface

    app = gui_surface.SurfaceApp(
        controller=gui.ctl,
        lock_path=tmp_path / "one-shot.lock",
    )
    calls = 0

    def tick() -> bool:
        nonlocal calls
        calls += 1
        return True

    app._tick = tick
    real_idle_add = gui_surface.GLib.idle_add
    sources: list[int] = []
    callbacks = []

    def recording_idle_add(callback, *args):
        source = real_idle_add(callback, *args)
        sources.append(source)
        callbacks.append((callback, args))
        return source

    monkeypatch.setattr(gui_surface.GLib, "idle_add", recording_idle_add)
    try:
        assert app.build(show_panel=False)
        assert len(callbacks) == 1
        callback, callback_args = callbacks[0]
        assert callback(*callback_args) is False
        assert calls == 1
    finally:
        app.shutdown()
        for source in sources:
            try:
                gui_surface.GLib.source_remove(source)
            except Exception:
                pass


def test_shutdown_cancels_queued_startup_callback(gui, tmp_path, monkeypatch):
    """Quitting before the first idle callback must not submit work to a dead pool."""
    from fan_control.gui import surface as gui_surface

    app = gui_surface.SurfaceApp(
        controller=gui.ctl,
        lock_path=tmp_path / "cancel-startup.lock",
    )
    calls = 0

    def tick() -> bool:
        nonlocal calls
        calls += 1
        return True

    app._tick = tick
    callbacks = []
    real_idle_add = gui_surface.GLib.idle_add

    def recording_idle_add(callback, *args):
        callbacks.append((callback, args))
        return real_idle_add(callback, *args)

    monkeypatch.setattr(gui_surface.GLib, "idle_add", recording_idle_add)
    assert app.build(show_panel=False)
    app.shutdown()
    callback, callback_args = callbacks[0]
    assert callback(*callback_args) is False
    assert calls == 0
    assert gui_surface.SurfaceApp._tick(app) is False


def test_tray_panel_action_workflow_end_to_end(gui, tmp_path):
    """Open the panel, change both fans, close/reopen, then quit in a real loop."""
    from gi.repository import Gtk, GLib

    outcome: dict[str, object] = {}
    timeout_id = 0

    def start() -> bool:
        gui._show_window()
        gui._state_buttons[(3, FanState.AUTO)].clicked()
        return False

    def after_gpu_auto() -> bool:
        if stored_duty(tmp_path, 3) != -1:
            return True
        gui._on_window_closed()
        gui._show_window()
        gui._state_buttons[(1, FanState.LOW)].clicked()
        return False

    def after_cpu_low() -> bool:
        nonlocal timeout_id
        active = "suggested-action" in gui._state_buttons[
            (1, FanState.LOW)
        ].get_style_context().list_classes()
        if stored_duty(tmp_path, 1) != FanState.LOW.duty or not active:
            return True
        outcome["cpu_low"] = active
        outcome["window_reopened"] = gui._window is not None
        GLib.source_remove(timeout_id)
        gui._quit()
        return False

    def timeout() -> bool:
        outcome["error"] = "workflow timed out"
        gui._quit()
        return False

    GLib.timeout_add(0, start)
    GLib.timeout_add(50, after_gpu_auto)
    GLib.timeout_add(50, after_cpu_low)
    timeout_id = GLib.timeout_add(5000, timeout)
    Gtk.main()

    assert "error" not in outcome, outcome
    assert outcome == {"cpu_low": True, "window_reopened": True}, outcome


def test_closing_the_window_leaves_intent_untouched(gui, tmp_path):
    """Closing the UI must never mean stopped cooling."""
    before = (tmp_path / "desired.json").read_text()
    gui._show_window()
    gui._on_window_closed()
    assert (tmp_path / "desired.json").read_text() == before
    assert gui._window is None


def test_shutdown_releases_the_lock(gui, tmp_path):
    from fan_control.gui.surface import SurfaceApp
    gui.shutdown()
    # The lock is free again, so a fresh app can take it.
    app2 = SurfaceApp(controller=gui.ctl, lock_path=tmp_path / "surface.lock")
    assert app2.build(show_panel=False) is True
    app2.shutdown()


def test_a_second_app_refuses_the_same_lock(gui, tmp_path):
    from fan_control.gui.surface import SurfaceApp
    app2 = SurfaceApp(controller=gui.ctl, lock_path=gui._lock_path)
    assert app2.build(show_panel=False) is False


def test_help_tab_reports_a_missing_manual_rather_than_crashing(gui):
    """A missing manual is a message, not a traceback."""
    gui._show_window()
    nb = window_notebook(gui)
    help_page = nb.get_nth_page(4)
    labels = [
        c.get_label() for c in help_page.get_children()
        if hasattr(c, "get_label") and c.get_label()
    ]
    assert any("manual" in lab.lower() for lab in labels)


# ── the isolation this suite depends on ─────────────────────────────────────

def test_the_private_display_is_not_the_live_session(gui):
    """If this ever reads :0, the suite can collide with a real desktop."""
    import os
    assert os.environ["DISPLAY"] == xvfb_display_of(gui)
    assert os.environ["DISPLAY"] != ":0"


def test_xvfb_never_reuses_display_zero(xvfb):
    assert xvfb != ":0"
    assert int(xvfb.lstrip(":")) >= 90


def test_no_test_can_reach_the_real_intent_file(gui, tmp_path):
    """A test that wrote the real intent would change the machine's cooling."""
    from fan_control import intent
    assert str(intent.INTENT_PATH) != str(tmp_path / "desired.json")
    assert gui.ctl._intent_path == tmp_path / "desired.json"


# ── tray temperature label (optional panel temperature display) ─────────────

def test_tray_label_caches_ui_settings_between_snapshots(gui, monkeypatch):
    from fan_control import config

    real_load = config.load_ui_settings
    calls = 0

    def counted_load():
        nonlocal calls
        calls += 1
        return real_load()

    monkeypatch.setattr(config, "load_ui_settings", counted_load)
    snap = gui.ctl.snapshot(force=True)
    gui._apply_tray_label(snap)
    gui._apply_tray_label(snap)
    assert calls == 1


def test_tray_label_shows_package_temperature(gui, monkeypatch, tmp_path):
    from fan_control import config

    monkeypatch.setattr(config, "UI_SETTINGS_FILE", tmp_path / "ui.json")
    config.set_ui_setting("tray_show_temperature", True)
    snap = gui.ctl.snapshot(force=True)
    gui._apply_snapshot(snap)
    assert gui._last_tray_label == "70°C"
    # tray_icon path: actual backend receives label
    labels: list[str] = []
    original = gui._tray.set_label
    gui._tray.set_label = lambda text: (labels.append(text), original(text))
    gui._last_tray_label = None
    gui._apply_snapshot(snap)
    assert labels == ["70°C"]


def test_tray_label_unavailable_temperature(gui, monkeypatch, tmp_path):
    from fan_control import config, hardware

    monkeypatch.setattr(config, "UI_SETTINGS_FILE", tmp_path / "ui.json")
    config.set_ui_setting("tray_show_temperature", True)

    def fake_state():
        st = hardware.SystemState(hwmon_path="/sys/class/hwmon/hwmonX", module_loaded=True, temperatures={})
        st.fans.append(hardware.FanState(index=1, label="Processor Fan", rpm=7200, pwm=0, pwm_enable=1))
        st.fans.append(hardware.FanState(index=3, label="Video Fan", rpm=700, pwm=0, pwm_enable=1))
        return st

    gui.ctl._sampler = fake_state
    snap = gui.ctl.snapshot(force=True)
    gui._apply_snapshot(snap)
    assert gui._last_tray_label == "--°C"


def test_tray_label_updates_on_snapshot_refresh(gui, monkeypatch, tmp_path):
    from fan_control import config, hardware

    monkeypatch.setattr(config, "UI_SETTINGS_FILE", tmp_path / "ui.json")
    config.set_ui_setting("tray_show_temperature", True)
    readings = {"temp": 70.0}

    def fake_state():
        st = hardware.SystemState(
            hwmon_path="/sys/class/hwmon/hwmonX",
            module_loaded=True,
            temperatures={"coretemp/Package id 0": readings["temp"]},
        )
        st.fans.append(hardware.FanState(index=1, label="Processor Fan", rpm=7200, pwm=0, pwm_enable=1))
        st.fans.append(hardware.FanState(index=3, label="Video Fan", rpm=700, pwm=0, pwm_enable=1))
        return st

    gui.ctl._sampler = fake_state
    gui._apply_snapshot(gui.ctl.snapshot(force=True))
    assert gui._last_tray_label == "70°C"

    readings["temp"] = 83.2
    gui._apply_snapshot(gui.ctl.snapshot(force=True))
    assert gui._last_tray_label == "83°C"


def test_tray_label_toggle_persists_across_reload(gui, monkeypatch, tmp_path):
    from fan_control import config
    from fan_control.gui.surface import SurfaceApp

    monkeypatch.setattr(config, "UI_SETTINGS_FILE", tmp_path / "ui.json")
    config.set_ui_setting("tray_show_temperature", True)
    gui._apply_snapshot(gui.ctl.snapshot(force=True))
    assert gui._last_tray_label == "70°C"

    # Toggle off via menu action (same path as tray menu click)
    gui._on_activate(None, "toggle-temp-label")
    assert config.get_ui_setting("tray_show_temperature") is False
    assert gui._last_tray_label == ""

    # Reload: fresh app instance reads persisted setting from ui.json
    gui2 = SurfaceApp(controller=gui.ctl, lock_path=tmp_path / "surface2.lock")
    assert gui2.build(show_panel=False) is True
    try:
        gui2._apply_snapshot(gui.ctl.snapshot(force=True))
        assert gui2._last_tray_label == ""
        checked = next(m.checked for m in gui2.ctl.menu_model() if m.id == "toggle-temp-label")
        assert checked is False
    finally:
        gui2.shutdown()
