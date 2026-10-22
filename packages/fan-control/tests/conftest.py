"""Shared fixtures.

Two things this file exists to guarantee:

1. **No test ever touches the live session.** GUI tests run against a private
   Xvfb display, never `DISPLAY` from the environment, so a test run cannot
   collide with the desktop, with another agent driving a GUI, or with the
   operator. If Xvfb is missing the GUI tests skip with a reason rather than
   silently falling back to the real display - that fallback is exactly the
   bug this fixture prevents.

2. **No test ever touches the real hardware or the real fan intent.** Every
   fixture that can write, points at a temporary intent file and a temporary
   lock, and injects a fake sampler. Fan control writes to a real EC; a test
   that reached it would be changing the cooling of the machine it runs on.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

#: Keep the real session's display out of reach even if something leaks.
_REAL_DISPLAY = os.environ.pop("DISPLAY", None)

XVFB = shutil.which("Xvfb")


def _free_display(start: int = 90, stop: int = 130) -> int:
    """First display number with nothing listening on it.

    Starts well above 0 so a stray :0 can never be selected.
    """
    for n in range(start, stop):
        if not Path(f"/tmp/.X11-unix/X{n}").exists():
            return n
    raise RuntimeError("no free X display number for Xvfb")


def _display_ready(number: int, timeout: float = 10.0) -> bool:
    """Poll the abstract socket rather than sleeping a fixed amount."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if Path(f"/tmp/.X11-unix/X{number}").exists():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture(scope="session")
def xvfb():
    """A private X display for the whole test session.

    Yields the display number as a string, e.g. "91". Skips the tests that need
    it if Xvfb is not installed, so the headless suite still runs anywhere.
    """
    if XVFB is None:
        pytest.skip("Xvfb not installed; GUI tests need a private display")

    number = _free_display()
    proc = subprocess.Popen(
        [XVFB, f":{number}", "-screen", "0", "1280x1024x24", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        if not _display_ready(number):
            proc.terminate()
            pytest.fail(f"Xvfb did not come up on :{number}")
        yield f":{number}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            proc.kill()
        if _REAL_DISPLAY:
            os.environ["DISPLAY"] = _REAL_DISPLAY


@pytest.fixture
def ec_bus(tmp_path, monkeypatch):
    """A fake EC: a shared cooling register plus per-fan pwm registers, on disk.

    Both per-fan cooling views resolve to the *same* directory, so a write
    through either view moves both fans — which is the hardware truth on m15
    R2 (ISS-010). The register is a real file, so a test asserts on the bytes
    the write path actually produced rather than on which mock was called.
    """
    from fan_control import ec, hardware

    hwmon = tmp_path / "hwmon"
    hwmon.mkdir()
    for idx in (1, 3, 5):
        (hwmon / f"fan{idx}_input").write_text("0\n")
        (hwmon / f"pwm{idx}").write_text("0\n")
        (hwmon / f"pwm{idx}_enable").write_text("2\n")
    cooling = tmp_path / "cooling_device23"
    cooling.mkdir()
    (cooling / "cur_state").write_text("0\n")

    monkeypatch.setattr(ec, "find_cooling_device", lambda idx: cooling)
    monkeypatch.setattr(hardware, "find_cooling_device", lambda idx: cooling)

    writes: list[tuple[str, int]] = []
    real_write = ec.write_int

    def recording_write(path: Path, value: int) -> bool:
        writes.append((path.name, value))
        return real_write(path, value)

    monkeypatch.setattr(ec, "write_int", recording_write)

    class Bus:
        def __init__(self) -> None:
            self.hwmon = hwmon
            self.cooling = cooling
            self.writes = writes

        @property
        def level(self) -> int:
            return int((cooling / "cur_state").read_text().strip())

        @property
        def level_writes(self) -> list[int]:
            return [v for name, v in writes if name == "cur_state"]

        def duty(self, index: int) -> int:
            return int((hwmon / f"pwm{index}").read_text().strip())

        def mode(self, index: int) -> int:
            return int((hwmon / f"pwm{index}_enable").read_text().strip())

        def pwm_writes(self) -> list[tuple[int, int]]:
            """(fan, duty) for every pwm write, in order.

            The ``pwmN_enable`` files are modes, not duties, and are excluded.
            """
            out: list[tuple[int, int]] = []
            for name, value in writes:
                if name.startswith("pwm") and "_enable" not in name and name[3].isdigit():
                    out.append((int(name[3]), value))
            return out

    return Bus()


@pytest.fixture
def gui(xvfb, tmp_path):
    """A built SurfaceApp on the private display, with nothing real attached.

    Yields the app; tears down the timer and lock afterwards. The controller is
    given a temp intent path and a fake sampler, so a test can drive the whole
    widget tree without any of it reaching the EC.
    """
    os.environ["DISPLAY"] = xvfb
    from fan_control import hardware
    from fan_control import surface as surface_core
    from fan_control.gui.surface import SurfaceApp

    def fake_state():
        st = hardware.SystemState(
            hwmon_path="/sys/class/hwmon/hwmonX",
            module_loaded=True,
            temperatures={"coretemp/Package id 0": 70.0, "dell_smm/GPU": 55.0},
        )
        st.fans.append(hardware.FanState(index=1, label="Processor Fan",
                                         rpm=7200, pwm=0, pwm_enable=1))
        st.fans.append(hardware.FanState(index=3, label="Video Fan",
                                         rpm=700, pwm=0, pwm_enable=1))
        return st

    # tmp_path is per-test, so parallel runs cannot share an intent file.
    tmp = tmp_path
    (tmp / "desired.json").write_text(
        '{"version": 2, "fans": {'
        '"1": {"pwm": 255, "off": false, "auto": false},'
        '"3": {"pwm": 0, "off": true, "auto": false}}}'
    )

    ctl = surface_core.SurfaceController(
        sampler=fake_state,
        clock=lambda: 1000.0,
        intent_path=tmp / "desired.json",
    )
    # Never shell out to systemctl from a test.
    surface_core._enforcer_state = lambda: {"active": "active"}

    app = SurfaceApp(controller=ctl, lock_path=tmp / "surface.lock")
    assert app.build(show_panel=False), "SurfaceApp.build() failed under Xvfb"
    try:
        yield app
    finally:
        app.shutdown()


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "gui: needs a private Xvfb display (never the live session)"
    )


def pytest_report_header(config):
    return f"live DISPLAY withheld from tests (was {_REAL_DISPLAY or 'unset'})"
