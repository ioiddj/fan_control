# Unified Surface Design — fan-control GUI + tray

## Goal
One process, one `SurfaceController`, one sampler, one lock. The tray icon and the
main window are two views of the same surface, not two clients.

## Current state
- `gui/app.py` — `FanControlGui` (Gtk.Application, main window, pages).
- `gui/tray.py` — `FanControlTray` (XApp.StatusIcon). Primary click spawns a
  separate `fan-control-gui` process via `GLib.spawn_async` (`_spawn_gui`).
- Both read `intent` + `hardware` through `surface.SurfaceController`, but each
  constructs its own instance, so sampling is duplicated and the tray's quick
  actions shell out to a child.

## Proposed change
1. Move tray ownership into `FanControlGui`:
   - In `FanControlGui.__init__`, after building the window, build the XApp
     status icon (guarded by `has_xapp()`; skip silently if unavailable, matching
     the existing `GuiUnavailableError` contract for the standalone tray).
   - Store a single `SurfaceController` on `self.surface` and pass it to both the
     window pages and the tray menu builder.
2. Tray menu → window actions:
   - "Open Fan Control…"  → `self.window.present()` (no spawn).
   - quick actions (`gpu_off_hold`, `gpu_on`, profile apply) → call
     `self.surface.apply_profile` / `set_state` directly, then `self.window.refresh()`.
3. Single instance:
   - Use `Gtk.Application` `application_id` already in app.py; register the tray
     as part of activation. Drop `APPLICATION_ID` from tray or alias it.
   - `acquire_lock()` in `surface.py` becomes the sole guard; remove the tray's
     separate lock path if any.
4. Entry points:
   - `python -m fan_control.gui.app` runs unified app (window + tray).
   - `python -m fan_control.gui.tray` becomes a thin shim that imports and runs
     `fan_control.gui.app:main` (kept for backwards compat with autostart entries).
   - Update `scripts/` and systemd/autostart units to launch the unified entry.
5. Tests:
   - `tests/test_gui_surface.py` already builds the widget tree headless under Xvfb.
     Add a case asserting the tray icon is constructed when `has_xapp()` is True
     (monkeypatched) and that quick actions mutate the *same* `SurfaceController`
     instance the window holds (identity check).
   - Keep Xvfb isolation: tray construction must not touch the real display.
6. Risks:
   - XApp.StatusIcon may not be available in all environments; keep the guard.
   - Autostart units that launch `fan-control-tray` must still work during
     transition → shim handles that.

## Migration order
1. Add `surface` instance to `FanControlGui`; refactor pages to accept it.
2. Move tray menu construction into app.py; delete spawn path.
3. Convert tray.py to shim; update scripts/autostart.
4. Run `./scripts/check.sh` (GUI tier under Xvfb) before commit.
