"""The shared EC cooling register: one model, one write path.

``/sys/class/thermal/cooling_device23`` (``dell-smm-fan1``) and
``cooling_device24`` (``dell-smm-fan3``) are two *views of one EC cooling
register*. Verified by hand on 2026-09-30 with the daemon stopped:

    write cooling_device23 (fan1) cur_state=2  ->  cd23=2 cd24=2
    write cooling_device24 (fan3) cur_state=0  ->  cd23=0 cd24=0   # fan1 zeroed

So the intended posture "CPU max + GPU off" is not expressible through the
shared *level* register alone: writing level 0 for the GPU fan zeroes the CPU
fan too. The correct behaviour is to honour the GPU off request per-fan (PWM 0
with manual enable) while keeping the CPU fan on the shared bus level, and to
flag the posture as conflicted so the operator knows the bus cannot hold one
fan still while another turns.

The CPU fan itself must never be zeroed while another fan needs cooling; an
off request for fan1 while another fan runs is coerced to max duty (safety
backstop). These tests assert the property on both entry points (the control
surface via ``fan_control.hardware.apply_fans`` and the daemon via
``fan_control.enforce``), and that they agree.
"""
from __future__ import annotations

import pytest

from fan_control import ec, enforce, hardware


# ── the invariant: a fan that wants duty never gets a zeroed ec_bus ────────────

@pytest.mark.parametrize(
    "desired",
    [
        {"1": 255, "3": 0},      # the GPU-off profile: mixed
        {"1": 128, "3": 0},      # CPU quiet, GPU off: still mixed
        {"1": 255, "3": 255},    # everything full
        {"1": 128, "3": 128},    # everything quiet-but-cooling
        {"1": 255},              # CPU only
        {"1": 255, "3": -1},     # CPU full, GPU on auto
    ],
)
def test_no_posture_zeroes_the_bus_while_a_fan_wants_duty(
    ec_bus, desired: dict[int, int]
) -> None:
    ec.apply_plan(str(ec_bus.hwmon), ec.plan(desired))
    assert ec_bus.level_writes, f"{desired}: no level write at all"
    assert ec_bus.level_writes[-1] != 0, (
        f"{desired}: the final level write is 0, which stops the CPU fan"
    )


def test_mixed_on_off_honours_the_off_override(ec_bus) -> None:
    """Off is a manual override: the GPU fan stays off via per-fan PWM 0 while
    the CPU fan keeps its duty on the shared bus level. The posture is
    flagged conflicted because the bus cannot hold one fan still while another
    turns.
    """
    p = ec.plan({1: 255, 3: 0})
    assert p.conflicted, "a mixed on/off posture is conflicted"
    assert p.off == [3], "the GPU off request is honoured, not dropped"
    assert 1 in p.on and p.on[1] == 255, "the CPU fan keeps its duty"
    assert p.dropped == [], "nothing is dropped: off is held by per-fan PWM"
    ec.apply_plan(str(ec_bus.hwmon), p)
    # the shared level stays non-zero so the CPU fan keeps cooling
    assert ec_bus.level_writes[-1] != 0, (
        "the final level write must not be 0 (that would stop the CPU fan)"
    )


def test_all_off_is_still_honoured(ec_bus) -> None:
    p = ec.plan({1: 0, 3: 0})
    assert p.all_off
    assert p.dropped == []
    ec.apply_plan(str(ec_bus.hwmon), p)
    assert ec_bus.level == 0


def test_cpu_off_is_coerced_to_max_when_another_fan_runs(ec_bus) -> None:
    """Safety backstop: zeroing the CPU fan while another fan needs cooling
    would overheat the CPU, so fan1's off is coerced to max instead."""
    p = ec.plan({1: 0, 3: 255})
    assert p.conflicted
    assert p.dropped == [1], "the CPU off is dropped (coerced to max)"
    assert 1 in p.on and p.on[1] == 255, "the CPU fan is coerced to max"
    assert 3 in p.on and p.on[3] == 255, "the GPU fan keeps its duty"
    assert not p.off, "no off remains after coercion"


def test_duty_255_drives_the_full_level(ec_bus) -> None:
    ec.apply_plan(str(ec_bus.hwmon), ec.plan({1: 255, 3: 255}))
    assert ec_bus.level == 2


def test_duty_128_drives_the_medium_level(ec_bus) -> None:
    """An intermediate raw duty is inert unless the level is driven too (ISS-009)."""
    ec.apply_plan(str(ec_bus.hwmon), ec.plan({1: 128, 3: 128}))
    assert ec_bus.level == 1


def test_the_level_is_written_once(ec_bus) -> None:
    """One register, one write: writing it per fan is what clobbered the CPU fan."""
    ec.apply_plan(str(ec_bus.hwmon), ec.plan({1: 255, 3: 255}))
    assert len(ec_bus.level_writes) == 1


# ── the two entry points must agree (ISS-011: the seam is the bug farm) ─────

def test_control_surface_and_daemon_agree(ec_bus) -> None:
    """The same intent, applied through either entry point, ends in the same state.

    They used to disagree: the control surface wrote the off-fan's level 0
    after the on-fan's duty, so ``fanctl apply`` stopped the CPU fan while the
    daemon — which had been written to prevent exactly that — did not.
    """
    intent_map = {1: 255, 3: 0}

    hardware.apply_fans(str(ec_bus.hwmon), intent_map)
    via_surface = list(ec_bus.writes)
    surface_level = ec_bus.level

    ec_bus.writes.clear()
    (ec_bus.cooling / "cur_state").write_text("0\n")
    enforce.apply_once(ec_bus.hwmon, [1, 3], intent_map)
    via_daemon = list(ec_bus.writes)
    daemon_level = ec_bus.level

    assert surface_level == daemon_level, (
        f"the control surface ended at level {surface_level} and the daemon at "
        f"{daemon_level}; they enforce different postures"
    )
    assert surface_level != 0, "the shared ec_bus was zeroed"
    assert via_surface == via_daemon, (
        "the two entry points wrote different sequences:\n"
        f"  surface: {via_surface}\n  daemon:  {via_daemon}"
    )


def test_daemon_and_control_surface_agree_on_all_off(ec_bus) -> None:
    hardware.apply_fans(str(ec_bus.hwmon), {1: 0, 3: 0})
    surface_level = ec_bus.level
    (ec_bus.cooling / "cur_state").write_text("2\n")
    enforce.apply_once(ec_bus.hwmon, [1, 3], {1: 0, 3: 0})
    assert ec_bus.level == surface_level == 0


def test_daemon_rewrites_after_an_ec_revert_on_unchanged_intent(ec_bus) -> None:
    """Every pass must re-apply, even when the intent has not changed.

    The Dell EC periodically reverts fans to auto (HARDWARE_NOTES.md:48). The
    daemon's repetition is the only active defence — `fanctl hold` merely
    samples. A prior `_LAST_APPLIED` early return silently lost the hold when
    the EC reverted between passes; this test pins the corrected behaviour.
    """
    intent_map = {1: 255, 3: 0}
    enforce.apply_once(ec_bus.hwmon, [1, 3], intent_map)
    assert ec_bus.level != 0

    # Simulate the EC reverting the shared level and PWM registers to auto.
    (ec_bus.cooling / "cur_state").write_text("0\n")
    for idx in (1, 3):
        (ec_bus.hwmon / f"pwm{idx}_enable").write_text("2\n")
        (ec_bus.hwmon / f"pwm{idx}").write_text("0\n")
    ec_bus.writes.clear()

    # Same intent, next tick: the daemon must re-apply regardless of dedupe.
    wrote = enforce.apply_once(ec_bus.hwmon, [1, 3], intent_map)
    assert wrote is True
    assert ec_bus.level != 0, "the EC revert was not corrected"
    assert any(name.startswith("pwm") for name, _ in ec_bus.writes)
    assert any(name == "cur_state" for name, _ in ec_bus.writes)


# ── the daemon's own planner ───────────────────────────────────────────────

def test_resolve_reports_the_conflict(capsys: pytest.CaptureFixture[str]) -> None:
    enforce.reset_warning_state()
    on, off, autos = enforce.resolve_intents({1: 255, 3: 0}, fans=[1, 3])
    assert 3 in off, "the GPU off request is honoured as an off override"
    assert on == {1: 255}, "the CPU fan keeps its duty"
    assert autos == []
    err = capsys.readouterr().err
    assert "honoured off override" in err, err
    assert "see ISS-010" in err


def test_resolve_keeps_an_explicit_all_off() -> None:
    on, off, autos = enforce.resolve_intents({1: 0, 3: 0}, fans=[1, 3])
    assert not on
    assert sorted(off) == [1, 3]


def test_resolve_keeps_pure_duties() -> None:
    on, off, autos = enforce.resolve_intents({1: 255, 3: 128}, fans=[1, 3])
    assert on == {1: 255, 3: 128}
    assert not off


# ── the warning must not become the log ─────────────────────────────────────
#
# The planner runs every 1.5 s under fan-enforcer.service. Writing the
# degraded-intent warning on every pass filled the journal with the same line
# roughly 57,600 times a day, which is how a standing condition (ISS-010, open
# since 2026-09-30) became invisible: the signal was there, buried in itself.
#
# The rule: say it when the condition *changes*, then re-state it rarely so a
# condition that persists is still visible to someone reading the journal later.

_HONOURED = "honoured off override"


def test_warning_emitted_once_per_condition_not_every_pass(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(enforce.time, "monotonic", lambda: 1000.0)
    enforce.reset_warning_state()
    for _ in range(20):
        enforce.resolve_intents({1: 255, 3: 0}, fans=[1, 3])
    assert capsys.readouterr().err.count(_HONOURED) == 1


def test_warning_repeats_after_the_repeat_interval(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A condition that never resolves must still resurface periodically."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(enforce.time, "monotonic", lambda: clock["t"])
    enforce.reset_warning_state()
    enforce.resolve_intents({1: 255, 3: 0}, fans=[1, 3])
    for step in range(1, 41):
        clock["t"] = 1000.0 + step * enforce.WARNING_REPEAT_SECONDS
        enforce.resolve_intents({1: 255, 3: 0}, fans=[1, 3])
    assert capsys.readouterr().err.count(_HONOURED) >= 2


def test_warning_returns_when_the_condition_changes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(enforce.time, "monotonic", lambda: 1000.0)
    enforce.reset_warning_state()
    for _ in range(5):
        enforce.resolve_intents({1: 255, 3: 0}, fans=[1, 3])
    assert capsys.readouterr().err.count(_HONOURED) == 1
    for _ in range(5):
        enforce.resolve_intents({1: 128, 3: -1}, fans=[1, 3])
    assert capsys.readouterr().err.count(_HONOURED) == 0
    for _ in range(5):
        enforce.resolve_intents({1: 255, 3: 0}, fans=[1, 3])
    assert capsys.readouterr().err.count(_HONOURED) == 1
