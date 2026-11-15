"""Magi Mint hard-box GTK CSS for Fan Control (void / orange / cyan)."""

from __future__ import annotations

from typing import Any

_CSS = """
/* ── base ─────────────────────────────────────────────────────────────── */
window, .background {
  background-color: #000000;
  color: #e0e0e0;
}

/* ── headerbar ────────────────────────────────────────────────────────── */
headerbar {
  background-color: #0a0a0a;
  color: #e0e0e0;
  border-bottom: 1px solid #ff9900;
  box-shadow: none;
  border-radius: 0;
  min-height: 36px;
}
headerbar button {
  border-radius: 0;
  border: 1px solid #ff9900;
  background-color: #000000;
  color: #e0e0e0;
  box-shadow: none;
  transition: none;
  min-height: 24px;
  padding: 2px 10px;
}
headerbar button:hover, headerbar button:focus {
  border-color: #00ffff;
  background-color: #1a1a1a;
  color: #ffffff;
  box-shadow: none;
}

/* ── buttons ──────────────────────────────────────────────────────────── */
button {
  border-radius: 0;
  border: 1px solid #ff9900;
  background-color: #000000;
  color: #e0e0e0;
  min-height: 28px;
  padding: 4px 10px;
  box-shadow: none;
  transition: none;
  outline-offset: 0;
}
button:hover, button:focus {
  border-color: #00ffff;
  background-color: #1a1a1a;
  color: #ffffff;
  box-shadow: none;
}
button:disabled {
  border-color: rgba(255, 153, 0, 0.25);
  background-color: #050505;
  color: #a08060;
}
button.suggested-action {
  border-radius: 0;
  border-color: #12C78F;
  color: #12C78F;
}
button.suggested-action:hover {
  background-color: #12C78F;
  color: #000000;
}
button.destructive-action {
  border-radius: 0;
  border-color: #FF577D;
  color: #FF577D;
}
button.destructive-action:hover {
  background-color: #FF577D;
  color: #000000;
}

/* ── entry / spinbutton ───────────────────────────────────────────────── */
entry, textview, spinbutton, combobox, combobox text {
  border-radius: 0;
  border: 1px solid #ff9900;
  background-color: #0a0a0a;
  color: #e0e0e0;
  box-shadow: none;
  caret-color: #00ffff;
}
entry:focus, textview:focus, spinbutton:focus {
  border-color: #00ffff;
  background-color: #1a1a1a;
}

/* ── frame ────────────────────────────────────────────────────────────── */
frame {
  border: 1px solid #ff9900;
  border-radius: 0;
  background-color: #0a0a0a;
}
frame > label {
  color: #a08060;
}

/* ── treeview ─────────────────────────────────────────────────────────── */
treeview {
  background-color: #0a0a0a;
  color: #e0e0e0;
  border-radius: 0;
}
treeview:selected {
  background-color: #ff9900;
  color: #000000;
}

/* ── scrolledwindow ───────────────────────────────────────────────────── */
scrolledwindow {
  border: 1px solid #ff9900;
  border-radius: 0;
}

/* ── stacksidebar ─────────────────────────────────────────────────────── */
stacksidebar {
  background-color: #0a0a0a;
  border-right: 1px solid #ff9900;
  min-width: 140px;
}
stacksidebar row {
  border-radius: 0;
  padding: 6px 8px;
  color: #e0e0e0;
}
stacksidebar row:selected {
  background-color: #ff9900;
  color: #000000;
  border: 1px solid #e0e0e0;
}
stacksidebar row:hover {
  background-color: #1a1a1a;
}

/* ── labels ───────────────────────────────────────────────────────────── */
label {
  color: #e0e0e0;
}
.dim-label {
  color: #a08060;
}

/* ── fan cards ────────────────────────────────────────────────────────── */
.fan-card {
  border: 1px solid #3A3943;
  background-color: #0a0a0a;
  padding: 8px;
}
.fan-card-active {
  border-color: #12C78F;
}
.fan-card-off {
  border-color: #FF577D;
}
.fan-card-manual {
  border-color: #6B50FF;
}
.fan-label {
  font-weight: bold;
  font-size: 14px;
}
.fan-rpm {
  font-family: monospace;
  font-size: 24px;
  font-weight: bold;
  color: #e0e0e0;
}
.fan-mode {
  font-family: monospace;
  font-size: 11px;
  font-weight: bold;
}
.fan-mode-auto { color: #12C78F; }
.fan-mode-manual { color: #6B50FF; }
.fan-mode-off { color: #FF577D; }

/* ── emergency ────────────────────────────────────────────────────────── */
.btn-emergency {
  background-color: #FF577D;
  color: #000000;
  font-weight: bold;
  border-color: #FF577D;
}
.btn-emergency:hover {
  background-color: #ff0000;
  color: #000000;
  border-color: #ff0000;
}

/* ── chart ────────────────────────────────────────────────────────────── */
.chart-area {
  background-color: #0a0a0a;
  border: 1px solid #3A3943;
}

/* ── heatmap ──────────────────────────────────────────────────────────── */
.heatmap-row {
  padding: 2px 4px;
}
.heatmap-label {
  font-size: 11px;
  color: #858392;
}
.heatmap-value {
  font-family: monospace;
  font-size: 12px;
  color: #e0e0e0;
}
.heatmap-group {
  font-weight: bold;
  color: #605F6B;
  padding-top: 6px;
}

/* ── help overlay ─────────────────────────────────────────────────────── */
.help-overlay {
  background-color: rgba(0, 0, 0, 0.92);
}
.help-key {
  font-family: monospace;
  font-size: 14px;
  font-weight: bold;
  color: #ff9900;
  min-width: 120px;
}
.help-desc {
  font-size: 13px;
  color: #e0e0e0;
}
.help-title {
  font-size: 18px;
  font-weight: bold;
  color: #00ffff;
}

/* ── keyframes ────────────────────────────────────────────────────────── */
@keyframes fc-pulse-danger {
  from { border-color: #FF577D; }
  50%  { border-color: #000000; }
  to   { border-color: #FF577D; }
}
@keyframes fc-pulse-success {
  from { border-color: #12C78F; }
  50%  { border-color: #0a0a0a; }
  to   { border-color: #12C78F; }
}
@keyframes fc-glow {
  from { border-color: #6B50FF; }
  50%  { border-color: #00ffff; }
  to   { border-color: #6B50FF; }
}
.temp-critical {
  animation: fc-pulse-danger 1.0s ease-in-out infinite;
}
.fan-active-glow {
  animation: fc-glow 2.0s ease-in-out infinite;
}
.fan-reduced, .temp-critical.fan-reduced, .fan-active-glow.fan-reduced {
  animation: none;
}
"""


def apply_magi_css(screen: Any | None = None) -> None:
    """Load Magi hard-box CSS onto the default Gdk screen (once per process)."""
    from fan_control.gui.runtime import ensure_gtk3

    Gtk, Gdk, _GLib, _Gio = ensure_gtk3()
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS.encode("utf-8"))
    target = screen if screen is not None else Gdk.Screen.get_default()
    if target is None:
        return
    Gtk.StyleContext.add_provider_for_screen(
        target,
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
    )
