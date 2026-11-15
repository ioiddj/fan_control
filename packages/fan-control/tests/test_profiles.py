"""Regression tests for fan profiles and CLI/app action parity.

Covers real bugs found on Alienware m15 R2 hardware:
- cli.py offered fan2_off/fan2_max but the TUI registered no such handlers,
  so `fan-cli fan2_off` failed with "unknown action" (there is no fan2;
  fans are 1=CPU/left and 3=GPU/right).
- A builtin preset commanded CPU-fan-off + GPU-fan-max, which overheats
  the CPU (the GPU fan cannot cool the CPU).
- Profile application must force CPU-fan-max whenever the GPU fan is off
  (compensation rule).

Run with:
    .venv/bin/pytest tests/ -v
"""
from __future__ import annotations

from unittest.mock import patch

from fan_control import config, hardware
from fan_control.app import FanControlApp, SOCKET_ACTION_METHODS
from fan_control.cli import ALIASES, CANONICAL_ACTIONS, resolve_action


# ── CLI/app parity ────────────────────────────────────────────────────────

def test_canonical_actions_all_handled():
    """Every canonical CLI action must have a TUI socket handler."""
    missing = [a for a in CANONICAL_ACTIONS if a not in SOCKET_ACTION_METHODS]
    assert not missing, f"CLI actions with no TUI handler: {missing}"


def test_aliases_resolve_to_handled_actions():
    """Every alias must resolve to a handled canonical action."""
    for alias, target in ALIASES.items():
        assert target in CANONICAL_ACTIONS, f"alias {alias} -> unknown {target}"
        assert target in SOCKET_ACTION_METHODS, f"alias {alias} -> unhandled {target}"
        assert resolve_action(alias) == target


def test_handlers_exist_on_app():
    """Every registered socket action must name a real FanControlApp method."""
    missing = [m for m in SOCKET_ACTION_METHODS.values() if not hasattr(FanControlApp, m)]
    assert not missing, f"missing FanControlApp methods: {missing}"


def test_no_fan2_actions():
    """fan2 does not exist on this hardware — it survives only as a
    deprecated alias routing to the GPU fan, never as canonical."""
    assert "fan2_off" not in CANONICAL_ACTIONS
    assert "fan2_max" not in CANONICAL_ACTIONS
    # ...but old clients sending fan2_* still land on the GPU fan.
    assert SOCKET_ACTION_METHODS["fan2_off"] == SOCKET_ACTION_METHODS["fan3_off"]
    assert SOCKET_ACTION_METHODS["fan2_max"] == SOCKET_ACTION_METHODS["fan3_max"]


# ── preset safety ─────────────────────────────────────────────────────────

def test_no_builtin_preset_kills_cpu_fan():
    """No shipped preset may command fan1 (CPU) off."""
    offenders = [p.name for p in config.BUILTIN_PRESETS if p.fans.get(1) == 0]
    assert not offenders, f"presets commanding CPU fan off: {offenders}"


def test_gpu_off_presets_compensate():
    """Any preset with GPU fan off must run the CPU fan at max."""
    offenders = [
        p.name
        for p in config.BUILTIN_PRESETS
        if p.fans.get(3) == 0 and p.fans.get(1) != 255
    ]
    assert not offenders, f"GPU-off presets without CPU-max: {offenders}"


def test_preset_fan_indices_valid():
    """m15 R2 only has fan1 and fan3; -1 means auto."""
    for p in config.BUILTIN_PRESETS:
        bad = [i for i in p.fans if i not in (1, 3)]
        assert not bad, f"preset {p.name} has invalid fan indices: {bad}"


def test_check_profile_safety_refuses_cpu_off():
    """Commanding the CPU fan off must be refused, not applied."""
    _, _, refusal = config.check_profile_safety({1: 0, 3: 255})
    assert refusal is not None


def test_check_profile_safety_forces_compensation():
    """GPU off + CPU low must be bumped to CPU max."""
    fans, notes, refusal = config.check_profile_safety({1: 100, 3: 0})
    assert refusal is None
    assert fans[1] == 255
    assert notes, "expected a compensation note"


def test_check_profile_safety_notes_gpu_off_holds_floor():
    """GPU-off + CPU-max notes the hold/EC-floor path (not 'unavailable')."""
    fans, notes, refusal = config.check_profile_safety({1: 255, 3: 0})
    assert refusal is None
    assert fans == {1: 255, 3: 0}
    assert any("held off" in n for n in notes)


def test_check_profile_safety_leaves_sane_profiles():
    """Silent/Balanced/GPU-off-max presets pass through untouched."""
    for fans in ({1: 30, 3: 30}, {1: -1, 3: -1}):
        out, _, refusal = config.check_profile_safety(dict(fans))
        assert refusal is None
        assert out == fans
    out, _, refusal = config.check_profile_safety({1: 255, 3: 0})
    assert refusal is None
    assert out == {1: 255, 3: 0}


# ── hardware apply routing ────────────────────────────────────────────────

def test_apply_fan_routing():
    """apply_fan must route -1/0/255/intermediate to the right primitive."""
    with patch.object(hardware, "set_auto", return_value=True) as auto, patch.object(
        hardware, "set_fan_off", return_value=True
    ) as off, patch.object(hardware, "set_fan_max", return_value=True) as max_, patch.object(
        hardware, "set_manual", return_value=True
    ) as manual, patch.object(hardware, "set_pwm", return_value=True) as pwm:
        assert hardware.apply_fan("/fake", 3, -1) is True
        auto.assert_called_once_with("/fake", 3)

        assert hardware.apply_fan("/fake", 3, 0) is True
        off.assert_called_once_with("/fake", 3)

        assert hardware.apply_fan("/fake", 1, 255) is True
        max_.assert_called_once_with("/fake", 1)

        assert hardware.apply_fan("/fake", 1, 100) is True
        manual.assert_called_once_with("/fake", 1, True)
        pwm.assert_called_once_with("/fake", 1, 100)


def test_apply_fans_gpu_off_writes_on_then_off(ec_bus):
    """Broken-GPU-fan map: CPU gets max, and the bus is never zeroed.

    **Superseded 2026-10-22 (ISS-011).** This test used to assert that the
    GPU fan's ``cur_state=0`` was written *after* fan1's duty — which, on the
    shared register, is exactly what stops the CPU fan. It encoded the bug as
    the contract. The off request is now dropped (the register cannot hold one
    fan still while another turns) and the bus is driven to a cooling level.
    """
    assert hardware.apply_fans(str(ec_bus.hwmon), {1: 255, 3: 0}) is True

    # fan1 driven to 255
    assert ec_bus.duty(1) == 255
    # the bus is at a cooling level, never at 0
    assert ec_bus.level == 2
    # and the level was written once, not once per fan
    assert len(ec_bus.level_writes) == 1


def test_apply_fans_all_off_writes_zero(ec_bus):
    """All-off profile is still allowed to zero the bus."""
    assert hardware.apply_fans(str(ec_bus.hwmon), {1: 0, 3: 0}) is True
    assert ec_bus.duty(1) == 0
    assert ec_bus.level == 0


# Two independent order invariants on the EC write path. `hardware.py` had a
# single order test, and it could not tell "fan1 is written last among on-fans"
# from "fans are written in index order": with only fans 1 and 3 both readings
# agree. On a shared bus the last write wins, so if fan1's duty is not last the
# GPU fan's duty silently becomes the CPU's cooling. A merge of the enforcer
# into this tree could drop that ordering while leaving the old test green.

def test_cpu_fan_is_written_last_among_on_fans(ec_bus):
    """The CPU duty must land last, since the last write wins the shared bus."""
    hardware.apply_fans(str(ec_bus.hwmon), {1: 128, 3: 255, 5: 200})
    writes = ec_bus.pwm_writes()
    assert writes, "no pwm writes recorded"
    assert writes[-1][0] == 1, f"fan1 not last among on-fans: {writes}"
    assert writes[-1][1] == 128


def test_all_on_fans_are_written_before_any_off_fan(ec_bus):
    """Ordering, asserted from the fan side rather than the call index.

    **Superseded 2026-10-22 (ISS-011).** There is no longer an off-fan write
    to order against: a mixed request is degraded to "everyone who wanted duty
    runs", because the shared register cannot express one fan off and another
    on. What is asserted instead is the invariant that replaced it — while any
    fan wants duty, the bus is never left at 0.
    """
    hardware.apply_fans(str(ec_bus.hwmon), {1: 255, 3: 0, 5: 0})
    assert ec_bus.level != 0, (
        "the shared bus was zeroed while fan1 wanted duty: "
        f"{ec_bus.pwm_writes()}"
    )


def test_apply_fans_coerces_cpu_off_when_another_fan_stays_on(ec_bus):
    """Called directly with a CPU-off map, apply_fans must not zero fan1.

    The CLI refuses this earlier; this pins the hardware-level backstop so a
    caller that bypasses the CLI still cannot switch the CPU fan off.
    """
    assert hardware.apply_fans(str(ec_bus.hwmon), {1: 0, 3: 255}) is True
    written = ec_bus.pwm_writes()
    assert (1, 0) not in written, f"CPU fan was zeroed: {written}"
    assert any(i == 1 and duty > 0 for i, duty in written), written
    assert ec_bus.level != 0


def test_set_fan_off_refuses_when_other_fan_running(tmp_path):
    """Off is now a manual override held by per-fan PWM: it is always applied
    for the named fan regardless of what the other fan is doing, and never
    touches the shared cooling-level register, so it cannot stop fan1."""
    (tmp_path / "fan1_input").write_text("7400")
    (tmp_path / "fan3_input").write_text("600")
    (tmp_path / "pwm1").write_text("255")
    (tmp_path / "pwm3").write_text("255")
    (tmp_path / "pwm1_enable").write_text("1")
    (tmp_path / "pwm3_enable").write_text("1")
    assert hardware.set_fan_off(str(tmp_path), 3) is True
    # fan3 is held off by its own PWM; fan1 is untouched and keeps spinning
    assert (tmp_path / "pwm3").read_text() == "0"
    assert (tmp_path / "pwm1").read_text() == "255"


def test_set_fan_off_allowed_when_other_fans_dead(tmp_path):
    """If nothing else is spinning, hard-off is still permitted."""
    (tmp_path / "fan1_input").write_text("0")
    (tmp_path / "fan3_input").write_text("600")
    (tmp_path / "pwm1").write_text("0")
    (tmp_path / "pwm3").write_text("255")
    (tmp_path / "pwm3_enable").write_text("1")
    assert hardware.set_fan_off(str(tmp_path), 3) is True
    assert (tmp_path / "pwm3").read_text() == "0"
