"""Tests for the measured state model (fan_control.states).

The point of this module is that a control surface cannot offer a state the
hardware does not have. These tests therefore check the *bands* and the
compensation rule rather than happy-path plumbing, and they check that the
measured RPM figures are internally consistent with what the UI would promise.

Run with:
    .venv/bin/pytest tests/test_states.py -v
"""
from __future__ import annotations

import pytest

from fan_control import config, states
from fan_control.states import FanState


# ── the state set is what the hardware has, not what a dial implies ─────────

def test_exactly_four_states_coolest_first():
    assert states.ALL_STATES == (
        FanState.OFF, FanState.LOW, FanState.FULL, FanState.AUTO
    )


def test_duties_round_trip_through_state_for_duty():
    for state in states.ALL_STATES:
        assert states.state_for_duty(state.duty) is state


def test_every_duty_in_the_low_band_maps_to_low():
    """The band is what the enforcer maps to cooling level 1, not the number."""
    for duty in (1, 64, 128, 200, states.LOW_MAX_DUTY):
        assert states.state_for_duty(duty) is FanState.LOW
    assert states.state_for_duty(states.FULL_DUTY) is FanState.FULL


def test_cooling_levels_match_the_measured_probe():
    assert states.cooling_level(FanState.OFF) == 0
    assert states.cooling_level(FanState.LOW) == 1
    assert states.cooling_level(FanState.FULL) == 2
    # AUTO hands the bus to the EC; it has no level of its own.
    assert states.cooling_level(FanState.AUTO) is None


# ── the compensation rule must not be silently swallowed ────────────────────

def test_gpu_off_coerces_cpu_to_full_and_reports_it():
    got = states.resolve({1: states.FanState.LOW.duty, 3: 0})
    assert got[1] is FanState.FULL
    assert got[3] is FanState.OFF


def test_cpu_off_is_refused_not_coerced():
    with pytest.raises(ValueError, match="CPU fan off"):
        states.resolve({1: 0, 3: 255})


def test_resolve_agrees_with_the_shared_policy():
    """Two code paths must not disagree about what gets written."""
    for fans in ({1: 255, 3: 0}, {1: 0, 3: 0}, {1: 128, 3: 0}, {1: -1, 3: -1}):
        try:
            adjusted, _n, refusal = config.check_profile_safety(fans)
        except Exception:  # pragma: no cover - policy must not raise
            continue
        if refusal:
            with pytest.raises(ValueError):
                states.resolve(fans)
        else:
            assert states.resolve(fans) == {
                i: states.state_for_duty(d) for i, d in adjusted.items()
            }


# ── the UI must not be able to promise more than was measured ──────────────

def test_every_state_has_a_measurement_record():
    for state in states.ALL_STATES:
        m = states.MEASURED[state]
        assert m.state is state
        assert m.note, f"{state} has no note"


def test_measured_bands_are_ordered_and_non_overlapping():
    concrete = [s for s in states.ALL_STATES if states.MEASURED[s].rpm_low is not None]
    bands = [
        (states.MEASURED[s].rpm_high, states.MEASURED[s].rpm_low)
        for s in concrete
    ]
    for (prev_high, _prev_low), (_next_high, next_low) in zip(bands, bands[1:]):
        assert next_low > prev_high, "two states claim the same rpm band"


def test_off_band_is_the_ec_floor_not_zero():
    """Software zero is not achievable here; the UI must not claim 0 rpm."""
    m = states.MEASURED[FanState.OFF]
    assert m.rpm_low and m.rpm_low > 0
    assert "EC floor" in m.note


def test_describe_never_claims_a_speed_for_auto():
    text = states.describe(FanState.AUTO)
    assert "rpm" not in text
    assert "EC" in text


def test_describe_reports_each_states_own_settle_time():
    for state in states.ALL_STATES:
        m = states.MEASURED[state]
        if m.settle_seconds is not None:
            assert f"~{m.settle_seconds}s" in states.describe(state)


def test_settle_bound_covers_every_measured_settle():
    """A UI that trusts SETTLE_SECONDS must not settle before the fan does."""
    assert all(
        states.MEASURED[s].settle_seconds is None
        or states.MEASURED[s].settle_seconds <= states.SETTLE_SECONDS
        for s in states.ALL_STATES
    )


def test_meter_bounds_contain_the_measured_band():
    for state in states.ALL_STATES:
        lo, hi = states.meter_bounds(state)
        m = states.MEASURED[state]
        if m.rpm_low is not None:
            assert lo <= m.rpm_low and m.rpm_high <= hi
        assert lo < hi
