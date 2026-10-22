"""Tests for the repository-root resolver.

The packages live at ``packages/<member>/<import_name>/`` in a checkout, so
the repository root cannot be reached by counting parent directories: the
depth depends on where the package was installed. When it was counted
instead, the resolver returned the *member* directory, and the collector
wrote its datasets beside the source instead of into the repository's
``data/`` directory — silently, because the path it wrote to was a valid
directory.

These tests pin the two properties that matter: the root is the repository,
and the walk does not depend on how deep the package happens to sit.
"""
from __future__ import annotations

from pathlib import Path

from fan_control.paths import repo_root as fan_control_repo_root

REPO = Path(__file__).resolve().parents[3]


def test_repo_root_is_the_repository_not_the_member():
    """The root must carry the repository's markers, not the member's."""
    root = fan_control_repo_root()
    assert (root / "packages").is_dir(), "root is not a workspace root"
    assert (root / "pyproject.toml").is_file(), "root has no workspace manifest"
    assert (root / "scripts").is_dir(), "root has no scripts directory"


def test_repo_root_is_stable_from_any_depth():
    """Walking up from a deeper start point finds the same root."""
    deep = REPO / "packages" / "fan-control" / "fan_control" / "gui"
    assert fan_control_repo_root(deep) == REPO


def test_repo_root_walks_past_an_intervening_pyproject():
    """A member's own pyproject.toml must not be mistaken for the root.

    The member directory has a pyproject.toml too, so the resolver has to
    check for the ``packages`` directory as well, or it stops one level too
    low.
    """
    member = REPO / "packages" / "fan-control"
    assert (member / "pyproject.toml").is_file()
    assert fan_control_repo_root(member / "fan_control") == REPO


def test_data_collect_resolver_agrees():
    """Both members must resolve to the same root, or their data lands apart."""
    from data_collect.paths import repo_root as data_collect_repo_root

    assert data_collect_repo_root() == fan_control_repo_root() == REPO
