"""GUI page widgets (dashboard, CPU/GPU, temperatures, profiles)."""

from __future__ import annotations

PAGE_IDS: tuple[str, ...] = (
    "dashboard",
    "cpugpu",
    "temps",
    "profiles",
)

PAGE_TITLES: dict[str, str] = {
    "dashboard": "Dashboard",
    "cpugpu": "CPU/GPU",
    "temps": "Temps",
    "profiles": "Profiles",
}

PAGE_ALIASES: dict[str, str] = {}


def resolve_page_id(page_id: str) -> str:
    resolved = PAGE_ALIASES.get(page_id, page_id)
    if resolved in PAGE_IDS:
        return resolved
    return "dashboard"


def page_choices() -> tuple[str, ...]:
    return PAGE_IDS + tuple(PAGE_ALIASES.keys())
