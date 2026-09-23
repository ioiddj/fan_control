"""CPU/GPU state page — frequency bars, turbo toggle, power cap."""

from __future__ import annotations

from typing import Any, Callable

from fan_control.gui.colors import BRAND_B, DANGER, FG, FG_FAINT, SUCCESS, WARN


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

    # Store refs
    page._fc_governor = gov_label
    page._fc_freq_bar = freq_bar
    page._fc_turbo_badge = turbo_badge
    page._fc_cap_label = cap_label
    page._fc_gpu_name = gpu_name
    page._fc_gpu_power_bar = gpu_power_bar
    page._fc_gpu_clock_bar = gpu_clock_bar

    return page


def update_cpugpu_page(page: Any, cpu: Any, gpu: Any) -> None:
    """Update the CPU/GPU page from hardware state objects."""
    # CPU
    page._fc_governor.set_text(cpu.governor or "—")

    if cpu.hw_max_freq_khz > 0:
        pct = cpu.cur_freq_khz / cpu.hw_max_freq_khz
        page._fc_freq_bar.set_fraction(min(1.0, pct))
        cur_mhz = cpu.cur_freq_khz // 1000
        hw_mhz = cpu.hw_max_freq_khz // 1000
        page._fc_freq_bar.set_text(f"{cur_mhz} / {hw_mhz} MHz")
    else:
        page._fc_freq_bar.set_fraction(0.0)
        page._fc_freq_bar.set_text("—")

    turbo_on = cpu.no_turbo == 0
    page._fc_turbo_badge.set_text("ON" if turbo_on else "OFF")
    page._fc_turbo_badge.set_markup(
        f'<span foreground="{"#12C78F" if turbo_on else "#FF577D"}">'
        f'{"TURBO ON" if turbo_on else "TURBO OFF"}</span>'
    )

    page._fc_cap_label.set_text(f"{cpu.max_perf_pct}%")

    # GPU
    if gpu.available:
        page._fc_gpu_name.set_text(gpu.name)
        if gpu.power_max_w > 0:
            pct = gpu.power_limit_w / gpu.power_max_w
            page._fc_gpu_power_bar.set_fraction(min(1.0, pct))
            page._fc_gpu_power_bar.set_text(f"{gpu.power_limit_w} / {gpu.power_max_w} W")
        else:
            page._fc_gpu_power_bar.set_fraction(0.0)
            page._fc_gpu_power_bar.set_text("—")

        if gpu.clock_max_mhz > 0:
            pct = gpu.clock_cur_mhz / gpu.clock_max_mhz
            page._fc_gpu_clock_bar.set_fraction(min(1.0, pct))
            page._fc_gpu_clock_bar.set_text(f"{gpu.clock_cur_mhz} / {gpu.clock_max_mhz} MHz")
        else:
            page._fc_gpu_clock_bar.set_fraction(0.0)
            page._fc_gpu_clock_bar.set_text("—")
    else:
        page._fc_gpu_name.set_markup(
            '<span foreground="#858392">GPU unavailable (nvidia-smi needs sudo)</span>'
        )
        page._fc_gpu_power_bar.set_fraction(0.0)
        page._fc_gpu_power_bar.set_text("—")
        page._fc_gpu_clock_bar.set_fraction(0.0)
        page._fc_gpu_clock_bar.set_text("—")


def _require_gtk() -> tuple[Any, Any]:
    from fan_control.gui import require_gtk
    return require_gtk()
