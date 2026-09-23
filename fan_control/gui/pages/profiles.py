"""Profiles page — list, load, save, delete fan profiles."""

from __future__ import annotations

from typing import Any, Callable

from fan_control import config


def build_profiles_page(on_action: Callable[[str, int, str], None] | None = None) -> Any:
    gi, Gtk = _require_gtk()

    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    page.set_border_width(8)

    # Header
    header_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    header_row.pack_start(
        Gtk.Label(label="Profiles", xalign=0, margin_top=4),
        False, False, 0,
    )
    header_row.pack_start(Gtk.Label(), True, True, 0)  # spacer
    btn_save = Gtk.Button(label="Save Current")
    btn_save.get_style_context().add_class("suggested-action")
    header_row.pack_start(btn_save, False, False, 0)
    page.pack_start(header_row, False, False, 0)

    # Profile list (scrolled)
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    profile_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    scroll.add(profile_box)
    page.pack_start(scroll, True, True, 0)

    # Populate
    _populate_profiles(profile_box, on_action)

    page._fc_profile_box = profile_box
    page._fc_on_action = on_action
    return page


def _populate_profiles(container: Any, on_action: Callable | None) -> None:
    gi, Gtk = _require_gtk()

    # Clear existing
    for child in container.get_children():
        container.remove(child)

    profiles = config.list_profiles()
    for profile in profiles:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_border_width(4)

        # Name + description
        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        name_lbl = Gtk.Label(label=profile.name, xalign=0)
        safe_name = profile.name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        name_lbl.set_markup(
            f'<span font="sans 12" weight="bold" foreground="#e0e0e0">'
            f'{safe_name}</span>'
        )
        info_box.pack_start(name_lbl, False, False, 0)

        if profile.description:
            desc_lbl = Gtk.Label(label=profile.description, xalign=0)
            desc_lbl.set_markup(
                f'<span font="sans 10" foreground="#858392">'
                f'{profile.description}</span>'
            )
            info_box.pack_start(desc_lbl, False, False, 0)

        # Fan settings summary
        fan_parts = []
        for fi, pv in sorted(profile.fans.items()):
            if pv < 0:
                fan_parts.append(f"fan{fi}: auto")
            else:
                fan_parts.append(f"fan{fi}: {pv*100//255}%")
        if fan_parts:
            fans_lbl = Gtk.Label(label=" · ".join(fan_parts), xalign=0)
            fans_lbl.set_markup(
                f'<span font="monospace 10" foreground="#6B50FF">'
                f'{" · ".join(fan_parts)}</span>'
            )
            info_box.pack_start(fans_lbl, False, False, 0)

        row.pack_start(info_box, True, True, 0)

        # Load button
        btn_load = Gtk.Button(label="Load")
        btn_load.set_size_request(60, -1)
        if on_action:
            btn_load.connect(
                "clicked",
                lambda _b, name=profile.name: on_action("load_profile", 0, name),
            )
        row.pack_start(btn_load, False, False, 0)

        # Delete button (only for user profiles)
        if not profile.builtin:
            btn_del = Gtk.Button(label="×")
            btn_del.set_size_request(30, -1)
            btn_del.get_style_context().add_class("destructive-action")
            if on_action:
                btn_del.connect(
                    "clicked",
                    lambda _b, name=profile.name: on_action("delete_profile", 0, name),
                )
            row.pack_start(btn_del, False, False, 0)

        # Builtin badge
        if profile.builtin:
            badge = Gtk.Label(label="builtin")
            badge.set_markup(
                '<span font="monospace 9" foreground="#605F6B">builtin</span>'
            )
            row.pack_start(badge, False, False, 0)

        container.pack_start(row, False, False, 0)

    container.show_all()


def refresh_profiles(page: Any) -> None:
    _populate_profiles(page._fc_profile_box, page._fc_on_action)


def _require_gtk() -> tuple[Any, Any]:
    from fan_control.gui import require_gtk
    return require_gtk()
