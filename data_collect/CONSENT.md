# Data Collection — Ethics, Consent, and Disclosure

**Read this before running anything in `data_collect/`.** This document is the
consent gate. The code refuses to collect without an explicit acknowledgement
(see `consent.py`); this explains what you are agreeing to.

---

## 1. The short version

**Do not run this on a computer you do not own or have explicit permission to
instrument.** This software reads hardware sensors on the machine it runs on
and — at the highest tier — activates the camera and records audio. On a
shared, borrowed, work-owned, or public machine, running it may violate the
owner's policy, the law, or someone's reasonable expectation of privacy.

If you are not the owner, you need the owner's **specific, informed** consent
for the exact tier you intend to run, and you need consent from anyone in
earshot or in frame. "They said the laptop was fine to use" is not that.

---

## 2. What is collected, by tier

The tier is chosen by the operator at run time. Tiers are cumulative.

| Tier | Reads | Does NOT do |
|------|-------|--------------|
| `light` | CPU/GPU/NVMe temperatures, fan RPM + EC level, package throttle counters, load average, acoustic RMS/crest/bands (0.5 s) | no camera, no network, no writes outside `data/` |
| `medium` | `light` + `nvidia-smi` utilisation/power/clocks, per-core temps, process-level CPU/memory, disk I/O counters, uptime, hostname/kernel provenance | no camera, no network |
| `full`  | `medium` + **camera frame capture**, **wifi/BT link state**, **ambient light**, and any user-registered weather source | activates `/dev/video0`; **no audio is transmitted anywhere, ever** |

Anything not in the table is not collected. The collectors are a closed
registry (`sources.py`); there is no plugin path that can silently add a new
sensor.

### The one that needs real thought: `full` and the camera

The camera is included because you asked for the widest possible signal set,
and a "is the lid open / is anyone present" feature genuinely is a useful
covariate. It is also the only source that can photograph a person.

Rules for `full`:

- **Never run `full` in an unattended or shared space.** The indicator applet
  exists so a human can see at a glance that collection is live; that is a
  safety feature, not decoration.
- Frames are written to `data/frames/` and are **not** used for face
  recognition, identification, or biometric matching. They exist as a binary
  "presence vs absent" covariate and for visual inspection of the chassis.
- The default retention is short; see §5.

If you are unsure whether `full` is appropriate, use `medium`. The acoustic
signal — the actual subject of the study — is fully captured by `light`.

---

## 3. What is never collected

- **No network transmission of any kind.** No source in this project opens a
  socket. If you add a weather source it must be a local file or an explicitly
  opt-in subprocess, and that opt-in is its own consent flag.
- **No credentials, keys, or secret material** are read or recorded.
- **No process arguments**, only process names/IDs/CPU/memory. Command lines can
  contain secrets.
- **No file contents, browsing history, keystrokes, or screen contents.**
- **No raw audio leaves the machine.** Audio is reduced to scalar features
  (RMS, crest, band energies, spectral flatness) at capture time; the PCM is
  discarded immediately and never written to disk.
- **No MAC addresses, no SSIDs, no Bluetooth device identifiers** — only link
  state (up/down, signal strength, frequency band) in `full`.

---

## 4. Consent mechanism (enforced in code)

Collection requires all three:

1. `--tier <light|medium|full>` — explicit, no default that is higher than
   `light`.
2. `--i-have-permission` on the command line **and** an environment variable
   `DATA_COLLECT_CONSENT=1`, so a script cannot set it by accident and a
   forgotten flag cannot silently collect.
3. For `full` only, `--camera-ok`, because it is a separate capability from
   "permission to measure temperatures."

Without these the collector prints what it *would* collect and exits non-zero.
There is no `--yes`, no `--force`, and no environment variable that bypasses the
`full` tier.

---

## 5. Retention, storage, and disclosure

- Rows go to `data/collect_<UTC>_<tier>/rows.csv` with a `manifest.json`
  recording fossil commit, kernel, machine, tier, consent flags, and schema
  version. **A run without a manifest is not a result** and is not accepted by
  the analysis pipeline.
- Acoustic features only; no PCM. Camera frames (tier `full`) to
  `data/frames/`, default retention **7 days**, stated in the manifest.
- If you share a dataset, share the manifest with it. A dataset without
  provenance is unusable for a reviewable methodology, and an unattributed
  dataset is not something to publish.

---

## 6. Honest limitations (state these in any writeup)

- **A fan model is not a privacy model.** The thermal/acoustic study says
  nothing about the operator and collects nothing about them. If a dataset from
  this project is ever combined with a source that does touch people, this
  document's guarantees no longer transfer to that combination automatically.
- **The tachometers on this machine lie** (`fan1_input` has reported 7100 rpm
  against a stated 3900 max). The dataset flags these rows; do not "clean" the
  flag away.
- **Small n.** Hours of data on one machine on one bearing is a case study, not
  a population. Do not report it as a general result about fans.
- **Label scarcity is structural.** You cannot make a bearing fail on demand,
  so positive (grinding) examples will be rare and irregularly spaced. Any
  model trained on this must be honest that it may be fitting one machine's
  failure mode.

---

## 7. For reviewers

What to check, in order of importance:

1. **Consent is real.** Try to run the collector without the flags. It should
   refuse and tell you why.
2. **The schema is honest.** Does every column have a declared meaning and
   units? Are the known-bad sensors flagged rather than silently cleaned?
3. **Splits are declared before results are seen** (see `README.md` §Splits),
   so the reported accuracy is not a function of which rows you happened to
   test on.
4. **Imputation is declared.** Where a value was guessed rather than measured,
   is that visible in the row?
5. **Are the "precursor" claims falsifiable?** If the model says it can predict
   an upcoming grind event, is there a held-out grind event it was scored
   against? A detector trained only on quiet data has detected nothing.
