# data_collect — tiered sensor collection for the fan degradation study

Clonable, documented, reviewable. Anyone can run collection for a few hours or
days, produce a dataset with full provenance, and let others evaluate the
methodology, the row quality, the splits, and the cleaning.

> **Read [`CONSENT.md`](CONSENT.md) before running this on any machine.**
> The consent gate is enforced in code, not just documented. Do not run this on
> a computer you do not own or have explicit permission to instrument.

---

## Quick start

**If you use git** (most of the scientific Python ecosystem does):

```bash
git clone <this repo> && cd fan_control
```

**If you have the fossil checkout** — this project is developed under
[fossil](https://fossil-scm.org/) because a single-file repository needs no
daemon and no server. You do not need to learn fossil to use this code:
`scripts/git-mirror.sh` exports the whole history into a plain git repository
that anyone can clone normally.

```bash
./scripts/git-mirror.sh ~/fan_control.git     # git mirror, written outside the checkout
git clone ~/fan_control.git                   # for everyone else
```

The mirror is deliberately kept *outside* the fossil checkout: a `.git`
directory beside `.fslckout` is a dual-VCS tree, and history silently splits
between the two depending on which tool you last ran. The script refuses to
write it inside, and re-running it appends new commits incrementally.

Either route gets you the same tree:

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'

# light tier: temperatures, fan RPM + EC level, throttle counters, load, acoustics
DATA_COLLECT_CONSENT=1 .venv/bin/python -m data_collect.runner \
    --tier light --i-have-permission --interval 5 --duration 3600 --label myrun
```

Verify the install before trusting a long run — it takes a second and catches a
broken environment immediately:

```bash
.venv/bin/python -m data_collect.runner --tier light          # must REFUSE (exit 3)
DATA_COLLECT_CONSENT=1 .venv/bin/python -m data_collect.runner \
    --tier light --i-have-permission --count 3 --label sanity
```

The first command **must print a refusal**. If it collects instead, something is
wrong with the gate and you should stop.

Output lands in `data/collect_<UTC>_<tier>_<label>/`:

| File | Purpose |
|------|---------|
| `rows.csv` | one row per tick, header = the declared schema |
| `manifest.json` | provenance: commit, kernel, machine, tier, consent, full source list with units |
| `status.json` | live status; the Cinnamon applet polls this |

A run without a `manifest.json` is **not analysable** — `validate_dataset()`
refuses it, and you should refuse it too.

---

## Tiers

Tiers are cumulative. Choose the least one that answers your question.

| Tier | Adds | Approx cost |
|------|------|-------------|
| `light` | CPU/GPU/NVMe temps, per-core, fan RPM + pwm + EC level, throttle counters, load, **acoustic features** | ~0.5 s audio per tick |
| `medium` | `nvidia-smi` (util/power/clock/temp), cumulative CPU jiffies, memory available, disk read sectors, uptime | +1 subprocess |
| `full` | **camera frame capture**, wifi link state, bluetooth adapter presence | +1 subprocess, activates `/dev/video0` |

`full` requires `--camera-ok` **in addition to** the general permission flags.
No environment variable unlocks it.

The acoustic signal — the actual subject of the study — is fully captured by
`light`. If you are unsure, use `light` or `medium`.

---

## Row schema and semantics

Every source declares its **kind, unit, tier, and rate in code**
(`sources.py`), and the same declaration produces the CSV header, the manifest,
and the docs. There is no plugin path, so a source that is not declared cannot
run.

Columns are prefixed with provenance:

```
ts_utc, tier, run_id, tick, elapsed_s, <source columns...>
```

Rules that are enforced rather than documented:

- **Absent is not zero.** An unreadable sensor yields an empty cell, so
  "offline" stays distinguishable from "reading is zero".
- **Unavailable sources are declared, not hidden.** If a source needs a binary
  that isn't installed (e.g. `iw` for wifi), the manifest lists it under
  `absent_tools`; missing paths appear under `absent_paths`. A column that can
  never return a value is therefore visible in the provenance record rather
  than looking like a working sensor.
- **Temperatures are degrees C.** hwmon reports millidegrees; the reader
  converts. A raw `50000` in a column declared `degC` is a bug, not a reading.
- **The fan tachometers on this machine are unreliable** — `fan1_input` has
  reported 7100 rpm against its own declared 3900 max. Those rows carry
  `rpm_fault=1`. Do not clean the flag away.
- **The EC cooling level is shared** between the two fans (`lvl1` == `lvl3`).
  This is a hardware fact, not a bug; the manifest records it.
- **Acoustic PCM is never written.** Audio is reduced to scalar features at
  capture time and the buffer is dropped.

### Known artifact you must handle

`arecord` produces a **first-capture warm-up artifact**: crest factor ≈ 12
against a steady ≈ 1.95, at index 0 of any run. Confirmed by capturing
back-to-back with no idle gap — the anomaly stayed at index 0, so it is the
instrument, not the fan (see `ISSUES.md` 012b).

**Drop the first sample after any capture gap** before analysis. A collector
that does not do this will produce a false precursor on its first row.

---

## Splits, cleaning, and imputation (declared up front)

Declared **before** results are seen, so reported accuracy is not a function of
which rows you happened to test on.

- **Unit of split: run, not row.** Rows within a run are highly autocorrelated
  (fan speed barely moves between adjacent ticks). A random row-level split
  leaks the same acoustic state into train and test and inflates accuracy.
  Split by `run_id`, and for a multi-day study hold out entire *days*.
- **Time-based, not random.** For a degradation study the only honest
  evaluation is forward-in-time: train on days 1..k, test on day k+1, and
  report the gap between them. A random split measures nothing about the
  question ("will it grind tomorrow?").
- **Cleaning, in order:**
  1. Drop the first sample after any capture gap (the `arecord` artifact).
  2. Drop rows where `audio_ok` is false — a silent mic is not a quiet fan.
  3. Keep `rpm_fault=1` rows but **exclude them from any feature derived from
     fan speed**; the tachometer value is not trustworthy even when flagged.
  4. Do not drop spikes. Spikes are the signal.
- **Imputation, declared per column.** The default is **no imputation**: empty
  cells stay empty and the pipeline learns to handle missingness. If you do
  impute, add an `*_imputed` companion column so a reviewer can see which
  values were guessed. Never impute an acoustic feature across a gap.
- **Normalisation.** Fan speed is a nuisance variable: a quieter fan is quieter
  for uninteresting reasons. Normalise acoustic features by fan speed *or*
  restrict comparisons to rows within a narrow rpm band, and say which.

---

## The Mint/Cinnamon applet

`packages/data-collect/assets/cinnamon/data-collect@local/` — a Cinnamon applet
that shows when collection is live, its tier, and its sources.

It is a **safety feature first**: if a run is at the `full` tier it can
activate the camera, and a person in the room should be able to see that.

GST compliance, i.e. everything means something:

- **Glyph shape = data category** (🌡 thermal, ✳ fan speed, `)))` acoustic, ⚡
  electrical, ◉ presence). Learn the vocabulary once.
- **Animation period = the collection interval**, read from `status.json`. The
  hazard stripes complete one sweep per sample taken, so the pulse is literally
  the sampling cadence — a real number, not a taste value.
- **Banner text is customisable** (set `custom-warning` in applet settings, e.g.
  `WARNING: SCIENCE!`). Defaults to `COLLECTING`, or `WARNING: SCIENCE!` at
  the `full` tier.
- **The applet reads `status.json` only, never `rows.csv`** — so displaying
  state cannot become a way to read collected data.

Install: copy the directory into `~/.local/share/cinnamon/applets/`, then add
"Data Collect" from Cinnamon's applet list.

---

## Ethical posture

Read `CONSENT.md`. The short version:

- **Never run this on a machine you do not own or have explicit permission to
  instrument.** The `full` tier can photograph someone.
- **No network transmission of any kind.** No source opens a socket.
- **No secrets, no file contents, no command lines, no SSIDs, no MAC addresses,
  no device identifiers.**
- **Share the manifest with any dataset you share.** An unattributed dataset is
  not publishable.

---

## Honest limitations

State these in any writeup; they are not caveats to hide but facts about what
this data can support:

- **One machine, one bearing.** This is a case study, not a population.
- **Positive labels are structurally scarce.** You cannot make a fan fail on
  demand, so grinding examples are rare and irregularly spaced. A model trained
  mostly on quiet data has, in the literal sense, detected nothing.
- **The tachometers are faulty**, so any feature keyed on measured fan speed
  inherits that fault.
- **Temperature is a coarse covariate** for bearing health; the acoustic channel
  is the one carrying the real signal.

---

## Long runs (hours/days)

For a multi-day run use the supervisor, which handles the operational concerns a
bare `--duration 86400` does not:

```bash
DATA_COLLECT_CONSENT=1 .venv/bin/python -m data_collect.long_run start \
    --tier light --interval 5 --hours 72 --label weekend
.venv/bin/python -m data_collect.long_run status
.venv/bin/python -m data_collect.long_run stop
```

`start` runs in the foreground and supervises, so Ctrl-C stops it and always
restores the fan-control posture. Use `&` (or a systemd unit) to background it.

It adds three things worth knowing about:

- **A preflight refusal is fatal.** The script proves the consent gate *refuses*
  before starting a multi-day run. If the gate ever stops refusing, the long run
  does not proceed rather than quietly collecting without permission.
- **SIGTERM is handled by the collector**, so a supervised `stop` finalises
  `status.json` as `active=false` and the applet shows idle. Without this the
  process dies with the status still claiming `active=true`, and the panel shows
  a phantom COLLECTING banner until the next run.
- **Fan-control posture is recorded, and left alone by default.** The enforcer
  writes the EC every 1.5 s to hold the fan profile. That is both the fan's
  operating point and potentially audible coil activity in the acoustic channel,
  so it is part of the experimental condition. Every manifest records
  `fan_control_posture` (enforcer/guard state, EC level, held intent).

  By default the enforcer keeps running. The CPU fan on this machine has reached
  100 °C repeatedly, so removing its cooling to get a marginally cleaner acoustic
  channel is a bad trade for a long unattended run. Use `--stop-fan-control` only
  for a short supervised run where the acoustic baseline matters more than
  throughput.

**Why Python, not bash.** This started as a 172-line shell script and was
rewritten in Python after it produced two real bugs in one afternoon: it invoked
the runner by file path (which fails on relative imports) and it mis-parsed
arguments. Argument handling and string assembly are where shell goes wrong, and
neither failure was obvious at the call site. The Python version gets
`argparse` (self-documenting `--help`), typed `Options`, and is unit-testable.

**Data volume is trivial** — about 190 bytes/row, so ~3 MB/day at a 5 s
interval, ~90 MB for a month.
