# AGENTS.md — fan_control

Dell/Alienware m15 R2 fan control: TUI + GTK GUI + headless **fanctl**.
**VCS:** Git on `master` (primary since the 2026-11-20 migration). Green work =
a git commit in-session; see CHG-025. `fan_control.fossil` and `.fslckout` are
**preserved rollback-only** — do not `fossil commit` here, it would split history
again. The `.venv*` directories are self-contained copies, not symlinks into
`fan-control-pre-migration/`; rebuild with `scripts/dev-setup.sh` if missing.

## Layout

A monorepo: four member projects under `packages/`, one `uv.lock`, one gate.

| Path | Role |
|------|------|
| `packages/fan-control/` | the app: CLI, hardware/EC, intent state, TUI, GTK surfaces |
| `packages/fanviz/` | standalone fan-visualisation component library |
| `packages/fanlab/` | the study stack (`fanlab`) + executed notebook |
| `packages/data-collect/` | consent-gated thermal/perf collector + its applet |
| `packages/fan-control/fan_control/ctl.py` | headless fanctl core (≤1000 lines, GNU-style CLI) |
| `packages/fan-control/fan_control/enforce.py` | the fan daemon (root, `fan-enforcer.service`) |
| `packages/fan-control/fan_control/ec.py` | the EC cooling register: the **only** writer of it |
| `scripts/fanctl` | zero-install bootstrap → `fan_control.ctl:main` |
| `scripts/fan_enforcer.py` | compatibility shim → `fan_control.enforce` (no logic) |
| `scripts/fan_{daemon,adaptive}.py` | older / circuit-breaker helpers |
| `tests/` | repo-level pytest (installer contract, git mirror) |
| `HARDWARE_NOTES.md` | shared-PWM quirks + emergency workflow |

**Two venvs, three members.** `.venv-gui` runs `fan-control`, `fanviz` and
`data-collect`; `.venv-sci` runs `fanlab`, because the system scipy 1.11.4 is
numpy-1.x-compiled and cannot run against numpy 2.x. The workspace declares
the members and pins the versions; the environments that run them stay split.

**The daemon is a module of the package**, and the EC write path has exactly
one implementation.

> **SUPERSEDED 2026-10-22.** This used to read: *"The enforcer is
> deliberately a standalone script, not a module of the package: it is
> installed to `/usr/local/lib/fan-control/` and run from there by a boot-time
> unit, which cannot depend on anything in the encrypted home. Folding it into
> the package is ISS-011 item 1, held behind ISS-010."*
>
> The reason it was folded is the reason it was once separate: there were
> **two** implementations of the EC write path, and they disagreed. The
> control surface (`hardware.apply_fans`) wrote the off-fan's `cur_state=0`
> *after* the on-fan's duty, so `fanctl apply` with the GPU-off profile
> stopped the **CPU fan** on the shared register — while the daemon, which
> had been written to prevent exactly that, did not. The GUI slider tray had
> a third copy, which zeroed the CPU fan when the GPU slider was dragged to 0.
>
> What is true now:
>
> * `fan_control.ec` is the only module that writes the cooling register.
>   `scripts/check_ec_path.py` (a gate) fails if a second one appears, and it
>   reads the AST, so a mention in a docstring is not a write and a path
>   bound to a name and written later *is* one.
> * `fan_control.enforce` is the daemon; `fan-enforcer.service` runs
>   `/opt/fan-control/.venv/bin/python -m fan_control.enforce`, so the code
>   that runs is the code that was installed, and it still lives outside the
>   encrypted home — the boot-time constraint that motivated the split.
> * `scripts/fan_enforcer.py` is a shim that delegates and holds no logic.
>   The installer **removes** the vendored copy at
>   `/usr/local/lib/fan-control/fan_enforcer.py` rather than refreshing it.
>
> The live cutover lands with the next deb install, which has not been
> performed. Until then the vendored copy is still on disk (nothing runs it)
> and the unit still points at it — the transitional state is reported, not
> hidden.

## Fanctl (agent + human)

```bash
fanctl triage              # exit 0 healthy · 3 safety-refused · 4 unhealthy
fanctl status --json
fanctl safety --profile "Broken GPU Fan"   # never writes
fanctl apply  --profile "Broken GPU Fan"   # dry-run; --execute to write
fanctl hold --seconds 12 --interval 1.5
fanctl enforcer status|once|restart
```

- **Dry-run default** for all mutations; `--execute` required.
- **Shared PWM:** duty = max(on fans); never write 0 unless all off;
  GPU-off intent holds CPU duty when shared ≥255.
- Safety refuses CPU fan off (exit 3). Logs: `FANCTL_LOG` or
  `~/.config/fan_control/logs/fanctl.log`.

## Gates before git commit

**One command runs everything:**

```bash
./scripts/check.sh            # ~20s: both test tiers, flake8 (whole package),
                              # import check, mypy, shellcheck + bash -n
./scripts/check.sh --quick    # skip the slow gates
```

The gate is `scripts/check.sh` because the old list named specific files, and
37 findings accumulated in everything it did not mention — including a
`NameError` in a shipped entry point that only fired at startup. It lints the
whole package every time.

**One test runner, deliberately.** PyGObject/XApp/cairo are apt packages while
pytest and the TUI deps are pip installs, so the test venv is built with
`--system-site-packages`:

```bash
python3 -m venv --system-site-packages .venv-gui
.venv-gui/bin/pip install -e ".[dev]" pytest-asyncio
```

Two interpreters meant two runners and two ways for a test to pass on one
machine and fail on another. `.venv` still exists for the TUI, but the gate runs
everything from `.venv-gui`. flake8/mypy come from the sibling
`verizon-router/.venv` (override with `TOOLS_VENV=`).

**The GUI suite never touches the live session.** `check.sh` unsets `DISPLAY`
and `tests/conftest.py` starts a private Xvfb on a free display numbered ≥ 90,
tearing it down afterwards. If Xvfb is absent the GUI tests skip with a reason —
they never fall back to the real display, because that fallback is precisely
the collision this prevents. Three tests assert the isolation itself, so the
guarantee cannot rot.

```bash
.venv-gui/bin/pytest tests/ -q -m "not gui"   # headless, no display needed
.venv-gui/bin/pytest tests/ -q -m gui         # GUI, private Xvfb
```

GUI tests build the real widget tree and drive the real signal handlers, with
a temp intent file, a temp lock and an injected sampler — no test can reach the
EC or change the machine's cooling. They assert wiring and effect, not pixels: a
test that fails on "the theme changed" says nothing, and it cannot catch the
bug class that bit this project, which is a control that renders correctly and
does nothing when clicked.

**Do not verify by driving the GUI by hand.** Clicking the live display and
screenshotting it collides with the desktop and with other agents working on
GUI apps. Assert on behaviour in the suite. If a screenshot is genuinely needed,
capture it under Xvfb and commit it.

```bash
git add path/to/file ... && git commit -m "subject"
```

**Fossil is rollback-only:** `fossil commit` is obsolete here (CHG-025). The old
footgun matters only when inspecting the preserved checkout: open with
`fossil open --force`, **never** `--empty` (unlinked checkout → commit fails with
“open branch named trunk already exists”).

## Ignore (`.fossil-settings/ignore-glob`)

`.venv*/` `build/` `dist/` `*.egg-info/` caches `*.fossil`
`.fslckout` `.env*` `*.enc` `*.key` `*.pem` `nuitka-crash-report.xml`

## Project logs

- `./CHANGES.md` — schema `changes/v1` (project scope only)
- `./ISSUES.md` — schema `issues/v2`
- Host copies (`~/CHANGES.md`, `~/ISSUES.md`) stay host-only.
