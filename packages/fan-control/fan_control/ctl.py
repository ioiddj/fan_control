"""fanctl — headless fan triage and control (no TUI, no socket).

Emergency workflow this CLI is built for (m15 R2 shared-PWM EC):

  fanctl triage                 # one-shot health check (humans + agents)
  fanctl status --json          # read-only snapshot
  fanctl safety --profile NAME  # refuse unsafe maps before any write
  fanctl apply  --profile NAME  # dry-run plan (add --execute to write)
  fanctl hold --seconds 10      # prove duty sticks across enforcer ticks
  fanctl enforcer status|once|restart

GNU-style contract: deterministic stdout, diagnostics on stderr,
documented exit codes, --help on every command, dry-run by default.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional, cast

from . import config, hardware, intent
from . import __version__
from . import debug as fc_debug

PROGRAM = "fanctl"
# Single source of truth: the package manifest. The version used to be
# duplicated here and in __init__.py, and the two had drifted apart.
VERSION = __version__
DESIRED_PATH = Path(os.environ.get("FAN_DESIRED_STATE", "/etc/fan-control/desired.json"))
USER_DESIRED_PATH = Path.home() / ".config" / "fan_control" / "desired.json"
ENFORCER_UNIT = "fan-enforcer.service"
LOG_FILE = Path(os.environ.get(
    "FANCTL_LOG", str(Path.home() / ".config/fan_control/logs/fanctl.log")))

# Exit codes (documented in --help EXIT STATUS)
EX_OK = 0
EX_RUNTIME = 1
EX_USAGE = 2
EX_REFUSED = 3
EX_UNHEALTHY = 4

MODE_NAMES = {0: "OFF", 1: "MANUAL", 2: "AUTO"}
LEVEL_NAMES = {0: "OFF", 1: "MEDIUM", 2: "FULL"}

EPILOG = r"""
COMMANDS
  triage     One-shot emergency health check (module, fans, safety, temps, enforcer)
  status     Read-only snapshot: fans, PWM, levels, key temperatures
  safety     Check a profile or fan map; never writes hardware
  apply      Apply a profile or fan map (dry-run by default; --execute writes)
  profiles   List built-in and user profiles
  gui        Launch the tray icon and control window
  tui        Launch the terminal UI
  enforcer   status | once | restart  (fan-enforcer.service)
  hold       Sample PWM/RPM for N seconds; fail if duty collapses
  off|max|auto|set|level
             Low-level controls (dry-run by default; shared-PWM safe)

OPTIONS (global)
  -h, --help      Show this help and exit
  --version       Show version and exit
  --json          Machine-readable output (where supported)
  --execute       Actually write hardware (mutations are previews otherwise)
  --dry-run       Explicit no-op synonym for the default preview mode

EXIT STATUS
  0  success / triage healthy
  1  runtime error (module missing, permission denied, write failed)
  2  usage error (bad arguments)
  3  refused by safety policy (e.g. CPU fan off)
  4  triage unhealthy (findings need attention)

SHARED PWM (Dell m15 R2 — critical)
  Write order sticks: on-fans first (fan1 last), then off-fans
  (pwm=0 + cooling level 0). GPU fan-off holds the grinding fan at
  the EC floor (~500 rpm) while the CPU fan stays at max. Never
  command the CPU fan off while another fan must stay on.

FAN TARGETS
  Index from `status` (1, 3 on this unit) or keywords:
  left, right, processor, cpu, video, gpu, all
  m15 R2: fan1 = Processor/LEFT/CPU · fan3 = Video/RIGHT/GPU

EXAMPLES
  fanctl triage --json
  fanctl status
  fanctl gui
  fanctl gui --panel
  fanctl tui
  fanctl safety --profile "Broken GPU Fan"
  fanctl apply --profile "Broken GPU Fan"           # preview
  fanctl apply --profile "Broken GPU Fan" --execute # write
  fanctl apply --fans '{"1":255,"3":0}' --execute
  fanctl enforcer status
  fanctl enforcer once --execute
  fanctl hold --seconds 12
  fanctl max all --execute          # emergency cooling
  fanctl auto all --execute         # hand back to BIOS when done

REPORTING BUGS
  Source: fan_control repository, fan_control/ctl.py (scripts/fanctl).

SEE ALSO
  fan_enforcer.py(8), HARDWARE_NOTES.md, fan-control(1) TUI

There is NO WARRANTY. Fan misuse can overheat hardware. You are
responsible for restoring a safe configuration (see `auto`).
"""


# ── small helpers ──────────────────────────────────────────────────────────

def _die(msg: str, code: int = EX_RUNTIME) -> int:
    print(f"{PROGRAM}: {msg}", file=sys.stderr)
    return code


def _log(line: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_FILE, "a") as fh:
            fh.write(f"[{ts}] {line}\n")
    except OSError:
        pass


def _emit(data: Any, as_json: bool, text: Callable[[Any], None]) -> None:
    if as_json:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        text(data)


def _package_temp_c(temps: dict[str, float]) -> Optional[float]:
    for key, val in temps.items():
        if "Package id" in key or key.endswith("/Package id 0"):
            return val
    for key, val in temps.items():
        if "coretemp" in key.lower() and "Package" in key:
            return val
    return None


def _desired_candidates() -> list[Path]:
    """Read order for intent: the SSOT first, the legacy copy as fallback.

    This used to be a second copy of this list, ordered the other way round,
    which made ``fanctl status`` name ``~/.config/fan_control/desired.json``
    while the enforcer was pinned to ``FAN_DESIRED_STATE`` and actively
    reading a different file. Reporting a file that is not in force is worse
    than reporting none: it looks like evidence (ISS-013).

    ``intent`` owns the order, so there is exactly one list (ISS-011). This
    function exists only to keep one call site readable.
    """
    return intent.candidates(path=None)


def _load_desired() -> Optional[dict[int, dict]]:
    """Load desired state from the first readable candidate."""
    raw: Any = None
    used: Optional[Path] = None
    for path in _desired_candidates():
        try:
            raw = json.loads(path.read_text())
            used = path
            break
        except (OSError, json.JSONDecodeError):
            continue
    if raw is None or used is None:
        return None
    fans = raw.get("fans") if isinstance(raw, dict) else None
    if not isinstance(fans, dict):
        return None
    out: dict[int, dict] = {}
    for k, spec in fans.items():
        try:
            idx = int(k)
        except (TypeError, ValueError):
            continue
        if not isinstance(spec, dict):
            continue
        out[idx] = {
            "pwm": max(0, min(255, int(spec.get("pwm", 0) or 0))),
            "off": bool(spec.get("off", False)),
            "auto": bool(spec.get("auto", False)),
        }
    return out or None


def _enforcer_info() -> dict[str, Any]:
    active_path = DESIRED_PATH
    for p in _desired_candidates():
        if p.exists():
            active_path = p
            break
    info: dict[str, Any] = {
        "unit": ENFORCER_UNIT,
        "active": None,
        "desired_path": str(active_path),
        "desired_exists": active_path.exists(),
    }
    try:
        proc = subprocess.run(
            ["systemctl", "is-active", ENFORCER_UNIT],
            capture_output=True,
            text=True,
            timeout=3,
        )
        info["active"] = (proc.stdout or "").strip() or None
    except (OSError, subprocess.TimeoutExpired):
        info["active"] = None
    desired = _load_desired()
    info["desired"] = (
        {str(k): v for k, v in desired.items()} if desired is not None else None
    )
    return info


def _parse_fans_json(text: str) -> dict[int, int]:
    """Parse '{"1":255,"3":0}' or '[{"index":1,"pwm":255}, ...]'."""
    data = json.loads(text)
    out: dict[int, int] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            out[int(k)] = int(v)
        return out
    if isinstance(data, list):
        for item in data:
            out[int(item["index"])] = int(item["pwm"])
        return out
    raise ValueError("fan map must be an object or array")


def _resolve_profile(name: str) -> Optional[config.Profile]:
    return config.load_profile(name)


def _safety(fans: dict[int, int]) -> tuple[dict[int, int], list[str], Optional[str]]:
    return config.check_profile_safety(fans)


def _record_intent(fans: dict[int, int]) -> tuple[bool, str]:
    """Persist intent, returning (ok, path-or-error).

    Intent is the SSOT and the enforcer is the enforcement loop, so a mutation
    that is not recorded is undone within 1.5 s by a service that is already
    running. Recording *before* the hardware write is deliberate: it makes the
    safe failure the likely one. If the record fails we have not touched the
    EC, and if the hardware write then fails the enforcer still converges on
    the recorded intent.

    `intent.commit` re-runs the safety policy and stores the compensated map,
    so what is persisted is what the enforcer will actually hold.
    """
    try:
        intent.commit(fans)
    except intent.IntentRefused as exc:
        return False, f"intent refused by safety policy: {exc}"
    except OSError as exc:
        return False, f"cannot record intent ({exc}); refusing to write unholdable duty"
    # commit() returns the stored intents, not the path; ask intent where it
    # landed rather than keeping a second notion of the location here.
    return True, str(intent.active_path())


def _recorded_base(live: dict[int, int]) -> dict[int, int]:
    """Base map for a partial mutation: recorded intent, live pwm as fallback.

    The pwm register is shared, so a stopped fan still reads the bus value --
    on this unit fan3 reads 128 while recorded off. Building the map from live
    reads would persist that 128 for a fan the command never touched and
    command the grinding fan back on, so recorded intent wins where it exists.
    """
    try:
        recorded = intent.to_map(intent.load())
    except Exception:  # noqa: BLE001 — a corrupt file must not block a command
        recorded = {}
    return {idx: recorded.get(idx, duty) for idx, duty in live.items()}


def _plan_shared(fans: dict[int, int]) -> dict[str, Any]:
    """What apply_fans would write, without touching hardware."""
    on = {i: v for i, v in fans.items() if v > 0}
    offs = [i for i, v in fans.items() if v == 0]
    autos = [i for i, v in fans.items() if v < 0]
    if not offs and not on:
        return {"mode": "auto", "fans": {str(i): "auto" for i in autos}}
    # CPU-off while another fan is on is coerced to CPU-max by safety;
    # still reflect that in the plan text if it somehow appears here.
    if 1 in offs and on:
        offs = [i for i in offs if i != 1]
        on.setdefault(1, 255)
    shared = max(on.values()) if on else 0
    plan: dict[str, str] = {}
    for i in sorted(on, key=lambda x: (x == 1, x)):
        plan[str(i)] = f"pwm={on[i]}"
    if offs:
        mode = "cpu-max+gpu-off" if on else "all-off"
        for i in sorted(offs):
            note = "all-off" if not on else "off after on-fans (EC floor ~500 rpm)"
            plan[str(i)] = f"pwm=0 ({note})"
    else:
        mode = "duty"
    if autos and not on and not offs:
        mode = "auto"
    return {"mode": mode, "shared_pwm": shared, "fans": plan}


# ── commands ───────────────────────────────────────────────────────────────

def cmd_status(args: argparse.Namespace) -> int:
    state = hardware.discover()
    temps = state.temperatures
    pkg = _package_temp_c(temps)
    enforcer = _enforcer_info()
    as_json = bool(getattr(args, "json", False))
    fan_rows: list[dict[str, Any]] = [
        {
            "index": f.index,
            "label": f.label,
            "rpm": f.rpm,
            "rpm_max": f.rpm_max,
            "rpm_implausible": f.rpm_implausible,
            "pwm": f.pwm,
            "enable": f.pwm_enable,
            "mode": MODE_NAMES.get(f.pwm_enable, "?"),
            "level": hardware.get_fan_level(f.index),
        }
        for f in state.fans
    ]
    # One flag so a caller can tell "rpm disagrees with hardware" from
    # "hardware disagrees with intent", without re-deriving it per fan.
    rpm_unreliable = any(f.rpm_implausible for f in state.fans)
    payload = {
        "module_loaded": state.module_loaded,
        "hwmon": state.hwmon_path or None,
        "fans": fan_rows,
        "rpm_unreliable": rpm_unreliable,
        "package_temp_c": pkg,
        "temperatures": temps,
        "enforcer": enforcer,
    }

    def text(_d: Any) -> None:
        if not state.module_loaded or not state.hwmon_path:
            print(f"{PROGRAM}: dell_smm_hwmon not loaded", file=sys.stderr)
            print("  fix: sudo modprobe dell_smm_hwmon force=1", file=sys.stderr)
            return
        print(f"hwmon: {state.hwmon_path}   module: loaded")
        for f in fan_rows:
            lvl = f["level"]
            lvl_s = f"lvl={lvl}" if lvl is not None else "lvl=n/a"
            if f["rpm_implausible"]:
                # Do not print an impossible number as though it were a speed.
                print(
                    f"  fan{f['index']}  {f['label']:<20s} "
                    f"{f['rpm']:>5d} rpm IMPLAUSIBLE (rpm_max={f['rpm_max']})"
                    f"   pwm={f['pwm']:>3d}   {lvl_s:<7s} mode={f['mode']}"
                )
            else:
                print(
                    f"  fan{f['index']}  {f['label']:<20s} {f['rpm']:>5d} rpm"
                    f"   pwm={f['pwm']:>3d}   {lvl_s:<7s} mode={f['mode']}"
                )
        if rpm_unreliable:
            print(
                "warning: rpm above the fan's own rpm_max -- the tach reading "
                "is not evidence of health (trust cooling_device cur_state)"
            )
        if pkg is not None:
            print(f"package_temp_c: {pkg:.1f}")
        act = enforcer.get("active")
        print(f"enforcer: {act or 'unknown'}  desired={enforcer['desired_path']}"
              f"  exists={enforcer['desired_exists']}")

    _emit(payload, as_json, text)
    if not state.hwmon_path:
        return EX_RUNTIME
    return EX_OK


def cmd_triage(args: argparse.Namespace) -> int:
    """One-shot health check for emergency debugging."""
    state = hardware.discover()
    temps = state.temperatures
    pkg = _package_temp_c(temps)
    enforcer = _enforcer_info()
    desired = enforcer.get("desired") or {}
    checks: list[dict[str, str]] = []

    def add(cid: str, status: str, detail: str) -> None:
        checks.append({"id": cid, "status": status, "detail": detail})

    if not state.module_loaded:
        add("module", "fail", "dell_smm_hwmon not loaded (sudo modprobe dell_smm_hwmon force=1)")
    elif not state.hwmon_path:
        add("hwmon", "fail", "module loaded but no dell_smm hwmon node")
    else:
        add("hwmon", "pass", state.hwmon_path)

    # 2. fans present + spinning when duty/level says on
    if not state.fans:
        add("fans", "fail", "no fans discovered")
    else:
        desired_off_now = {
            int(k) for k, v in (desired or {}).items()
            if isinstance(v, dict) and v.get("off")
        }
        for f in state.fans:
            level = hardware.get_fan_level(f.index)
            # Shared-PWM: pwm register may read 0 while RPM proves motion.
            spinning = f.rpm >= 200
            commanded_on = (
                f.pwm > 0 or (level or 0) > 0 or f.pwm_enable == 2 or spinning
            )
            if spinning:
                add(f"fan{f.index}", "pass",
                    f"{f.label}: {f.rpm} rpm pwm={f.pwm} level={level}")
            elif f.index in desired_off_now:
                add(f"fan{f.index}", "pass",
                    f"{f.label}: held off (desired-off, pwm={f.pwm})")
            elif not commanded_on:
                add(f"fan{f.index}", "warn",
                    f"{f.label}: stopped (pwm={f.pwm}, level={level})")
            else:
                add(f"fan{f.index}", "fail",
                    f"{f.label}: commanded on but rpm={f.rpm}")

    # 3. shared-PWM: only fail when a non-off fan is stopped or CPU is dead.
    pwms = {f.index: f.pwm for f in state.fans}
    desired_off = {
        int(k) for k, v in (desired or {}).items()
        if isinstance(v, dict) and v.get("off")
    }
    rpms = {f.index: f.rpm for f in state.fans}
    # CPU dead while anything else spins → fail
    if rpms.get(1, 0) < 100 and any(
        v >= 100 for i, v in rpms.items() if i != 1
    ):
        add("shared_pwm", "fail",
            f"CPU fan stopped while others spin; rpms={rpms}")
    # Desired-off fan still spinning above floor when it should be stopped
    # (allow EC floor: fail only if desired-off fan spins like it's driven)
    elif any(
        i in desired_off and rpms.get(i, 0) > 1500 for i in desired_off
    ):
        bad = {i: rpms.get(i) for i in desired_off if rpms.get(i, 0) > 1500}
        add("shared_pwm", "warn", f"desired-off fan still fast: {bad}")
    elif 0 in pwms.values() and any(v > 0 for v in pwms.values()):
        # Mixed pwm reads with at least one fan spinning — expected under
        # shared register + intentional off; pass with evidence.
        add("shared_pwm", "pass",
            f"mixed pwm {pwms} rpms={rpms} (shared bus + off-intent)")
    else:
        add("shared_pwm", "pass", f"pwms={pwms} rpms={rpms}")

    # 4. safety of live duty — RPM-aware: spinning CPU fan is not "off"
    # even when shared PWM register reads 0.
    live_map = {}
    for f in state.fans:
        if f.pwm_enable == 2:
            live_map[f.index] = -1  # AUTO
        elif f.rpm >= 200 and f.pwm == 0:
            live_map[f.index] = 255  # spinning hard → treat as on (shared read)
        elif f.rpm >= 200 and f.index == 1:
            live_map[f.index] = max(f.pwm, 1)
        else:
            live_map[f.index] = f.pwm
    # CPU at 0 RPM is always unsafe regardless of map
    if live_map and any(
        f.index == 1 and f.rpm < 100 for f in state.fans
    ):
        # only refuse if CPU truly stopped
        cpu = next((f for f in state.fans if f.index == 1), None)
        if cpu is not None and cpu.rpm < 100 and cpu.pwm_enable != 2:
            add("safety", "fail", "refused: CPU fan off would overheat the CPU")
        elif live_map:
            _, _, refusal = _safety(live_map)
            if refusal:
                add("safety", "fail", refusal)
            else:
                add("safety", "pass", "live map passes safety policy")
    elif live_map:
        _, _, refusal = _safety(live_map)
        if refusal:
            add("safety", "fail", refusal)
        else:
            add("safety", "pass", "live map passes safety policy")

    # 5. package temperature
    if pkg is None:
        add("temp", "warn", "package temperature not found")
    elif pkg >= 95:
        add("temp", "fail", f"package {pkg:.0f}C critical (>=95)")
    elif pkg >= 90:
        add("temp", "warn", f"package {pkg:.0f}C hot (>=90)")
    else:
        add("temp", "pass", f"package {pkg:.0f}C")

    # 6. enforcer
    act = enforcer.get("active")
    if act == "active":
        add("enforcer", "pass", "fan-enforcer.service active")
    elif act is None:
        add("enforcer", "warn", "could not query fan-enforcer.service")
    else:
        add("enforcer", "warn", f"fan-enforcer.service is {act}")

    # 7. desired vs actual — RPM-aware on shared bus
    if desired:
        mismatch = []
        for f in state.fans:
            spec = desired.get(str(f.index))
            if not spec:
                continue
            if spec.get("auto"):
                if f.pwm_enable != 2:
                    mismatch.append(
                        f"fan{f.index}: actual enable={f.pwm_enable} desired=auto"
                    )
                continue
            want_off = spec.get("off") or int(spec.get("pwm", 0) or 0) == 0
            if want_off:
                # Off intent: pass if stopped OR slow EC floor (≤1500 rpm).
                if f.rpm > 1500:
                    mismatch.append(
                        f"fan{f.index}: desired off but rpm={f.rpm}"
                    )
                continue
            want = int(spec.get("pwm", 0) or 0)
            # On intent: RPM is ground truth when shared PWM reads 0.
            if f.rpm >= 200 or f.pwm == want:
                continue
            if f.pwm != want:
                mismatch.append(f"fan{f.index}: actual={f.pwm} desired={want}")
        if mismatch:
            add("desired", "warn", "; ".join(mismatch))
        else:
            add("desired", "pass", "desired matches (RPM-aware)")
    else:
        add("desired", "warn", "no desired state (user or system file)")

    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    healthy = not fails
    payload = {
        "healthy": healthy,
        "package_temp_c": pkg,
        "checks": checks,
        "fail_count": len(fails),
        "warn_count": len(warns),
        "enforcer": enforcer,
        "fans": [
            {"index": f.index, "rpm": f.rpm, "pwm": f.pwm,
             "level": hardware.get_fan_level(f.index)}
            for f in state.fans
        ],
    }
    as_json = bool(getattr(args, "json", False))

    def text(_d: Any) -> None:
        for c in checks:
            mark = {"pass": "OK  ", "warn": "WARN", "fail": "FAIL"}[c["status"]]
            print(f"  [{mark}] {c['id']:<12s} {c['detail']}")
        print(f"triage: {'HEALTHY' if healthy else 'UNHEALTHY'}"
              f"  fail={len(fails)} warn={len(warns)}")
        if fails:
            print("next:", file=sys.stderr)
            for c in fails:
                print(f"  - {c['detail']}", file=sys.stderr)

    _emit(payload, as_json, text)
    return EX_OK if healthy else EX_UNHEALTHY


def cmd_safety(args: argparse.Namespace) -> int:
    try:
        fans, notes, refusal = _resolve_fans_arg(args)
    except FileNotFoundError as e:
        return _die(str(e), EX_USAGE)
    except ValueError as e:
        return _die(str(e), EX_USAGE)
    fans_out = {str(k): v for k, v in fans.items()}
    if refusal is not None:
        payload = {"ok": False, "refused": refusal, "fans": fans_out, "notes": notes}
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(f"{PROGRAM}: {refusal}", file=sys.stderr)
        return EX_REFUSED
    plan = _plan_shared(fans)
    payload = {"ok": True, "refused": None, "fans": fans_out, "notes": notes,
               "plan": plan}

    def text(_d: Any) -> None:
        print(f"fans: {fans_out}")
        for n in notes:
            print(f"note: {n}")
        print(f"plan: {plan['mode']} shared_pwm={plan.get('shared_pwm', 'n/a')}")
        for k, v in plan["fans"].items():
            print(f"  fan{k}: {v}")

    _emit(payload, bool(args.json), text)
    return EX_OK


def _resolve_fans_arg(args: argparse.Namespace) -> tuple[dict[int, int], list[str], Optional[str]]:
    if getattr(args, "profile", None):
        prof = _resolve_profile(args.profile)
        if prof is None:
            raise FileNotFoundError(f"profile not found: {args.profile}")
        return _safety(dict(prof.fans))
    if getattr(args, "fans", None):
        try:
            raw = _parse_fans_json(args.fans)
        except (ValueError, json.JSONDecodeError, KeyError) as e:
            raise ValueError(f"bad --fans: {e}") from e
        return _safety(raw)
    raise ValueError("provide --profile NAME or --fans JSON")


def cmd_apply(args: argparse.Namespace) -> int:
    try:
        fans, notes, refusal = _resolve_fans_arg(args)
    except FileNotFoundError as e:
        return _die(str(e), EX_USAGE)
    except ValueError as e:
        return _die(str(e), EX_USAGE)

    fans_out = {str(k): v for k, v in fans.items()}
    if refusal is not None:
        payload = {"ok": False, "refused": refusal, "fans": fans_out, "notes": notes}
        _emit(payload, bool(args.json), lambda _d: None)
        print(f"{PROGRAM}: {refusal}", file=sys.stderr)
        return EX_REFUSED

    plan = _plan_shared(fans)
    execute = bool(getattr(args, "execute", False))
    payload = {
        "ok": True,
        "executed": execute,
        "fans": fans_out,
        "notes": notes,
        "plan": plan,
    }

    if not execute:
        def text(_d: Any) -> None:
            print("dry-run (add --execute to write):")
            print(f"  safety: OK  fans={fans_out}")
            for n in notes:
                print(f"  note: {n}")
            print(f"  plan: {plan['mode']} shared_pwm={plan.get('shared_pwm')}")
            for k, v in plan["fans"].items():
                print(f"    fan{k}: {v}")
        _emit(payload, bool(args.json), text)
        _log(f"apply dry-run fans={fans_out}")
        return EX_OK

    state = hardware.discover()
    if not state.hwmon_path:
        return _die("dell_smm_hwmon not loaded (sudo modprobe dell_smm_hwmon force=1)")

    # Record intent first, and record the *compensated* map -- the same one
    # about to be written. Recording the request instead would let the enforcer
    # converge on a duty the safety policy has already replaced.
    recorded_ok, intent_path = _record_intent(fans)
    if not recorded_ok:
        return _die(intent_path, EX_RUNTIME)

    ok = hardware.apply_fans(state.hwmon_path, fans)
    payload["write_ok"] = ok
    if not ok:
        return _die("apply_fans reported failure (permission? try sudo)", EX_RUNTIME)

    time.sleep(0.4)
    state2 = hardware.discover()
    after: list[dict[str, Any]] = [
        {"index": f.index, "pwm": f.pwm, "rpm": f.rpm,
         "level": hardware.get_fan_level(f.index)}
        for f in state2.fans
    ]
    payload["after"] = after
    payload["intent_path"] = intent_path

    def text_done(_d: Any) -> None:
        print("applied:")
        for n in notes:
            print(f"  note: {n}")
        for row in after:
            print(f"  fan{row['index']}: pwm={row['pwm']} rpm={row['rpm']} "
                  f"level={row['level']}")
        print(f"  intent recorded: {intent_path} (enforcer will hold this)")

    _emit(payload, bool(args.json), text_done)
    _log(f"apply execute fans={fans_out} ok={ok} intent={intent_path}")
    return EX_OK


STATE_DUTY_NAMES = {
    "off": 0, "low": 128, "middle": 128, "medium": 128,
    "full": 255, "auto": -1, "a": -1, "aero": -1,
}


def _state_to_duty(raw: str) -> int:
    key = raw.strip().lower()
    if key not in STATE_DUTY_NAMES:
        raise ValueError(f"unknown fan state: {raw!r}")
    return STATE_DUTY_NAMES[key]


def _profile_fan_map(args, *, base: dict[int, int] | None = None) -> dict[int, int]:
    fans: dict[int, int] = {}
    if base is not None:
        fans.update(base)
    if getattr(args, "fans", None):
        fans.update(_parse_fans_json(args.fans))
    for item in getattr(args, "fan", []) or []:
        idx, raw = item.split("=", 1)
        fans[int(idx)] = _state_to_duty(raw)
    if getattr(args, "cpu_state", None) is not None:
        fans[1] = _state_to_duty(args.cpu_state)
    if getattr(args, "gpu_state", None) is not None:
        fans[3] = _state_to_duty(args.gpu_state)
    if getattr(args, "from_current", False) or getattr(args, "from_intent", False):
        from . import intent

        fans.update({i: item.duty for i, item in intent.load().items()})
    if not fans and base is None:
        fans = {1: 255, 3: 0}
    return fans


def cmd_profile(args: argparse.Namespace) -> int:
    import json

    from . import config

    action = args.action
    as_json = bool(getattr(args, "json", False))

    def text_ok(message: str, data: Any = None) -> Any:
        if as_json:
            print(json.dumps(
                data if data is not None else {"ok": True, "message": message}))
        else:
            print(message)
        return EX_OK

    if action == "list":
        return cmd_profiles(args)

    if action == "show":
        prof = config.load_profile(args.name)
        if prof is None:
            print(f"{PROGRAM}: profile not found: {args.name}", file=sys.stderr)
            return EX_RUNTIME
        data = {"name": prof.name, "description": prof.description,
                "fans": prof.fans, "builtin": prof.builtin,
                "cpu_max_perf_pct": prof.cpu_max_perf_pct,
                "cpu_no_turbo": prof.cpu_no_turbo,
                "gpu_power_cap_w": prof.gpu_power_cap_w}
        if as_json:
            print(json.dumps(data))
        else:
            print(f"{prof.name}{' *' if prof.builtin else ''}")
            print(f"  fans: {prof.fans}")
            if prof.description:
                print(f"  description: {prof.description}")
            for label, value in (("cpu cap", prof.cpu_max_perf_pct),
                                 ("turbo off", prof.cpu_no_turbo),
                                 ("gpu cap", prof.gpu_power_cap_w)):
                if value is not None:
                    print(f"  {label}: {value}")
        return EX_OK

    raw_name = getattr(args, "name", None)
    name = "" if raw_name is None else str(raw_name)
    _UNSET = cast(Any, config._UNSET)
    if action == "create":
        fans = _profile_fan_map(args)
        profile_description = getattr(args, "description", _UNSET)
        if profile_description is _UNSET or profile_description is None:
            profile_description = ""
        path = config.create_profile(
            name, fans=fans,
            description=profile_description,
            cpu_max_perf_pct=(None if getattr(args, "cpu_cap", _UNSET) is _UNSET
                              else getattr(args, "cpu_cap", None)),
            cpu_no_turbo=(True if getattr(args, "no_turbo", False) else None),
            gpu_power_cap_w=(None if getattr(args, "gpu_power_cap", _UNSET) is _UNSET
                             else getattr(args, "gpu_power_cap", None)),
        )
        return text_ok(
            f"created profile {name}: {path}",
            {"name": name, "path": str(path), "fans": fans})

    if action == "update":
        from . import config as cfg
        existing = cfg.load_profile(name)
        if existing is None:
            print(f"{PROGRAM}: profile not found: {name}", file=sys.stderr)
            return EX_RUNTIME
        fans = _profile_fan_map(args, base=dict(existing.fans))
        extra_changes = bool(
            getattr(args, "fans", None)
            or getattr(args, "fan", None)
            or getattr(args, "cpu_state", None) is not None
            or getattr(args, "gpu_state", None) is not None
            or getattr(args, "from_current", False)
        )
        new_fans = fans if extra_changes else _UNSET
        if getattr(args, "from_current", False):
            new_fans = fans.copy()
        rename_target = getattr(args, "new_name", None)
        if rename_target:
            config.rename_profile(name, str(rename_target))
            name = args.new_name
        path = config.update_profile(
            name,
            new_name=getattr(args, "rename", None),
            fans=new_fans,
            description=getattr(args, "description", _UNSET),
            cpu_max_perf_pct=getattr(args, "cpu_cap", _UNSET),
            cpu_no_turbo=(True if getattr(args, "no_turbo", False)
                          else _UNSET),
            gpu_power_cap_w=getattr(args, "gpu_power_cap", _UNSET),
        )
        return text_ok(
            f"updated profile {name}: {path}",
            {"name": name, "path": str(path)})

    if action == "delete":
        if not config.delete_profile(name):
            print(f"{PROGRAM}: profile not found or built-in: {name}",
                  file=sys.stderr)
            return EX_RUNTIME
        return text_ok(f"deleted profile {name}", {"name": name, "deleted": True})

    if action == "rename":
        rename_target = getattr(args, "new_name", None)
        if rename_target is None or config.rename_profile(name, str(rename_target)) is None:
            print(f"{PROGRAM}: profile not found: {name}", file=sys.stderr)
            return EX_RUNTIME
        return text_ok(
            f"renamed profile {name} to {args.new_name}",
            {"old": name, "new": args.new_name})

    if action == "duplicate":
        dup_target = getattr(args, "new_name", None)
        if dup_target is None or config.duplicate_profile(name, str(dup_target)) is None:
            print(f"{PROGRAM}: profile not found: {name}", file=sys.stderr)
            return EX_RUNTIME
        return text_ok(
            f"duplicated profile {name} as {args.new_name}",
            {"source": name, "name": args.new_name})

    print(f"{PROGRAM}: unknown profile action", file=sys.stderr)
    return EX_USAGE


def cmd_profiles(args: argparse.Namespace) -> int:
    profiles = config.list_profiles()
    payload = [
        {
            "name": p.name,
            "description": p.description,
            "fans": p.fans,
            "builtin": p.builtin,
        }
        for p in profiles
    ]

    def text(_d: Any) -> None:
        for p in profiles:
            mark = "*" if p.builtin else " "
            print(f" {mark} {p.name:<24s} fans={p.fans}  {p.description}")

    _emit(payload, bool(args.json), text)
    return EX_OK


def cmd_enforcer(args: argparse.Namespace) -> int:
    action = args.action
    as_json = bool(getattr(args, "json", False))
    execute = bool(getattr(args, "execute", False))
    info = _enforcer_info()

    if action == "status":
        def _st(_d: Any) -> None:
            print(f"unit: {info['unit']}  active={info['active']}")
            print(f"desired: {info['desired_path']} exists={info['desired_exists']}")
            print(f"desired_state: {info['desired']}")
        _emit(info, as_json, _st)
        return EX_OK if info.get("active") == "active" else EX_UNHEALTHY

    # once / restart need root for sysfs + systemctl
    if not execute:
        cmd = "apply one pass" if action == "once" else f"systemctl restart {ENFORCER_UNIT}"
        payload = {"executed": False, "would": cmd, "enforcer": info}
        _emit(payload, as_json, lambda _d: print(f"dry-run (add --execute): {cmd}"))
        return EX_OK

    if action == "once":
        # The daemon is a module of this package, not a vendored script, so
        # there is one implementation of the EC write path (ISS-011).
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "fan_control.enforce", "--once"],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            return _die(str(e))
        if proc.returncode != 0:
            sys.stderr.write(proc.stderr or "")
            return _die(f"fan_control.enforce --once failed ({proc.returncode})")
        print(proc.stdout.strip() or "enforcer once: ok")
        _log("enforcer once")
        return EX_OK

    # restart
    try:
        proc = subprocess.run(
            ["systemctl", "restart", ENFORCER_UNIT],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return _die(str(e))
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr or "")
        return _die(f"systemctl restart failed ({proc.returncode}); "
                    f"try: sudo systemctl restart {ENFORCER_UNIT}")
    print(f"restarted {ENFORCER_UNIT}")
    _log("enforcer restart")
    return EX_OK


def cmd_gui(args: argparse.Namespace) -> int:
    """Launch the tray icon and control window (detached)."""
    import shutil

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return _die("no graphical display available (DISPLAY/WAYLAND_DISPLAY unset)", EX_RUNTIME)

    gui_args = ["--panel"] if getattr(args, "panel", False) else []
    # `fan-control` is now the headless CLI alias; the GUI has its own name.
    exe = shutil.which("fan-control-gui")
    if exe:
        cmd = [exe, *gui_args]
    else:
        cmd = [sys.executable, "-m", "fan_control.gui.surface", *gui_args]

    try:
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except OSError as e:
        return _die(f"failed to launch GUI: {e}", EX_RUNTIME)

    payload = {"launched": True, "pid": proc.pid, "command": cmd, "panel": bool(gui_args)}
    _emit(payload, bool(getattr(args, "json", False)),
          lambda d: print(f"launched fan-control (pid {d['pid']})"))
    return EX_OK


def cmd_tui(args: argparse.Namespace) -> int:
    """Launch the terminal UI (foreground)."""
    import shutil

    exe = shutil.which("fan-control-tui")
    if exe:
        cmd = [exe]
        try:
            return int(subprocess.call(cmd))
        except OSError as e:
            return _die(f"failed to launch TUI: {e}", EX_RUNTIME)
    try:
        from .app import main as tui_main
    except Exception as e:
        return _die(f"failed to load TUI: {e}", EX_RUNTIME)
    try:
        result = tui_main()
    except KeyboardInterrupt:
        return 130
    return int(result) if result is not None else EX_OK


def cmd_hold(args: argparse.Namespace) -> int:
    """Sample PWM/RPM over time; fail if shared duty collapses to 0."""
    seconds = float(args.seconds)
    interval = float(args.interval)
    samples: list[dict[str, Any]] = []
    t_end = time.time() + seconds
    while time.time() < t_end:
        state = hardware.discover()
        samples.append({
            "t": time.time(),
            "fans": [
                {"index": f.index, "pwm": f.pwm, "rpm": f.rpm,
                 "level": hardware.get_fan_level(f.index)}
                for f in state.fans
            ],
        })
        time.sleep(interval)

    collapses: list[float] = []
    for row in samples:
        fans_row: list[dict[str, Any]] = list(row.get("fans") or [])
        pwms = [int(f["pwm"]) for f in fans_row]
        if pwms and all(p == 0 for p in pwms):
            rpms = [int(f["rpm"]) for f in fans_row]
            if any(r > 200 for r in rpms):
                collapses.append(float(row["t"]))
        if any(p == 0 for p in pwms) and any(p > 0 for p in pwms):
            collapses.append(float(row["t"]))

    ok = not collapses
    payload = {
        "ok": ok,
        "seconds": seconds,
        "interval": interval,
        "samples": len(samples),
        "collapse_times": collapses,
        "first": samples[0] if samples else None,
        "last": samples[-1] if samples else None,
    }

    def text(_d: Any) -> None:
        if samples:
            last = samples[-1]["fans"]
            print(f"samples={len(samples)}  last:")
            for f in last:
                print(f"  fan{f['index']}: pwm={f['pwm']} rpm={f['rpm']} "
                      f"level={f['level']}")
        if ok:
            print("hold: OK (no duty collapse)")
        else:
            print(f"hold: FAIL collapses at t={collapses}", file=sys.stderr)

    _emit(payload, bool(args.json), text)
    return EX_OK if ok else EX_UNHEALTHY


# ── low-level controls (shared-PWM aware, dry-run default) ─────────────────

def _targets(spec: str, fans: list[hardware.FanState]) -> list[int]:
    indices = [f.index for f in fans]
    if not indices:
        raise KeyError("no fans discovered")
    s = spec.strip().lower()
    if s == "all":
        return indices
    if s.isdigit():
        n = int(s)
        if n not in indices:
            raise KeyError(f"no fan index {n} (available: {indices})")
        return [n]
    labels = {
        "left": 1, "processor": 1, "cpu": 1,
        "right": 3, "video": 3, "gpu": 3,
    }
    if s in labels and labels[s] in indices:
        return [labels[s]]
    # label substring
    want = {"left": "processor", "processor": "processor", "cpu": "processor",
            "right": "video", "video": "video", "gpu": "video"}[s] if s in (
        "left", "processor", "cpu", "right", "video", "gpu") else s
    for f in fans:
        if want in f.label.lower():
            return [f.index]
    if s in ("processor", "cpu", "left"):
        return [min(indices)]
    if s in ("video", "gpu", "right"):
        return [max(indices)]
    raise KeyError(f"unknown fan {spec!r}; use index, left/right/cpu/gpu, or all")


def _cmd_lowlevel(args: argparse.Namespace, kind: str) -> int:
    """kind: off|max|auto|set|level — builds a fan map, runs safety, apply."""
    state = hardware.discover()
    if not state.hwmon_path:
        return _die("dell_smm_hwmon not loaded (sudo modprobe dell_smm_hwmon force=1)")
    try:
        targets = _targets(args.fan, state.fans)
    except KeyError as e:
        return _die(str(e), EX_USAGE)

    # Build intent map starting from auto (-1) for unspecified fans? No —
    # only mutate targets; leave others as recorded intent, because a live pwm
    # read cannot distinguish a stopped fan from a duty on the shared bus.
    fans: dict[int, int] = _recorded_base({f.index: f.pwm for f in state.fans})
    if kind == "off":
        for i in targets:
            fans[i] = 0
    elif kind == "max":
        for i in targets:
            fans[i] = 255
    elif kind == "auto":
        for i in targets:
            fans[i] = -1
    elif kind == "set":
        fans[targets[0]] = int(args.value) if len(targets) == 1 else int(args.value)
        for i in targets:
            fans[i] = int(args.value)
    elif kind == "level":
        # map level 0/1/2 to pwm intent for safety path: 0→0, 1→128?, 2→255
        # level is discrete — handle separately after safety on pwm proxy
        pass

    if kind == "level":
        lvl = int(args.level)
        # safety: level 0 on CPU fan is off
        proxy = {i: (0 if lvl == 0 else (255 if lvl == 2 else 128)) for i in targets}
        check = dict(fans)
        check.update(proxy)
        _, _, refusal = _safety(check)
        if refusal:
            return _die(refusal, EX_REFUSED)
        execute = bool(args.execute)
        payload = {"executed": execute, "level": lvl, "targets": targets}
        if not execute:
            _emit(payload, bool(args.json), lambda _d: print(
                f"dry-run (add --execute): level {lvl} ({LEVEL_NAMES.get(lvl)}) "
                f"on fans {targets}"
            ))
            return EX_OK
        # Same contract as apply: hold what you write, or do not write it.
        recorded_ok, intent_path = _record_intent(check)
        if not recorded_ok:
            return _die(intent_path, EX_RUNTIME)
        payload["intent_path"] = intent_path
        for i in targets:
            try:
                hardware.set_fan_level(state.hwmon_path, i, lvl)
            except OSError as e:
                return _die(str(e))
            # keep pwm in sync for shared bus readability
            if lvl == 0:
                # only if safe (all targets cover all? refuse handled above for CPU)
                hardware.set_manual(state.hwmon_path, i, True)
                hardware.set_pwm(state.hwmon_path, i, 0)
            elif lvl == 2:
                hardware.set_manual(state.hwmon_path, i, True)
                hardware.set_pwm(state.hwmon_path, i, 255)
        time.sleep(0.4)
        state2 = hardware.discover()
        payload["after"] = [
            {"index": f.index, "pwm": f.pwm, "rpm": f.rpm,
             "level": hardware.get_fan_level(f.index)}
            for f in state2.fans if f.index in targets
        ]
        _emit(payload, bool(args.json), lambda _d: print(payload["after"]))
        _log(f"level {lvl} fans={targets}")
        return EX_OK

    fans_adj, notes, refusal = _safety(fans)
    if refusal:
        return _die(refusal, EX_REFUSED)
    plan = _plan_shared(fans_adj)
    execute = bool(args.execute)
    payload = {"executed": execute, "kind": kind, "fans": fans_adj,
               "notes": notes, "plan": plan, "targets": targets}
    if not execute:
        def text(_d: Any) -> None:
            print(f"dry-run (add --execute): {kind} fans={targets}")
            for n in notes:
                print(f"  note: {n}")
            print(f"  plan: {plan}")
        _emit(payload, bool(args.json), text)
        return EX_OK
    recorded_ok, intent_path = _record_intent(fans_adj)
    if not recorded_ok:
        return _die(intent_path, EX_RUNTIME)
    payload["intent_path"] = intent_path
    ok = hardware.apply_fans(state.hwmon_path, fans_adj)
    if not ok:
        return _die("write failed (permission? try sudo)", EX_RUNTIME)
    time.sleep(0.4)
    state2 = hardware.discover()
    payload["after"] = [
        {"index": f.index, "pwm": f.pwm, "rpm": f.rpm}
        for f in state2.fans
    ]
    _emit(payload, bool(args.json),
          lambda _d: print(payload["after"]))
    _log(f"{kind} execute fans={fans_adj} intent={intent_path}")
    return EX_OK


def _lowlevel(kind: str):
    def fn(args: argparse.Namespace) -> int:
        return _cmd_lowlevel(args, kind)
    return fn


cmd_off = _lowlevel("off")
cmd_max = _lowlevel("max")
cmd_auto = _lowlevel("auto")
cmd_set = _lowlevel("set")
cmd_level = _lowlevel("level")


# ── argparse ───────────────────────────────────────────────────────────────

def _add_json(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true",
                   help="machine-readable JSON on stdout")


def _add_execute(p: argparse.ArgumentParser) -> None:
    p.add_argument("--execute", action="store_true",
                   help="actually write hardware (default is dry-run preview)")
    p.add_argument("--dry-run", action="store_true",
                   help="explicit no-op (preview is already the default)")


def _sub(sub, name, help_, desc, examples, fn):
    p = sub.add_parser(
        name, help=help_, description=desc,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="examples:\n" + "\n".join(f"  {e}" for e in examples) + "\n",
    )
    p.set_defaults(fn=fn)
    return p


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description=(
            "Headless fan triage and control for Dell SMM hardware. "
            "Works without the TUI. Mutations are dry-run by default; "
            "pass --execute to write."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version",
                        version=f"{PROGRAM} {VERSION}")
    parser.add_argument("--debug", action="store_true",
                        help="enable verbose debug output on stderr")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = _sub(sub, "triage", "one-shot emergency health check",
             "Shared-PWM safety, temperature, fan, and enforcer checks. "
             "Exit 0 healthy, 4 unhealthy.",
             [f"{PROGRAM} triage", f"{PROGRAM} triage --json"], cmd_triage)
    _add_json(p)

    p = _sub(sub, "status", "read-only snapshot (fans, temps, enforcer)",
             "Fan state, package temperature, enforcer status. Never writes.",
             [f"{PROGRAM} status", f"{PROGRAM} status --json"], cmd_status)
    _add_json(p)

    p = _sub(sub, "safety", "check a profile or fan map (no writes)",
             "Safety policy + shared-PWM write plan. Exit 3 if refused.",
             [f'{PROGRAM} safety --profile "Broken GPU Fan"',
              f"{PROGRAM} safety --fans '{{\"1\":255,\"3\":0}}' --json",
              f"{PROGRAM} safety --fans '{{\"1\":0,\"3\":255}}'  # exit 3"],
             cmd_safety)
    _add_json(p)
    p.add_argument("--profile", metavar="NAME", help="profile name")
    p.add_argument("--fans", metavar="JSON",
                   help='fan map, e.g. {"1":255,"3":0} (-1=auto, 0=off)')

    p = _sub(sub, "apply", "apply profile/fan map (dry-run default; --execute writes)",
             "Safety-check then apply. Without --execute only prints the plan.",
             [f'{PROGRAM} apply --profile "Broken GPU Fan"',
              f'{PROGRAM} apply --profile "Broken GPU Fan" --execute',
              f"{PROGRAM} apply --fans '{{\"1\":255,\"3\":0}}' --execute"],
             cmd_apply)
    _add_json(p)
    _add_execute(p)
    p.add_argument("--profile", metavar="NAME", help="profile name")
    p.add_argument("--fans", metavar="JSON",
                   help='fan map, e.g. {"1":255,"3":0}')

    p = _sub(sub, "profiles", "list available profiles",
             "List built-in (*) and user profiles.",
             [f"{PROGRAM} profiles", f"{PROGRAM} profiles --json"], cmd_profiles)
    _add_json(p)

    p = _sub(sub, "gui", "launch the tray icon and control window",
             "Start the graphical surface (tray icon + control window). "
             "Runs detached so the CLI returns immediately.",
             [f"{PROGRAM} gui", f"{PROGRAM} gui --panel"], cmd_gui)
    _add_json(p)
    p.add_argument("--panel", action="store_true",
                   help="open the control window immediately")

    p = _sub(sub, "tui", "launch the terminal UI",
             "Start the interactive terminal interface in the foreground.",
             [f"{PROGRAM} tui"], cmd_tui)

    profile = _sub(sub, "profile", "create/read/update/delete profiles",
                   "Save and manage fan profiles, without touching hardware.",
                   ["fanctl profile create Quiet --fans {\"1\":255,\"3\":0}",
                    "fanctl profile list --json"], cmd_profile)
    _add_json(profile)
    prof_sub = profile.add_subparsers(dest="action", metavar="ACTION", required=True)

    def common(ap):
        ap.add_argument("--description", metavar="TEXT",
                        default=config._UNSET,
                        help="profile description; omitted leaves it alone")
        ap.add_argument("--fans", metavar="JSON", help="fans JSON")
        ap.add_argument("--fan", action="append", metavar="N=STATE",
                        default=[], help="fan state, repeatable")
        ap.add_argument("--cpu-state",
                        choices=("off", "low", "full", "auto"),
                        metavar="STATE", help="set fan 1 to this state")
        ap.add_argument("--gpu-state",
                        choices=("off", "low", "full", "auto"),
                        metavar="STATE", help="set fan 3 to this state")
        ap.add_argument("--from-current", "--from-intent",
                        action="store_true",
                        help="start from the currently recorded intent")
        ap.add_argument("--cpu-cap", type=int, metavar="PCT",
                        default=config._UNSET,
                        help="CPU max perf percent 0-100; omitted leaves it alone")
        ap.add_argument("--no-turbo", action="store_true",
                        default=config._UNSET,
                        help="disable turbo in this profile")
        ap.add_argument("--gpu-power-cap", type=int, metavar="WATTS",
                        default=config._UNSET,
                        help="GPU power cap in watts; omitted leaves it alone")

    pc = prof_sub.add_parser("list", help="list profiles")
    pc.set_defaults(action="list")
    _add_json(pc)

    ps = prof_sub.add_parser("show", help="show one profile")
    ps.set_defaults(action="show")
    ps.add_argument("name")
    _add_json(ps)

    pc = prof_sub.add_parser("create", help="create a new profile")
    pc.set_defaults(action="create")
    pc.add_argument("name")
    pc.add_argument("--new-name", help=argparse.SUPPRESS)
    common(pc)
    _add_json(pc)

    pu = prof_sub.add_parser("update", help="update an existing profile")
    pu.set_defaults(action="update")
    pu.add_argument("name")
    pu.add_argument("--new-name", metavar="NAME",
                    help="rename while updating")
    common(pu)
    _add_json(pu)

    pd = prof_sub.add_parser("delete", help="delete a user profile")
    pd.set_defaults(action="delete")
    pd.add_argument("name")
    _add_json(pd)

    pr = prof_sub.add_parser("rename", help="rename a profile")
    pr.set_defaults(action="rename")
    pr.add_argument("name")
    pr.add_argument("new_name")
    _add_json(pr)

    pcop = prof_sub.add_parser("duplicate", help="duplicate a profile")
    pcop.set_defaults(action="duplicate")
    pcop.add_argument("name")
    pcop.add_argument("new_name")
    _add_json(pcop)

    p = _sub(sub, "enforcer", "status | once | restart fan-enforcer.service",
             "Inspect or poke the 1.5s loop holding desired.json against EC reverts.",
             [f"{PROGRAM} enforcer status --json",
              f"{PROGRAM} enforcer once --execute",
              f"{PROGRAM} enforcer restart --execute  # needs root"],
             cmd_enforcer)
    _add_json(p)
    _add_execute(p)
    p.add_argument("action", choices=("status", "once", "restart"),
                   help="what to do")

    p = _sub(sub, "hold", "sample duty over time; fail if it collapses",
             "Exit 4 if shared duty collapses while a fan spins, or bus is mixed 0/nonzero.",
             [f"{PROGRAM} hold --seconds 10",
              f"{PROGRAM} hold --seconds 15 --interval 1.5 --json"], cmd_hold)
    _add_json(p)
    p.add_argument("--seconds", type=float, default=8.0,
                   help="total sample time (default: 8)")
    p.add_argument("--interval", type=float, default=1.0,
                   help="seconds between samples (default: 1)")

    for name, fn, helptext in (
        ("off", cmd_off, "turn fan(s) OFF (shared-PWM safe; refuses CPU off)"),
        ("max", cmd_max, "run fan(s) at FULL speed"),
        ("auto", cmd_auto, "return fan(s) to BIOS automatic control"),
    ):
        p = _sub(sub, name, helptext,
                 helptext + ". Dry-run by default; --execute writes.",
                 [f"{PROGRAM} {name} all",
                  f"{PROGRAM} {name} all --execute",
                  f"{PROGRAM} {name} gpu --execute"], fn)
        _add_json(p)
        _add_execute(p)
        p.add_argument("fan", metavar="FAN",
                       help="index, keyword (left/right/cpu/gpu/...), or all")

    p = _sub(sub, "set", "set raw PWM duty 0-255 (quirk: mid values unreliable)",
             "Raw PWM. On m15 R2 prefer off/max/level. Dry-run default.",
             [f"{PROGRAM} set all 255 --execute"], cmd_set)
    _add_json(p)
    _add_execute(p)
    p.add_argument("fan", metavar="FAN", help="index, keyword, or all")
    p.add_argument("value", type=int, metavar="0-255")

    p = _sub(sub, "level", "discrete EC level 0=off 1=medium 2=full (most reliable)",
             "Thermal cooling device level. Dry-run default.",
             [f"{PROGRAM} level all 2 --execute",
              f"{PROGRAM} level gpu 0 --execute  # refused if CPU at risk"],
             cmd_level)
    _add_json(p)
    _add_execute(p)
    p.add_argument("fan", metavar="FAN", help="index, keyword, or all")
    p.add_argument("level", type=int, choices=(0, 1, 2), metavar="{0,1,2}")

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    argv_list = list(argv if argv is not None else sys.argv[1:])
    visual_aliases = {
        "create-profile": "profile create",
        "add-profile": "profile create",
        "remove-profile": "profile delete",
        "delete-profile": "profile delete",
        "rename-profile": "profile rename",
        "copy-profile": "profile duplicate",
        "duplicate-profile": "profile duplicate",
        "edit-profile": "profile update",
    }
    if argv_list and argv_list[0] in visual_aliases:
        argv_list = visual_aliases[argv_list[0]].split() + argv_list[1:]
    parser = build_parser()
    args = parser.parse_args(argv_list)
    if getattr(args, "debug", False):
        fc_debug.enable()
        fc_debug.debug("fanctl command={cmd} argv={argv}", cmd=getattr(args, "command", None), argv=argv_list)
    if not getattr(args, "command", None):
        parser.print_help(sys.stderr)
        return EX_USAGE
    if args.command == "set" and not (0 <= args.value <= 255):
        parser.error("PWM value must be 0-255")
    if getattr(args, "execute", False) and getattr(args, "dry_run", False):
        parser.error("--execute and --dry-run are mutually exclusive")
    try:
        return int(args.fn(args))
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except OSError:
            pass
        return EX_OK
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
