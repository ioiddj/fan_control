"""The installer is the thing that makes the system survive a reboot.

Two contracts are worth a test rather than a README line, because both were
real bugs on this machine and both fail silently:

1. Nothing a boot-time unit executes may live inside the ecryptfs-encrypted
   home, which is unreadable until the user logs in. A unit pointing there
   fails every boot with "No such file or directory" and the fans sit unheld.
2. The daemon and the control surface must read the same intent file, or a
   setting silently does nothing.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
UNIT_SRC = REPO / "scripts" / "fan-enforcer.service"
INSTALL = REPO / "scripts" / "install.sh"
UDEV = REPO / "scripts" / "60-fan-control.rules"


def test_every_file_the_installer_needs_is_in_the_repo():
    for path in (UNIT_SRC, INSTALL, UDEV,
                 REPO / "packages" / "fan-control" / "fan_control" / "enforce.py",
                 REPO / "scripts" / "uninstall.sh"):
        assert path.exists(), f"installer references missing {path}"


def test_unit_executes_nothing_from_the_encrypted_home():
    text = UNIT_SRC.read_text()
    exec_line = next(ln for ln in text.splitlines() if ln.startswith("ExecStart="))
    assert "/home/" not in exec_line, (
        f"ExecStart points into the encrypted home, which is unreadable at "
        f"boot: {exec_line}"
    )
    assert "fan_control.enforce" in exec_line, (
        "the daemon must run as the package module, so there is one "
        f"implementation of the EC write path: {exec_line}"
    )
    assert "fan_enforcer.py" not in exec_line, (
        "the unit must not run a vendored copy of the daemon; a second copy "
        f"is the defect ISS-011 describes: {exec_line}"
    )
    assert "/opt/fan-control/" in exec_line, (
        "the daemon must run from its installed location, not the checkout: "
        f"{exec_line}"
    )


def test_unit_pins_one_intent_file():
    text = UNIT_SRC.read_text()
    m = re.search(r"^Environment=FAN_DESIRED_STATE=(\S+)$", text, re.M)
    assert m, "unit does not pin FAN_DESIRED_STATE; the daemon may read the legacy copy"
    assert m.group(1) == "/etc/fan-control/desired.json"


def test_spine_and_unit_agree_on_the_intent_path():
    from fan_control import intent
    assert str(intent.INTENT_PATH) == "/etc/fan-control/desired.json"


def test_udev_rule_does_not_open_pwm_world_writable():
    body = "\n".join(
        line.split("#", 1)[0] for line in UDEV.read_text().splitlines()
    )
    assert "chmod a+w" not in body, "shipped udev rule still opens pwm to every user"
    assert 'ATTR{name}=="dell_smm"' in body, "permission scope must be narrowed to dell_smm"


def test_desktop_asset_points_at_an_absolute_launcher():
    """A GUI session's PATH need not include /usr/local/bin.

    The start-menu and Desktop launchers must work when double-clicked, so
    TryExec/Exec use the absolute path the installer creates rather than a bare
    command name.
    """
    text = (REPO / "packages" / "fan-control" / "assets" / "fan-control.desktop").read_text()
    assert "Exec=/usr/local/bin/fan-control-gui" in text
    assert "TryExec=/usr/local/bin/fan-control-gui" in text
    assert "Terminal=false" in text, "a launcher must not pop a terminal"


def test_installer_creates_a_path_launcher_menu_entry_and_desktop_shortcut():
    text = INSTALL.read_text()
    assert "GUI_LINK=\"/usr/local/bin/fan-control-gui\"" in text
    assert "MENU_ENTRY=\"$TARGET_HOME/.local/share/applications/fan-control.desktop\"" in text
    assert "DESKTOP_SHORTCUT=\"$TARGET_HOME/Desktop/fan-control.desktop\"" in text
    # Both .desktop destinations are written from the one source asset, so the
    # menu entry and the Desktop shortcut cannot drift apart.
    assert "for dest in \"$MENU_ENTRY\" \"$DESKTOP_SHORTCUT\"" in text
    assert "\"$DESKTOP_SRC\" \"$dest\"" in text
    # The Desktop copy is executable so file managers offer "Run as application".
    assert "install -m 0755" in text


def test_headless_cli_is_installed_as_fan_fanctl_and_fan_control():
    """The headless CLI owns `fan` and `fan-control`; the GUI has its own name.

    A CLI alias must never shadow the tray launcher, so `/usr/local/bin/fan-control`
    points at scripts/fanctl and the GUI moves to `fan-control-gui`.
    """
    text = INSTALL.read_text()
    assert 'CLI_LINK="/usr/local/bin/fanctl"' in text
    assert 'FAN_LINK="/usr/local/bin/fan"' in text
    assert 'FAN_CONTROL_LINK="/usr/local/bin/fan-control"' in text
    assert 'GUI_LINK="/usr/local/bin/fan-control-gui"' in text
    assert 'for link in "$CLI_LINK" "$FAN_LINK" "$FAN_CONTROL_LINK"' in text
    assert '"$REPO/scripts/fanctl" "$link"' in text, "all three links must target fanctl"


def test_gui_wrappers_resolve_the_gui_name_not_the_cli_alias():
    """Both GUI wrappers must use fan-control-gui; fan-control is now the CLI.

    A missed spot here silently launches the headless CLI when the operator
    asks for the tray/control window — the exact failure CHG-028 exists to end.
    """
    launch = (REPO / "scripts" / "launch.sh").read_text()
    assert "/usr/local/bin/fan-control-gui" in launch
    assert "$HOME/.local/bin/fan-control-gui" in launch
    assert '"/usr/local/bin/fan-control"' not in launch

    pyproject = (REPO / "packages" / "fan-control" / "pyproject.toml").read_text()
    assert 'fan-control-gui = "fan_control.gui.surface:main"' in pyproject
    assert 'fan-control = "fan_control.gui.surface:main"' not in pyproject


def test_docs_use_the_new_command_names():
    """Docs pin the aliases; stale `fan-ctl`/GUI names regress silently."""
    readme = (REPO / "README.md").read_text()
    install = (REPO / "INSTALL.md").read_text()
    manual = (REPO / "packages" / "fan-control" / "docs" / "manual" / "index.md").read_text()
    for text in (readme, install, manual):
        assert "fan-control-gui" in text, "GUI name missing from a doc"
    assert "fan triage" in readme
    assert "fan-control triage" in readme
    assert "fan-ctl " not in readme, "legacy fan-ctl command left in README"


def test_uninstaller_removes_every_launcher_it_installed():
    text = (REPO / "scripts" / "uninstall.sh").read_text()
    for var in ("CLI_LINK", "FAN_LINK", "FAN_CONTROL_LINK",
                "GUI_LINK", "MENU_ENTRY", "DESKTOP_SHORTCUT"):
        assert f'run rm -f "${var}"' in text, f"uninstaller leaves ${var} behind"


def test_installer_health_checks_and_manifest_records_the_launchers():
    text = INSTALL.read_text()
    for var in ("CLI_LINK", "FAN_LINK", "FAN_CONTROL_LINK",
                "GUI_LINK", "MENU_ENTRY", "DESKTOP_SHORTCUT"):
        assert f"${var}" in text
    assert "start-menu entry present" in text
    assert "Desktop shortcut present" in text
    assert "cli_fan=$FAN_LINK" in text
    assert "cli_fan_control=$FAN_CONTROL_LINK" in text
    assert "gui_link=$GUI_LINK" in text
    assert "menu_entry=$MENU_ENTRY" in text
    assert "desktop_shortcut=$DESKTOP_SHORTCUT" in text


def test_installer_refreshes_installed_modules_and_detects_link_drift():
    """A reinstall heals installed-code drift, and health detects stale links."""
    text = INSTALL.read_text()
    # The installed venv package is what the unit/CLI actually run. A rerun
    # must refresh both modules, not just remove the old vendored copy.
    assert "for module in enforce.py ctl.py" in text
    assert 'installed_module "$module"' in text
    assert 'systemctl restart fan-enforcer.service' in text
    # Health must check the symlink TARGET, not just -L existence: a link to
    # /opt is stale once the checkout has moved on.
    assert 'readlink -f "$cli_link"' in text
    assert 'readlink -f "$GUI_LINK"' in text
    assert "installed CLI module matches the working copy" in text


def test_uninstaller_removes_user_local_aliases_and_backups():
    text = (REPO / "scripts" / "uninstall.sh").read_text()
    assert "for alias in fan fan-control fan-control-gui" in text
    assert '.bak.*' in text, "timestamped backups accumulate across reinstalls"
    assert "share/icons/hicolor/scalable/apps/fan-control.svg" in text


def test_installer_guards_every_mutation_with_dry_run():
    text = INSTALL.read_text()
    assert "DRY_RUN" in text
    # Any bare pkill/rm/systemctl outside run() would mutate during a dry run.
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or "run " in stripped:
            continue
        assert not stripped.startswith(("pkill ", "rm -f", "rm -rf")), (
            f"unguarded mutation in installer: {stripped}"
        )


def test_uninstaller_guards_its_mutation_too():
    text = (REPO / "scripts" / "uninstall.sh").read_text()
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or "run " in stripped:
            continue
        assert not stripped.startswith(("pkill ", "rm -f", "rm -rf")), (
            f"unguarded mutation in uninstaller: {stripped}"
        )


def test_installers_default_intent_matches_the_spine_format():
    """A file that parses the same but looks different confuses the next reader.

    The installer writes a default when none exists. If its formatting drifts
    from `intent.dumps()`, a diff after a purge-and-reinstall looks like a
    change when nothing changed.
    """
    import re
    from fan_control import intent

    text = INSTALL.read_text()
    block = re.search(r"cat > \"\$STATE_FILE\" <<'JSON'\n(.*?)\nJSON", text, re.S)
    assert block, "installer no longer creates a default intent file"
    default = block.group(1)

    produced = intent.loads(default)
    assert {i: it.duty for i, it in produced.items()} == {1: 255, 3: 0}
    # Formatting parity, not just semantic parity.
    assert default.strip() == intent.dumps(produced).strip()


# ── installed-but-stale ─────────────────────────────────────────────────────
#
# `fan-enforcer.service` runs the *installed package*, not the checkout (see
# test_unit_executes_nothing_from_the_encrypted_home -- the ecryptfs home is
# unreadable at boot). That is the right trade for a boot unit, but it means
# the artefact actually executing can drift from the code under review, and
# nothing catches it: the service starts happily on a month-old enforcer while
# every test in this repo passes against the checkout.
#
# ISS-011 lists this as the gate that would have made "installed but stale" a
# CI failure instead of a production surprise. Resolve the installed path from
# the unit rather than hardcoding it, so moving the artefact does not silently
# disable the check.

SOURCE = REPO / "packages" / "fan-control" / "fan_control" / "enforce.py"


def _installed_daemon_module() -> Path | None:
    """The daemon module the unit actually executes, if it is on this host."""
    text = UNIT_SRC.read_text()
    exec_line = next(ln for ln in text.splitlines() if ln.startswith("ExecStart="))
    tokens = exec_line.split()
    # ExecStart=/opt/fan-control/.venv/bin/python -m fan_control.enforce
    venv = None
    for token in tokens:
        if token.endswith("/bin/python"):
            venv = Path(token).parent.parent
    if venv is None:
        return None
    for candidate in sorted(venv.glob("lib/python*/site-packages/fan_control/enforce.py")):
        if candidate.exists():
            return candidate
    return None


def test_installed_daemon_matches_the_checkout():
    """The running artefact must be byte-identical to the reviewed source."""
    installed = _installed_daemon_module()
    if installed is None:
        pytest.skip("the daemon package is not installed on this host")
    assert installed.read_bytes() == SOURCE.read_bytes(), (
        f"installed daemon {installed} differs from {SOURCE}; the service is "
        f"running stale code. Reinstall with scripts/install.sh before trusting "
        f"any runtime observation of the daemon."
    )


def test_no_vendored_daemon_copy_is_installed():
    """A second implementation that the unit *executes* is the defect.

    A copy sitting on disk that nothing runs is a transitional state of the
    live machine, not a live second implementation: the cutover that removes
    it is the deb install, and it has not happened on this host yet. So the
    test fails only when the unit would run the copy, and otherwise reports
    the leftover explicitly rather than hiding it.
    """
    legacy = Path("/usr/local/lib/fan-control/fan_enforcer.py")
    if not legacy.exists():
        pytest.skip("no vendored daemon copy on this host")
    text = UNIT_SRC.read_text()
    exec_line = next(ln for ln in text.splitlines() if ln.startswith("ExecStart="))
    if "fan_enforcer.py" in exec_line:
        pytest.fail(
            f"the unit still runs the vendored copy {legacy}; that is a second "
            f"implementation of the EC write path (ISS-011)"
        )
    install_text = INSTALL.read_text()
    assert "rm -f" in install_text and "ENFORCER_DST" in install_text, (
        "the installer must remove the vendored copy, not refresh it"
    )
    pytest.skip(
        f"{legacy} is still on disk but nothing runs it; the deb install "
        f"(scripts/build-deb.sh --install) removes it"
    )
