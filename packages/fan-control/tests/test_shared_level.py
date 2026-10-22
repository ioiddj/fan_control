"""Tests for the shared-EC-level constraint on m15 R2 / Alienware.

`/sys/class/thermal/cooling_device*` for `dell-smm-fan1` and
`dell-smm-fan3` are two *views of one EC cooling register*. Verified by hand
on 2026-09-30 with the enforcer stopped:

    write cooling_device23 (fan1) cur_state=2  ->  cd23=2 cd24=2
    write cooling_device24 (fan3) cur_state=0  ->  cd23=0 cd24=0   # fan1 zeroed

So the intended posture "CPU max + GPU off" is not expressible: commanding the
GPU fan off necessarily commands the CPU fan off. Any writer that treats the
levels as independent will silently stop CPU cooling.

The correct behaviour is to refuse the impossible combination and degrade to
the nearest achievable shared level, loudly, rather than zero the CPU fan.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import fan_enforcer as fe  # noqa: E402


class FakeCooling:
    """A shared cooling register exposed through two per-fan views.

    The module resolves a cooling device to a *path* and then calls the free
    function ``_write_int(path, value)``, so the fake intercepts ``_write_int``
    and recognises the per-fan views by name. Any view's write moves both,
    which is the whole point: the register is not per-fan.
    """

    def __init__(self) -> None:
        self.value = 0
        self.writes: list[tuple[str, int]] = []


@pytest.fixture
def shared(monkeypatch: pytest.MonkeyPatch) -> FakeCooling:
    reg = FakeCooling()

    def fake_find(idx: int) -> Path:
        return Path(f"/sys/class/thermal/cooling_device_fan{idx}")

    def fake_write_int(path: Path, value: int) -> bool:
        name = path.name  # cooling_device_fan1 / cooling_device_fan3
        reg.value = value
        reg.writes.append((name, value))
        return True

    def fake_read_int(path: Path) -> int | None:
        return reg.value

    monkeypatch.setattr(fe, "find_cooling_device", fake_find)
    monkeypatch.setattr(fe, "_write_int", fake_write_int)
    monkeypatch.setattr(fe, "_read_int", fake_read_int)
    return reg


def _desired(**specs: dict) -> dict[int, dict]:
    return {int(k): v for k, v in specs.items()}


# ── the bug: mixed on + off must not zero the CPU fan ────────────────────────

def test_mixed_on_off_does_not_zero_cpu_fan(shared: FakeCooling) -> None:
    """'CPU max + GPU off' must degrade to a shared level, not to all-off."""
    fe.apply_once(
        Path("/nonexistent-hwmon"),
        [1, 3],
        _desired(**{"1": {"pwm": 255, "off": False}, "3": {"pwm": 0, "off": True}}),
    )
    assert shared.value != 0, "CPU fan was zeroed: shared EC level clobbered by off-fan"
    assert shared.value >= 1


def test_no_posture_writes_zero_while_cpu_wanted_duty(shared: FakeCooling) -> None:
    """The invariant, checked across every posture: if fan1 wants duty, the
    final shared-level write must not be 0. This is the property that keeps the
    CPU fan alive regardless of which branch of apply_once runs."""
    postures = {
        "mixed on+off": {"1": {"pwm": 255, "off": False}, "3": {"pwm": 0, "off": True}},
        "gpu off, cpu quiet": {"1": {"pwm": 128, "off": False}, "3": {"pwm": 0, "off": True}},
        "both 128": {"1": {"pwm": 128, "off": False}, "3": {"pwm": 128, "off": False}},
        "both 255": {"1": {"pwm": 255, "off": False}, "3": {"pwm": 255, "off": False}},
        "cpu only": {"1": {"pwm": 255, "off": False}},
    }
    for name, desired in postures.items():
        shared.writes.clear()
        shared.value = 0
        fe.apply_once(
            Path("/nonexistent-hwmon"),
            [1, 3],
            _desired(**desired),
        )
        levels = [v for node, v in shared.writes if "cur_state" in node]
        assert levels, f"{name}: no level write at all"
        assert levels[-1] != 0, f"{name}: final level 0 would stop the CPU fan"


def test_mixed_on_off_keeps_cpu_fan_cooling(shared: FakeCooling) -> None:
    """The CPU fan must be left at a cooling level, whatever the GPU asked for."""
    fe.apply_once(
        Path("/nonexistent-hwmon"),
        [1, 3],
        _desired(**{"1": {"pwm": 255, "off": False}, "3": {"pwm": 0, "off": True}}),
    )
    # last write to the shared register must be a cooling level, not 0
    if shared.writes:
        assert shared.writes[-1][1] >= 1


def test_all_off_is_still_honoured(shared: FakeCooling) -> None:
    """An explicit all-off request is the operator's call and must still work."""
    fe.apply_once(
        Path("/nonexistent-hwmon"),
        [1, 3],
        _desired(
            **{"1": {"pwm": 0, "off": True}, "3": {"pwm": 0, "off": True}},
        ),
    )
    assert shared.value == 0


def test_all_on_is_unchanged(shared: FakeCooling) -> None:
    fe.apply_once(
        Path("/nonexistent-hwmon"),
        [1, 3],
        _desired(
            **{"1": {"pwm": 255, "off": False}, "3": {"pwm": 255, "off": False}},
        ),
    )
    assert shared.value == 2


def test_pwm_below_255_maps_to_level_one(shared: FakeCooling) -> None:
    """pwm 128 is the only way to ask for the quiet-but-cooling level."""
    fe.apply_once(
        Path("/nonexistent-hwmon"),
        [1, 3],
        _desired(
            **{"1": {"pwm": 128, "off": False}, "3": {"pwm": 128, "off": False}},
        ),
    )
    assert shared.value == 1


# ── the planner: the shared-level decision, pure and testable ────────────────

def test_resolve_mixed_on_off_reports_conflict() -> None:
    on, off, autos = fe.resolve_intents(
        {1: {"pwm": 255, "off": False, "auto": False}, 3: {"pwm": 0, "off": True, "auto": False}},
        fans=[1, 3],
    )
    # the GPU 'off' cannot be honoured without killing CPU cooling
    assert 3 not in off
    assert 1 in on


def test_resolve_keeps_explicit_all_off() -> None:
    on, off, autos = fe.resolve_intents(
        {1: {"pwm": 0, "off": True, "auto": False}, 3: {"pwm": 0, "off": True, "auto": False}},
        fans=[1, 3],
    )
    assert not on
    assert sorted(off) == [1, 3]


def test_resolve_pure_on_keeps_duties() -> None:
    on, off, autos = fe.resolve_intents(
        {1: {"pwm": 255, "off": False, "auto": False}, 3: {"pwm": 128, "off": False, "auto": False}},
        fans=[1, 3],
    )
    assert on == {1: 255, 3: 128}
    assert not off


# ── the warning must not become the log ─────────────────────────────────────
#
# resolve_intents() runs every 1.5 s under fan-enforcer.service. Writing the
# degraded-intent warning on every pass filled the journal with the same line
# roughly 57,600 times a day, which is how a standing condition (ISS-010, open
# since 2026-09-30) became invisible: the signal was there, buried in itself.
#
# The rule: say it when the condition *changes*, then re-state it rarely so a
# condition that persists is still visible to someone reading the journal later.

def test_warning_emitted_once_per_condition_not_every_pass(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(fe.time, "monotonic", lambda: 1000.0)
    fe.reset_warning_state()
    desired = {1: {"pwm": 255, "off": False, "auto": False},
               3: {"pwm": 0, "off": True, "auto": False}}
    for _ in range(20):
        fe.resolve_intents(desired, fans=[1, 3])
    assert capsys.readouterr().err.count("shared EC cooling level") == 1


def test_warning_repeats_after_the_repeat_interval(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A condition that never resolves must still resurface periodically."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(fe.time, "monotonic", lambda: clock["t"])
    fe.reset_warning_state()
    desired = {1: {"pwm": 255, "off": False, "auto": False},
               3: {"pwm": 0, "off": True, "auto": False}}
    fe.resolve_intents(desired, fans=[1, 3])
    for step in range(1, 41):
        clock["t"] = 1000.0 + step * fe.WARNING_REPEAT_SECONDS
        fe.resolve_intents(desired, fans=[1, 3])
    # 40 further passes spaced one repeat-interval apart: each may re-state,
    # but none of them may be silent forever.
    assert capsys.readouterr().err.count("shared EC cooling level") >= 2


def test_warning_returns_when_the_condition_changes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(fe.time, "monotonic", lambda: 1000.0)
    fe.reset_warning_state()
    mixed = {1: {"pwm": 255, "off": False, "auto": False},
             3: {"pwm": 0, "off": True, "auto": False}}
    quiet = {1: {"pwm": 128, "off": False, "auto": False},
             3: {"pwm": 0, "off": False, "auto": True}}
    for _ in range(5):
        fe.resolve_intents(mixed, fans=[1, 3])
    assert capsys.readouterr().err.count("shared EC cooling level") == 1
    for _ in range(5):
        fe.resolve_intents(quiet, fans=[1, 3])
    assert capsys.readouterr().err.count("shared EC cooling level") == 0
    for _ in range(5):
        fe.resolve_intents(mixed, fans=[1, 3])
    assert capsys.readouterr().err.count("shared EC cooling level") == 1
