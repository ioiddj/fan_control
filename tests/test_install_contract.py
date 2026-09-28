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

REPO = Path(__file__).resolve().parent.parent
UNIT_SRC = REPO / "scripts" / "fan-enforcer.service"
INSTALL = REPO / "scripts" / "install.sh"
UDEV = REPO / "scripts" / "60-fan-control.rules"


def test_every_file_the_installer_needs_is_in_the_repo():
    for path in (UNIT_SRC, INSTALL, UDEV, REPO / "scripts" / "fan_enforcer.py",
                 REPO / "scripts" / "uninstall.sh"):
        assert path.exists(), f"installer references missing {path}"


def test_unit_executes_nothing_from_the_encrypted_home():
    text = UNIT_SRC.read_text()
    exec_line = next(l for l in text.splitlines() if l.startswith("ExecStart="))
    assert "/home/" not in exec_line, (
        f"ExecStart points into the encrypted home, which is unreadable at "
        f"boot: {exec_line}"
    )
    assert "/usr/local/lib/fan-control/" in exec_line, (
        "the enforcer must run from its installed location, not the checkout"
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
