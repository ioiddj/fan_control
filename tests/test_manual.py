"""The manual makes checkable claims. These keep it honest.

A manual that quotes a settle time or lists a shortcut is a contract with the
reader. If the code moves and the prose does not, the document becomes the most
confident and least reliable thing in the repo.
"""
from __future__ import annotations

from pathlib import Path

from fan_control import states, surface

MANUAL = Path(__file__).resolve().parent.parent / "docs" / "manual" / "index.md"


def manual_text() -> str:
    assert MANUAL.exists(), f"the Help button points at a missing file: {MANUAL}"
    return MANUAL.read_text()


def test_every_cpu_state_is_documented():
    text = manual_text()
    for state in surface.CPU_STATES:
        assert state.label in text, f"{state.label} is offered but not in the manual"


def test_every_shortcut_is_documented():
    text = manual_text()
    for key, action in surface.SurfaceController.SHORTCUTS.items():
        assert f"`{key}`" in text, f"shortcut {key} is bound but absent from the manual"
        head = action.split("(")[0].strip()
        assert head.split()[0].lower() in text.lower(), f"{action!r} not described"


def test_measured_bands_match_the_states_module():
    text = manual_text()
    for state in states.ALL_STATES:
        m = states.MEASURED[state]
        if m.rpm_low is None:
            continue
        assert str(m.rpm_low) in text, f"{state.label} measured low {m.rpm_low} not in manual"


def test_off_is_documented_as_a_floor_not_zero():
    """The single most misleading thing this panel could say."""
    text = manual_text().lower()
    assert "500" in text and "700" in text
    assert "never means 0" in text or "not 0" in text


def test_closing_does_not_stop_cooling_is_stated():
    text = manual_text().lower()
    assert "quit" in text and "does not stop" in text


def test_screenshots_referenced_actually_exist():
    text = manual_text()
    import re
    for ref in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text):
        assert (MANUAL.parent / ref).exists(), f"manual references missing image {ref}"


def test_help_target_points_at_this_file():
    assert surface.MANUAL_INDEX == MANUAL
