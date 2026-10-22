# fanlab

The study half of the project. Two pieces:

- **`fanlab.py`** — the importable library. All the logic lives here so it can
  be tested; the notebook calls into it rather than reimplementing it. A
  notebook that cannot be imported is a notebook nobody can check.
- **`fan_study.ipynb`** — the walkthrough. It **executes in CI** (`check.sh` has
  a gate for it), because a notebook that has never run is not a result and its
  claims are the thing that goes stale silently.

## The venv is separate, and it must be

```bash
python3 -m venv .venv-sci
.venv-sci/bin/pip install "numpy<2" "scipy>=1.11" "pandas>=2.0" "pyarrow>=14" \
    pytest nbclient ipykernel nbformat jupyter_client
.venv-sci/bin/pip install -e packages/fanlab
```

`numpy<2` is not optional. The **system** scipy 1.11.4 is compiled against
numpy 1.x and cannot run against the installed numpy 2.5.3 — importing it
raises. So this member must not use the system interpreter or the GUI venv.
This is why `check.sh` runs this member's tests in `.venv-sci` and keeps them
out of the main suite rather than quietly skipping them.

## Running it

```bash
.venv-sci/bin/python -m jupyter lab            # explore
./scripts/check.sh                              # gate, including notebook execution
.venv-sci/bin/python scripts/run_notebook.py packages/fanlab/fan_study.ipynb .
```

## What the analysis is honest about

The dataset collected so far is a **quiet baseline**: the GPU fan is wearing
out, but it is not currently grinding, so there are **no positive labels**. The
notebook therefore establishes *methodology*, not a result, and says so in its
own output.

Two things that came out of actually running it:

**A band-energy fraction does not localise a bearing tone.** The first version
of the extractor summed spectrum energy in a band around each defect frequency
and the notebook claimed it "localises a known injected fault and rejects an
empty band." Executing it disproved that: the injected band read 0.141 and an
empty band 0.263. A band fraction is dominated by the noise floor. The
localising statistic is a **peak-to-median ratio** (~34x separation on the same
synthetic check), and the default band width was narrowed from 40 % to 5 % so
BPFO and BPFI stop overlapping. Both are pinned by tests, including one that
asserts the peak ratio dominates the energy fraction — if that ever stops being
true, the choice needs revisiting.

**MAD collapses to zero on a steady sensor.** `outlier_fraction` used a
median-absolute-deviation test, and MAD is 0 whenever more than half the
samples are identical — which is the *normal* case for a digital temperature
reading. The early return then reported zero outliers, hiding exactly the
transient the function exists to catch. It now falls back to IQR, and failing
that to "differs from the median". Fault injection confirms the test is
load-bearing.

**The tachometer is not trustworthy on this machine.** `rpm1` reads 7100 against
a declared maximum of 3900 on *every* row, so `speed_trusted_mask` returns 0
trusted rows and speed normalisation cannot run at all on this dataset. The
notebook reports that as a limitation rather than pretending the normalisation
step was demonstrated.

## Before a grind detector is credible

1. **Positive labels.** A real, ear-confirmed grind event. A model fit only on
   quiet data has detected nothing.
2. **Real bearing geometry.** `PLACEHOLDER_GEOMETRY` is arbitrary; a real
   bearing has a datasheet ratio set. A model trained on placeholders measures
   nothing about this fan.
3. **Spectral data at collection time.** The collector stores scalar features
   and discards PCM, so the CSV alone cannot support defect-frequency analysis.
   Either store a small spectral summary in the row, or re-capture.
4. **Multiple days.** The unit of split must be the run, forward in time.
   Adjacent ticks are autocorrelated, so a random row split leaks the same
   acoustic state into train and test and inflates accuracy.
5. **A held-out grind event to score against.** A predictor never scored
   against a real event is a hypothesis.
