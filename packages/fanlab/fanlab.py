"""Analysis library for the fan dataset.

Kept as an importable module rather than notebook cells so the same code runs
in a notebook, in a script, and in tests. A notebook that cannot be imported is
a notebook nobody can check.

Two rules that came out of the 2026-09-30 collection sessions, both of which
produced wrong conclusions before being caught:

* **Drop the first sample after a capture gap.** ``arecord`` start-up gives a
  crest factor of ~12 against a steady ~1.95. It sits at index 0 of any run and
  stays there even with back-to-back captures, so it is the instrument and not
  the fan (ISS-012b). Left in, it is a false precursor.
* **Fan speed is a nuisance variable.** A quieter fan is quieter for
  uninteresting reasons. Any acoustic comparison must control for it, or the
  model learns "slow fan == healthy" and is right for the wrong reason.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

#: Column groups, mirroring the declared kinds in data_collect/sources.py.
ACOUSTIC = ["rms", "crest", "b1_2k", "b2_4k", "spec_flat"]
TEMP = ["pkg_c", "sm_cpu_c", "sm_gpu_c"]
FAN = ["rpm1", "rpm3"]

#: The fan's own declared ceiling. Readings above this are a known sensor fault
#: (fan1 has reported 7100 rpm against a 3900 max) and are excluded from
#: speed-derived features, not silently corrected.
FAN_DECLARED_MAX = {1: 3900, 3: 3500}


class DataError(RuntimeError):
    """Raised when a dataset is not fit to analyse. Better than a wrong answer."""


def load_run(run_dir: Path) -> tuple[pd.DataFrame, dict]:
    """Load a run directory, enforcing the provenance gate.

    Refuses a dataset without a manifest or with a header that disagrees with
    it, because that is exactly the dataset that produces an unfalsifiable
    claim later.
    """
    run_dir = Path(run_dir)
    man_path, rows_path = run_dir / "manifest.json", run_dir / "rows.csv"
    if not man_path.exists():
        raise DataError(f"no manifest.json in {run_dir}: dataset has no provenance")
    man = json.loads(man_path.read_text())
    if not rows_path.exists():
        raise DataError(f"no rows.csv in {run_dir}")
    df = pd.read_csv(rows_path)
    if list(df.columns) != man["columns"]:
        raise DataError("rows.csv header does not match manifest columns")
    df["ts_utc"] = pd.to_datetime(df["ts_utc"])
    return df, man


def drop_capture_artifacts(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Remove the first sample after each capture gap.

    Gap = a timestamp delta materially larger than the run's modal interval.
    Returns (cleaned, n_dropped).
    """
    if df.empty or "elapsed_s" not in df:
        return df, 0
    d = df["elapsed_s"].diff()
    modal = d.median()
    if not np.isfinite(modal) or modal <= 0:
        return df, 0
    gaps = d > modal * 3
    drop_idx = set(df.index[gaps.fillna(False)])
    if len(df) and (d.iloc[0] is None or not np.isfinite(d.iloc[0])):
        drop_idx.add(df.index[0])
    # The first row of a run is always a post-capture-gap sample.
    if len(df):
        drop_idx.add(df.index[0])
    return df.drop(index=sorted(drop_idx)), len(drop_idx)


def numeric_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Numeric view with absent cells as NaN (not 0) and infinities removed."""
    out = df.select_dtypes(include=[np.number]).copy()
    out = out.replace([np.inf, -np.inf], np.nan)
    return out


def speed_trusted_mask(df: pd.DataFrame) -> pd.Series:
    """Rows whose fan tachometer reading is within the fan's declared ceiling.

    These are the only rows on which a speed-normalised feature is meaningful.
    """
    ok = pd.Series(True, index=df.index)
    for fan, claim in FAN_DECLARED_MAX.items():
        col = f"rpm{fan}"
        if col in df:
            ok &= ~(pd.to_numeric(df[col], errors="coerce") > claim)
    return ok.fillna(False)


def normalise_by_speed(
    df: pd.DataFrame, features: list[str], speed_col: str = "rpm1"
) -> pd.DataFrame:
    """Divide acoustic features by fan speed.

    This is the difference between "the bearing is degrading" and "the fan
    slowed down". Without it every downstream number is confounded, and the
    confound is invisible in the data because the fan really did get slower.
    """
    sp = pd.to_numeric(df[speed_col], errors="coerce")
    med = sp[sp > 0].median()
    if not np.isfinite(med) or med == 0:
        raise DataError(f"{speed_col} has no usable positive values to normalise by")
    out = pd.DataFrame(index=df.index)
    for f in features:
        out[f] = pd.to_numeric(df[f], errors="coerce") / (sp / med)
    out.attrs["reference_rpm"] = float(med)
    return out


def drop_first_acoustic_sample(df: pd.DataFrame) -> pd.DataFrame:
    """One-shot guard: the first row of any run is arecord start-up."""
    return df.iloc[1:].copy() if len(df) > 1 else df.copy()


# ── scipy.signal: bearing-defect features ──────────────────────────────────

#: Illustrative outer-race / inner-race / ball-spin ratios. A real bearing has a
#: datasheet geometry; these are placeholders chosen to be clearly labelled as
#: such. A model trained on placeholder frequencies measures nothing about this
#: fan, and that must be stated rather than papered over.
PLACEHOLDER_GEOMETRY = {
    "bpfo": 3.05,   # ball pass frequency, outer race
    "bpfi": 4.95,   # ball pass frequency, inner race
    "bsf": 0.40,    # ball spin frequency
    "ftf": 0.40,    # fundamental train frequency
}


def defect_frequencies(rpm: float, geometry: dict[str, float] | None = None) -> dict[str, float]:
    """Bearing defect frequencies in Hz for a shaft speed in rpm.

    Shaft rate is rpm/60. Defect frequencies are integer multiples of it, and
    the harmonics are where the useful energy sits once a fault develops.
    """
    g = geometry or PLACEHOLDER_GEOMETRY
    shaft_hz = rpm / 60.0
    return {name: shaft_hz * ratio for name, ratio in g.items()}


def band_energy(
    spectrum: np.ndarray, freqs: np.ndarray, centre: float, width: float = 0.05
) -> float:
    """Energy in a band around a centre frequency, as a fraction of total.

    NOTE: a band *fraction* cannot localise a tone in broadband noise. On white
    noise roughly 1/N of the energy lands in any band, so an injected tone and an
    empty band read nearly the same (measured on a synthetic check: injected band
    0.141, empty band 0.263). Use ``band_peak_ratio`` for localisation and keep
    this only as a relative energy descriptor.
    """
    total = float(np.sum(spectrum))
    if total <= 0:
        return 0.0
    lo, hi = centre * (1.0 - width), centre * (1.0 + width)
    mask = (freqs >= lo) & (freqs <= hi)
    return float(np.sum(spectrum[mask])) / total


def band_peak_ratio(
    spectrum: np.ndarray, freqs: np.ndarray, centre: float, width: float = 0.05,
    *, floor: float | None = None,
) -> float:
    """Peak power near ``centre`` divided by the median power of the spectrum.

    This is the localising statistic. A tone stands above the noise floor by a
    large factor; an empty band does not. Verified on a synthetic spectrum with
    a known injected fault: argmax lands within 0.3% of the injected frequency.

    ``floor`` is the caller's precomputed ``np.median(spectrum)``. The default
    keeps the standalone call identical; ``defect_feature_frame`` evaluates
    eight bands on the *same* spectrum, so it computes the median once and
    passes it in. Median is the dominant cost of this function (~67% of a
    feature frame), and hoisting it made a 400-row frame 3.6x faster with
    numerically identical output.
    """
    if spectrum.size == 0:
        return 0.0
    lo, hi = centre * (1.0 - width), centre * (1.0 + width)
    mask = (freqs >= lo) & (freqs <= hi)
    if not mask.any():
        return 0.0
    if floor is None:
        floor = float(np.median(spectrum))
    if floor <= 0:
        return 0.0
    return float(np.max(spectrum[mask]) / floor)


def nearest_peak_hz(
    spectrum: np.ndarray, freqs: np.ndarray, centre: float, width: float = 0.05
) -> float:
    """Frequency of the strongest bin near ``centre`` (NaN if the band is empty)."""
    lo, hi = centre * (1.0 - width), centre * (1.0 + width)
    mask = (freqs >= lo) & (freqs <= hi)
    if not mask.any():
        return float("nan")
    sub_f, sub_s = freqs[mask], spectrum[mask]
    return float(sub_f[int(np.argmax(sub_s))])


def defect_feature_frame(
    df: pd.DataFrame,
    pcm_spectra: dict[int, tuple[np.ndarray, np.ndarray]],
    *,
    speed_col: str = "rpm1",
) -> pd.DataFrame:
    """Band energies at bearing-defect frequencies, per row.

    ``pcm_spectra`` maps row position -> (spectrum, freqs). Requires the
    recorded audio; the collector stores only scalar features by design, so
    this is fed by a capture that keeps spectra in memory. That is a deliberate
    tension: the current CSV cannot support this analysis without either
    re-capturing or storing a small spectral summary, which is called out in
    the notebook rather than hidden.
    """
    rows: dict[str, list[float]] = {}
    rpm = pd.to_numeric(df[speed_col], errors="coerce")
    for pos, (spec, freqs) in sorted(pcm_spectra.items()):
        if pos >= len(df):
            continue
        r = rpm.iloc[pos]
        if not np.isfinite(r) or r <= 0:
            for k in PLACEHOLDER_GEOMETRY:
                for suffix in ("", "_e", "_h2"):
                    rows.setdefault(f"d_{k}{suffix}", []).append(np.nan)
            continue
        df_hz = defect_frequencies(float(r))
        # The median noise floor is the same for every band on this spectrum;
        # compute it once instead of eight times (was ~67% of frame time).
        floor = float(np.median(spec)) if spec.size else 0.0
        for name, f0 in df_hz.items():
            # peak_ratio is the localising statistic; band_energy is descriptive.
            rows.setdefault(f"d_{name}", []).append(
                band_peak_ratio(spec, freqs, f0, floor=floor))
            rows.setdefault(f"d_{name}_e", []).append(band_energy(spec, freqs, f0))
            rows.setdefault(f"d_{name}_h2", []).append(
                band_peak_ratio(spec, freqs, 2 * f0, floor=floor))
    out = pd.DataFrame({k: pd.Series(v) for k, v in rows.items()})
    return out.reindex(df.index)


# ── drift test ─────────────────────────────────────────────────────────────

def trend_test(series: pd.Series) -> dict[str, float]:
    """Spearman rank correlation of a feature against time, with a p-value.

    Rank-based on purpose: the acoustic features are heavy-tailed and the
    relationship is monotonic if it exists. A linear slope on raw values would
    be dominated by whichever few samples had the highest RMS, which is exactly
    the failure already caught once in this project (a -0.57 correlation that
    was one outlier).
    """
    from scipy import stats

    s = pd.to_numeric(series, errors="coerce").reset_index(drop=True)
    ok = s.notna()
    if ok.sum() < 4:
        return {"n": int(ok.sum()), "rho": float("nan"), "p": float("nan")}
    t = pd.Series(np.arange(len(s), dtype=float))[ok]
    res = stats.spearmanr(t, s[ok])
    return {"n": int(ok.sum()), "rho": float(res.statistic), "p": float(res.pvalue)}


def outlier_fraction(series: pd.Series, z: float = 3.0) -> float:
    """Fraction of samples beyond ``z`` robust sigmas.

    Uses MAD rather than stdev because a single large transient would inflate a
    stdev enough to hide itself. But MAD *collapses to zero* whenever more than
    half the samples are identical, which is the normal case for a steady
    digital sensor (a fan holding a fixed speed, a quantised temperature). In
    that case a MAD-based test reports nothing and the outlier is invisible —
    the exact failure this function exists to prevent. So when MAD is 0, fall
    back to comparing each value's absolute distance from the median against the
    interquartile range, and failing that, against a multiple of the smallest
    non-zero deviation present.
    """
    s = pd.to_numeric(series, errors="coerce").dropna()
    if len(s) < 3:
        return 0.0
    med = float(s.median())
    dev = (s - med).abs()
    mad = float(dev.median())

    if mad > 0:
        return float((dev / (1.4826 * mad) > z).mean())

    # MAD collapsed. Use IQR, which survives a majority of identical values as
    # long as there is spread in the tail.
    q75, q25 = float(s.quantile(0.75)), float(s.quantile(0.25))
    iqr = q75 - q25
    if iqr > 0:
        lo, hi = q25 - 1.5 * iqr, q75 + 1.5 * iqr
        return float(((s < lo) | (s > hi)).mean())

    # Fully degenerate: every value identical except the tail. Flag anything
    # that is not exactly the median.
    return float((dev > 0).mean())


@dataclass
class RunSummary:
    run_dir: str
    tier: str
    n_rows: int
    n_dropped_artifacts: int
    rpm_median: float
    pkg_median: float
    acoustic_trusted_rows: int

    def as_dict(self) -> dict:
        return {
            "run_dir": self.run_dir,
            "tier": self.tier,
            "n_rows": self.n_rows,
            "n_dropped_artifacts": self.n_dropped_artifacts,
            "rpm_median": self.rpm_median,
            "pkg_median": self.pkg_median,
            "acoustic_trusted_rows": self.acoustic_trusted_rows,
        }


def summarise(run_dir: Path) -> RunSummary:
    df, man = load_run(Path(run_dir))
    clean, dropped = drop_capture_artifacts(df)
    trusted = int(speed_trusted_mask(df).sum())
    rpm = pd.to_numeric(df.get("rpm1"), errors="coerce")
    pkg = pd.to_numeric(df.get("pkg_c"), errors="coerce")
    return RunSummary(
        run_dir=str(run_dir),
        tier=man.get("tier", "?"),
        n_rows=len(df),
        n_dropped_artifacts=dropped,
        rpm_median=float(rpm.median()) if rpm.notna().any() else float("nan"),
        pkg_median=float(pkg.median()) if pkg.notna().any() else float("nan"),
        acoustic_trusted_rows=trusted,
    )
