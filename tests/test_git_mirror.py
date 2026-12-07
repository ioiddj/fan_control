"""Tests for the legacy git-mirror script.

Historical note: this helper exported fossil history to a git mirror back when
Fossil was primary. Since the 2026-11-20 migration (CHG-025) git on `master` is
primary and fossil is rollback-only, so this script is **not** part of the normal
workflow — it is kept for rollback scenarios. Two properties matter and are
cheap to regress:

* It refuses to write a mirror inside the fossil checkout. A ``.git`` beside
  ``.fslckout`` is a dual-VCS tree, where history silently splits between the
  two depending on which tool ran last.
* The exported mirror is a real git repository with the full history, so
  ``git clone`` works for someone who has never heard of fossil.

These shell out to fossil/git and skip when either is unavailable, so the suite
still runs on a machine with only one of them.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "git-mirror.sh"

fossil = pytest.mark.skipif(shutil.which("fossil") is None, reason="fossil absent")
git = pytest.mark.skipif(shutil.which("git") is None, reason="git absent")
both = pytest.mark.skipif(
    shutil.which("fossil") is None or shutil.which("git") is None,
    reason="needs both fossil and git",
)


def test_script_exists_and_is_executable():
    assert SCRIPT.is_file(), "scripts/git-mirror.sh missing"
    assert SCRIPT.stat().st_mode & 0o111, "not executable"


def test_script_passes_bash_syntax():
    if shutil.which("bash") is None:
        pytest.skip("bash absent")
    r = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@both
def test_refuses_mirror_inside_the_checkout(tmp_path: Path):
    """The dual-VCS guard is the whole reason this script checks its output path."""
    inside = REPO / "mirror-should-be-refused"
    r = subprocess.run([str(SCRIPT), str(inside)], capture_output=True, text=True, timeout=60)
    assert r.returncode != 0, "script accepted an inside-the-checkout mirror"
    assert "dual" in (r.stdout + r.stderr).lower() or "split" in (r.stdout + r.stderr).lower()
    assert not inside.exists(), "refused run still created the directory"


@both
def test_exports_full_history_to_a_clonable_git_repo(tmp_path: Path):
    mirror = tmp_path / "mirror.git"
    r = subprocess.run([str(SCRIPT), str(mirror)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    assert (mirror / ".git").is_dir() or (mirror / ".git").is_file()

    head = subprocess.run(["git", "-C", str(mirror), "rev-parse", "HEAD"],
                          capture_output=True, text=True, timeout=30)
    assert head.returncode == 0, head.stderr
    assert head.stdout.strip(), "mirror has no HEAD"

    count = subprocess.run(["git", "-C", str(mirror), "rev-list", "--count", "HEAD"],
                           capture_output=True, text=True, timeout=30)
    n = int(count.stdout.strip())
    # fossil reports the total under `check-ins:` in `fossil info`. There is no
    # `fossil changes --count` (verified: it is an unrecognised option).
    info = subprocess.run(["fossil", "info"], cwd=REPO,
                          capture_output=True, text=True, timeout=30)
    line = next((ln for ln in info.stdout.splitlines() if ln.startswith("check-ins:")), "")
    expected = int(line.split(":", 1)[1].strip() or 0)
    assert expected > 0, "could not read fossil check-in count"
    assert n == expected, f"git mirror has {n} commits, fossil has {expected}"

    # The point of the exercise: a git-only user can clone it and find the code.
    cloned = tmp_path / "clone"
    c = subprocess.run(["git", "clone", "-q", str(mirror), str(cloned)],
                       capture_output=True, text=True, timeout=300)
    assert c.returncode == 0, c.stderr
    # The collector is a workspace member now; the mirror must carry the
    # member, not the old top-level directory.
    assert (cloned / "packages" / "data-collect" / "data_collect" / "runner.py").is_file(), \
        "cloned tree is missing the collector"
    assert (cloned / "packages" / "data-collect" / "CONSENT.md").is_file(), \
        "cloned tree is missing the consent disclosure"


@fossil
def test_script_reports_commit_count(tmp_path: Path):
    """The operator needs to see what was exported without opening git."""
    mirror = tmp_path / "m.git"
    if shutil.which("git") is None:
        pytest.skip("git absent")
    r = subprocess.run([str(SCRIPT), str(mirror)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    assert "commits" in r.stdout, r.stdout
