"""CPU/GPU state page — frequency bars, turbo toggle, power cap, control surfaces."""

from __future__ import annotations

from typing import Any, Callable


def build_cpugpu_page(on_action: Callable[[str, int], None] | None = None) -> Any:
    gi, Gtk = _require_gtk()

    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    page.set_border_width(12)

    # ── CPU section ──────────────────────────────────────────────────────
    cpu_frame = Gtk.Frame(label=" CPU ")
    cpu_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    cpu_box.set_border_width(8)
    cpu_frame.add(cpu_box)
    page.pack_start(cpu_frame, False, False, 0)

    # Governor row
    gov_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    gov_row.pack_start(Gtk.Label(label="Governor:", xalign=0), False, False, 0)
    gov_label = Gtk.Label(label="—", xalign=0)
    gov_label.set_name("cpu-governor")
    gov_row.pack_start(gov_label, False, False, 0)
    cpu_box.pack_start(gov_row, False, False, 0)

    # Frequency bar
    freq_label = Gtk.Label(label="Frequency:", xalign=0)
    cpu_box.pack_start(freq_label, False, False, 0)
    freq_bar_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    freq_bar = Gtk.ProgressBar()
    freq_bar.set_show_text(True)
    freq_bar.set_name("cpu-freq-bar")
    freq_bar_box.pack_start(freq_bar, True, True, 0)
    cpu_box.pack_start(freq_bar_box, False, False, 0)

    # Turbo toggle
    turbo_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    turbo_label = Gtk.Label(label="Turbo:", xalign=0)
    turbo_row.pack_start(turbo_label, False, False, 0)
    turbo_badge = Gtk.Label(label="—")
    turbo_badge.set_name("cpu-turbo-badge")
    turbo_row.pack_start(turbo_badge, False, False, 0)
    if on_action:
        btn_turbo = Gtk.Button(label="Toggle")
        btn_turbo.connect("clicked", lambda *_: on_action("toggle_turbo", 0))
        turbo_row.pack_start(btn_turbo, False, False, 0)
    cpu_box.pack_start(turbo_row, False, False, 0)

    # Performance cap
    cap_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    cap_row.pack_start(Gtk.Label(label="Max perf %:", xalign=0), False, False, 0)
    cap_label = Gtk.Label(label="—")
    cap_label.set_name("cpu-cap-label")
    cap_row.pack_start(cap_label, False, False, 0)
    if on_action:
        btn_cool = Gtk.Button(label="Cool (50%)")
        btn_cool.connect("clicked", lambda *_: on_action("cpu_cool", 0))
        cap_row.pack_start(btn_cool, False, False, 0)
        btn_full = Gtk.Button(label="Full (100%)")
        btn_full.get_style_context().add_class("suggested-action")
        btn_full.connect("clicked", lambda *_: on_action("cpu_full", 0))
        cap_row.pack_start(btn_full, False, False, 0)
    cpu_box.pack_start(cap_row, False, False, 0)

    # ── GPU section ──────────────────────────────────────────────────────
    gpu_frame = Gtk.Frame(label=" GPU ")
    gpu_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    gpu_box.set_border_width(8)
    gpu_frame.add(gpu_box)
    page.pack_start(gpu_frame, False, False, 0)

    gpu_name = Gtk.Label(label="—", xalign=0)
    gpu_name.set_name("gpu-name")
    gpu_box.pack_start(gpu_name, False, False, 0)

    gpu_power_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    gpu_power_row.pack_start(Gtk.Label(label="Power:", xalign=0), False, False, 0)
    gpu_power_bar = Gtk.ProgressBar()
    gpu_power_bar.set_show_text(True)
    gpu_power_bar.set_name("gpu-power-bar")
    gpu_power_row.pack_start(gpu_power_bar, True, True, 0)
    gpu_box.pack_start(gpu_power_row, False, False, 0)

    gpu_clock_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    gpu_clock_row.pack_start(Gtk.Label(label="Clock:", xalign=0), False, False, 0)
    gpu_clock_bar = Gtk.ProgressBar()
    gpu_clock_bar.set_show_text(True)
    gpu_clock_bar.set_name("gpu-clock-bar")
    gpu_clock_row.pack_start(gpu_clock_bar, True, True, 0)
    gpu_box.pack_start(gpu_clock_row, False, False, 0)

    # ── Control surfaces ─────────────────────────────────────────────────
    # One row per writer/probe of clock or thermal state. Values are sampled
    # by clock_surfaces.read_surfaces(); the GUI never writes sysfs itself.
    surfaces_frame = Gtk.Frame(label=" Clock & thermal control surfaces ")
    surfaces_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    surfaces_box.set_border_width(8)
    surfaces_frame.add(surfaces_box)
    page.pack_start(surfaces_frame, False, False, 0)

    header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    header_label = Gtk.Label(
        label="Current vs baseline — who owns each clock/thermal knob:", xalign=0
    )
    header_label.get_style_context().add_class("dim-label")
    header.pack_start(header_label, True, True, 0)
    if on_action:
        btn_restore = Gtk.Button(label="Restore all to baseline")
        btn_restore.connect("clicked", lambda *_: on_action("clocks_restore_all", 0))
        header.pack_start(btn_restore, False, False, 0)
        btn_undo = Gtk.Button(label="Undo last change")
        btn_undo.connect("clicked", lambda *_: on_action("clocks_undo", 0))
        header.pack_start(btn_undo, False, False, 0)
    surfaces_box.pack_start(header, False, False, 0)

    rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    surfaces_box.pack_start(rows_box, False, False, 0)

    note = Gtk.Label(
        label="Writing needs elevation via the clock-surfaces helper. "
              "Telemetry rows are read-only.",
        xalign=0,
    )
    note.get_style_context().add_class("dim-label")
    surfaces_box.pack_start(note, False, False, 0)

    # Store refs
    page._fc_governor = gov_label
    page._fc_freq_bar = freq_bar
    page._fc_turbo_badge = turbo_badge
    page._fc_cap_label = cap_label
    page._fc_gpu_name = gpu_name
    page._fc_gpu_power_bar = gpu_power_bar
    page._fc_gpu_clock_bar = gpu_clock_bar
    page._fc_surfaces_rows = {}
    page._fc_surfaces_rows_box = rows_box
    page._fc_action = on_action

    return page


def _surface_row(Gtk: Any, surface: Any, on_action: Callable[[str, int], None] | None) -> Any:
    """Build one control-surface row once; update_cpugpu_page updates its text."""
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    name = Gtk.Label(label=surface.label, xalign=0, width_request=150)
    name.set_name(f"surface-name-{surface.key}")
    current = Gtk.Label(label="—", xalign=0, width_request=110)
    current.set_name(f"surface-current-{surface.key}")
    baseline = Gtk.Label(label="—", xalign=0, width_request=90)
    baseline.set_name(f"surface-baseline-{surface.key}")
    owner = Gtk.Label(label=surface.owner, xalign=0)
    owner.get_style_context().add_class("dim-label")
    owner.set_name(f"surface-owner-{surface.key}")
    row.pack_start(name, False, False, 0)
    row.pack_start(current, False, False, 0)
    row.pack_start(baseline, False, False, 0)
    row.pack_start(owner, True, True, 0)
    row._fc_current = current
    row._fc_baseline = baseline

    if surface.writable and surface.safe and on_action:
        btn = Gtk.Button(label="Restore")
        btn.set_no_show_all(True)
        btn.connect("clicked", lambda *_: on_action("clocks_restore", surface.key))
        row.pack_start(btn, False, False, 0)
        row._fc_restore_btn = btn
    return row


def _set_text_if_changed(widget: Any, attr: str, value: str) -> None:
    if getattr(widget, attr, None) == value:
        return
    widget.set_text(value)
    setattr(widget, attr, value)


def _set_markup_if_changed(widget: Any, attr: str, value: str) -> None:
    if getattr(widget, attr, None) == value:
        return
    widget.set_markup(value)
    setattr(widget, attr, value)


def _set_fraction_if_changed(widget: Any, attr: str, value: float) -> None:
    if getattr(widget, attr, None) == value:
        return
    widget.set_fraction(value)
    setattr(widget, attr, value)


def _set_label(widget: Any, text: str, markup: str | None = None) -> None:
    render = ("markup", markup) if markup is not None else ("text", text)
    if getattr(widget, "_last_render", None) == render:
        return
    if markup is not None:
        widget.set_markup(markup)
    else:
        widget.set_text(text)
    widget._last_render = render


def update_cpugpu_page(page: Any, cpu: Any, gpu: Any, surfaces: Any = None) -> None:
    """Update the CPU/GPU page from hardware state objects and surface snapshot."""
    # CPU
    _set_text_if_changed(page._fc_governor, "_last_text", cpu.governor or "—")

    if cpu.hw_max_freq_khz > 0:
        pct = min(1.0, cpu.cur_freq_khz / cpu.hw_max_freq_khz)
        cur_mhz = cpu.cur_freq_khz // 1000
        hw_mhz = cpu.hw_max_freq_khz // 1000
        freq_text = f"{cur_mhz} / {hw_mhz} MHz"
    else:
        pct = 0.0
        freq_text = "—"
    _set_fraction_if_changed(page._fc_freq_bar, "_last_frac", pct)
    _set_text_if_changed(page._fc_freq_bar, "_last_text", freq_text)

    turbo_on = cpu.no_turbo == 0
    turbo_markup = (
        f'<span foreground="{"#12C78F" if turbo_on else "#FF577D"}">'
        f'{"TURBO ON" if turbo_on else "TURBO OFF"}</span>'
    )
    _set_label(page._fc_turbo_badge, "ON" if turbo_on else "OFF", turbo_markup)

    _set_text_if_changed(page._fc_cap_label, "_last_text", f"{cpu.max_perf_pct}%")

    # GPU
    if gpu.available:
        _set_label(page._fc_gpu_name, gpu.name, None)
        if gpu.power_max_w > 0:
            pct = min(1.0, gpu.power_limit_w / gpu.power_max_w)
            power_text = f"{gpu.power_limit_w} / {gpu.power_max_w} W"
        else:
            pct = 0.0
            power_text = "—"
        _set_fraction_if_changed(page._fc_gpu_power_bar, "_last_frac", pct)
        _set_text_if_changed(page._fc_gpu_power_bar, "_last_text", power_text)

        if gpu.clock_max_mhz > 0:
            pct = min(1.0, gpu.clock_cur_mhz / gpu.clock_max_mhz)
            clock_text = f"{gpu.clock_cur_mhz} / {gpu.clock_max_mhz} MHz"
        else:
            pct = 0.0
            clock_text = "—"
        _set_fraction_if_changed(page._fc_gpu_clock_bar, "_last_frac", pct)
        _set_text_if_changed(page._fc_gpu_clock_bar, "_last_text", clock_text)
    else:
        unavailable_markup = '<span foreground="#858392">GPU unavailable (nvidia-smi needs sudo)</span>'
        _set_label(page._fc_gpu_name, "GPU unavailable", unavailable_markup)
        _set_fraction_if_changed(page._fc_gpu_power_bar, "_last_frac", 0.0)
        _set_text_if_changed(page._fc_gpu_power_bar, "_last_text", "—")
        _set_fraction_if_changed(page._fc_gpu_clock_bar, "_last_frac", 0.0)
        _set_text_if_changed(page._fc_gpu_clock_bar, "_last_text", "—")

    # Control surfaces: build rows once, then refresh their text in place.
    if surfaces is None:
        return
    _, Gtk = _require_gtk()
    rows_box = page._fc_surfaces_rows_box
    for surface in surfaces:
        row = page._fc_surfaces_rows.get(surface.key)
        if row is None:
            row = _surface_row(Gtk, surface, getattr(page, "_fc_action", None))
            rows_box.pack_start(row, False, False, 0)
            row.show_all()
            page._fc_surfaces_rows[surface.key] = row
        current_text = str(surface.current)
        baseline_text = str(surface.baseline)
        if surface.tweaked:
            current_markup = f'<span foreground="#FFB454" weight="bold">{current_text}</span>'
        else:
            current_markup = None
        _set_label(row._fc_current, current_text, current_markup)
        _set_text_if_changed(row._fc_baseline, "_last_text", baseline_text)
        restore_btn = getattr(row, "_fc_restore_btn", None)
        if restore_btn is not None:
            visible = bool(surface.tweaked)
            if getattr(restore_btn, "_last_visible", None) != visible:
                restore_btn.set_visible(visible)
                restore_btn._last_visible = visible


def _require_gtk() -> tuple[Any, Any]:
    from fan_control.gui import require_gtk
    return require_gtk()
