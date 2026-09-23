"""Automated tests for the Fan Control TUI.

Run with:
    .venv/bin/pytest tests/ -v
"""
from __future__ import annotations

import pytest
from textual.widgets import Static

from fan_control import hardware
from fan_control.app import FanControlApp
from fan_control.ui import FanDetail, FanPanel, HelpFooter, Sidebar, TempRow


# ── hardware tests ──────────────────────────────────────────────────────────

def test_discover_temperatures():
    """Verify temperature sensors are found even without dell_smm_hwmon."""
    state = hardware.discover()
    assert len(state.temperatures) > 0, f"Expected temperatures, got {state.temperatures}"
    for k, v in sorted(state.temperatures.items()):
        print(f"    {k}: {v}°C")


def test_discover_fans_without_module():
    """Without dell_smm_hwmon, fan list should be empty."""
    state = hardware.discover()
    if not state.module_loaded:
        assert len(state.fans) == 0


# ── UI rendering tests ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_app_starts_without_error():
    """The TUI app should mount and run without crashing."""
    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        assert app.is_running
        await pilot.pause()
        await pilot.pause()

        logo = app.query_one("#logo", Static)
        assert logo is not None

        status = app.query_one("#status-line", Static)
        assert status is not None

        sidebar = app.query_one("#sidebar", Sidebar)
        assert sidebar is not None

        help_footer = app.query_one("#help-footer", HelpFooter)
        assert help_footer is not None


@pytest.mark.asyncio
async def test_temperatures_rendered():
    """Temperature rows should be mounted after first refresh."""
    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        await pilot.pause()

        temp_rows = app.query(TempRow)
        count = len(list(temp_rows))
        print(f"  Rendered {count} temperature rows")
        assert count > 0, "Expected at least one TempRow widget"


@pytest.mark.asyncio
async def test_fans_panel_exists():
    """FanPanel widget should be present in the DOM."""
    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        panel = app.query_one("#fan-bars", FanPanel)
        assert panel is not None


@pytest.mark.asyncio
async def test_fan_detail_exists():
    """FanDetail widget should be present."""
    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        detail = app.query_one("#fan-detail", FanDetail)
        assert detail is not None


@pytest.mark.asyncio
async def test_sparkline_exists():
    """Sparkline widget should be present."""
    from textual.widgets import Sparkline

    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        spark = app.query_one("#sparkline-box", Sparkline)
        assert spark is not None


@pytest.mark.asyncio
async def test_chart_exists():
    """PlotextPlot chart widget should be present."""
    from textual_plotext import PlotextPlot

    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        chart = app.query_one("#fan-chart", PlotextPlot)
        assert chart is not None


@pytest.mark.asyncio
async def test_arrow_key_binding_exists():
    """Arrow key bindings for fan selection should be registered."""
    app = FanControlApp()
    bindings = {b.key: b for b in app.BINDINGS}
    assert "left" in bindings
    assert "right" in bindings
    assert "up" in bindings
    assert "down" in bindings


@pytest.mark.asyncio
async def test_fan_panel_navigation():
    """FanPanel selection should work regardless of fan availability."""
    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        panel = app.query_one("#fan-bars", FanPanel)
        indices = panel.fan_indices
        panel.select_next()
        panel.select_prev()
        if not indices:
            assert panel.get_selected() is None
        else:
            assert panel.get_selected() is not None
            assert panel.selected_index in indices


@pytest.mark.asyncio
async def test_status_line_shows_info():
    """Status line should display system info after refresh."""
    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        await pilot.pause()

        status = app.query_one("#status-line", Static)
        text = str(status.render())
        print(f"  Status text: {text[:120]}")
        assert any(
            kw in text for kw in ["sensor", "fan", "modprobe", "hwmon", "dell_smm"]
        ), f"Unexpected status: {text[:100]}"


@pytest.mark.asyncio
async def test_full_render_text():
    """Check the rendered plain text output for key content."""
    app = FanControlApp()
    async with app.run_test(size=(80, 30)) as pilot:
        await pilot.pause()
        await pilot.pause()

        output = app.export_screenshot()
        has_fan_ctrl = "FAN" in output or "fan" in output.lower()
        has_fans_label = "fans" in output.lower()
        has_footer = "quit" in output.lower() or "refresh" in output.lower()

        print(f"  Has FAN CTRL: {has_fan_ctrl}")
        print(f"  Has fans label: {has_fans_label}")
        print(f"  Has footer: {has_footer}")

        assert has_fan_ctrl, "Logo text not found in render"
        assert has_fans_label, "Fans section label not found"
        assert has_footer, "Footer keybindings not found"


@pytest.mark.asyncio
async def test_narrow_compact_hides_sidebar():
    """Narrow terminals should hide the sidebar (compact mode)."""
    app = FanControlApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        sidebar = app.query_one("#sidebar", Sidebar)
        assert sidebar.has_class("compact-hidden")
        header = app.query_one("#compact-header", Static)
        assert header.has_class("visible")


@pytest.mark.asyncio
async def test_wide_shows_sidebar():
    """Wide terminals should show the sidebar."""
    app = FanControlApp()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.pause()
        sidebar = app.query_one("#sidebar", Sidebar)
        assert not sidebar.has_class("compact-hidden")
        logo = app.query_one("#logo", Static)
        assert logo is not None
        # Logo lives under sidebar
        assert logo.parent is sidebar or sidebar in logo.ancestors
