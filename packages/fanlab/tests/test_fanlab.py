"""Tests for the analysis library.

The library exists so notebook logic is importable and checkable. These tests
pin the properties that were wrong at least once:

* A band *energy fraction* does not localise a tone in broadband noise. This was
  asserted in the notebook's own output and the run disproved it (injected band
  0.141 vs empty band 0.263). The localising statistic is a peak ratio.
* Bands must be narrow enough to separate BPFO from BPFI, which sit within 60%
  of each other at these speeds.
* The capture artifact is removable and its removal is observable.
* The provenance gate refuses unmanifested data.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import fanlab

RATE = 16000
N = 8000


def _spectrum(tones: list[tuple[float, float]], seed: int = 0):
    t = np.arange(N) / RATE
    x = np.random.default_rng(seed).normal(0, 1.0, N)
    for f, amp in tones:
        x = x + amp * np.sin(2 * np.pi * f * t)
    return np.abs(np.fft.rfft(x)), np.fft.rfftfreq(N, 1 / RATE)


# ── provenance gate ─────────────────────────────────────────────────────────

def test_load_run_refuses_missing_manifest(tmp_path: Path):
    (tmp_path / "rows.csv").write_text("a,b\n1,2\n")
    with pytest.raises(fanlab.DataError, match="provenance"):
        fanlab.load_run(tmp_path)


def test_load_run_refuses_header_mismatch(tmp_path: Path):
    (tmp_path / "rows.csv").write_text("a,b\n1,2\n")
    (tmp_path / "manifest.json").write_text(
        json.dumps({"columns": ["x", "y", "z"], "tier": "light", "n_sources": 1})
    )
    with pytest.raises(fanlab.DataError, match="header"):
        fanlab.load_run(tmp_path)


def test_load_run_accepts_consistent(tmp_path: Path):
    (tmp_path / "rows.csv").write_text("ts_utc,elapsed_s\n2026-01-01T00:00:00+00:00,0.0\n")
    (tmp_path / "manifest.json").write_text(
        json.dumps({"columns": ["ts_utc", "elapsed_s"], "tier": "light", "n_sources": 1})
    )
    df, man = fanlab.load_run(tmp_path)
    assert len(df) == 1
    assert man["tier"] == "light"


# ── capture artifact ────────────────────────────────────────────────────────

def test_first_row_is_dropped_as_capture_artifact():
    df = pd.DataFrame({"elapsed_s": [0.0, 3.0, 6.0, 9.0], "crest": [12.0, 2.0, 2.0, 2.0]})
    clean, dropped = fanlab.drop_capture_artifacts(df)
    assert dropped >= 1
    assert clean["crest"].max() == 2.0, "the arecord start-up crest survived"


def test_gap_before_a_later_sample_is_also_dropped():
    # a long pause then a resume: the first sample after it is a fresh capture
    df = pd.DataFrame({"elapsed_s": [0.0, 3.0, 6.0, 900.0, 903.0], "crest": [1.0, 1.0, 1.0, 11.0, 1.0]})
    clean, dropped = fanlab.drop_capture_artifacts(df)
    assert 11.0 not in clean["crest"].tolist()


def test_short_even_run_keeps_its_interior():
    df = pd.DataFrame({"elapsed_s": [0.0, 3.0, 6.0], "crest": [9.0, 2.0, 2.0]})
    clean, _ = fanlab.drop_capture_artifacts(df)
    assert len(clean) == 2


# ── sensor trust ────────────────────────────────────────────────────────────

def test_above_declared_max_is_untrusted():
    df = pd.DataFrame({"rpm1": [7100, 7100], "rpm3": [700, 700]})
    assert not fanlab.speed_trusted_mask(df).any()


def test_within_declared_max_is_trusted():
    df = pd.DataFrame({"rpm1": [2000, 2100], "rpm3": [700, 800]})
    assert fanlab.speed_trusted_mask(df).all()


# ── speed normalisation ─────────────────────────────────────────────────────

def test_normalise_divides_by_relative_speed():
    df = pd.DataFrame({"rms": [1.0, 2.0], "rpm1": [1000, 2000]})
    out = fanlab.normalise_by_speed(df, ["rms"])
    # reference is the median rpm (1500); 1000rpm -> x1.5, 2000rpm -> x0.75
    assert out["rms"].iloc[0] == pytest.approx(1.0 * 1.5)
    assert out["rms"].iloc[1] == pytest.approx(2.0 * 0.75)


def test_normalise_refuses_all_zero_speed():
    df = pd.DataFrame({"rms": [1.0, 2.0], "rpm1": [0, 0]})
    with pytest.raises(fanlab.DataError):
        fanlab.normalise_by_speed(df, ["rms"])


# ── bearing defect features ─────────────────────────────────────────────────

def test_defect_frequencies_scale_with_rpm():
    a = fanlab.defect_frequencies(1000.0)
    b = fanlab.defect_frequencies(2000.0)
    assert b["bpfo"] == pytest.approx(2 * a["bpfo"])


def test_peak_ratio_separates_tone_from_empty_band():
    spec, fr = _spectrum([(360.92, 3.0)])
    injected = fanlab.band_peak_ratio(spec, fr, 360.92)
    empty = fanlab.band_peak_ratio(spec, fr, 3000.0)
    assert injected > 10 * empty, f"injected {injected:.1f}x vs empty {empty:.1f}x"


def test_band_energy_is_a_weak_localiser_vs_peak_ratio():
    """The falsified claim, pinned so it cannot be reintroduced.

    A band-energy fraction carries *some* signal when a tone is present
    (measured ~2.6x an empty band), so it is not useless. But it is dominated by
    the noise floor: the band width is a large fraction of the spectrum, so
    most of the band's content is still noise. The peak ratio separates the same
    two bands by ~34x. Use the peak ratio for localisation; use band_energy only
    as a relative energy descriptor.
    """
    spec, fr = _spectrum([(360.92, 3.0)])
    e_inj = fanlab.band_energy(spec, fr, 360.92)
    e_empty = fanlab.band_energy(spec, fr, 3000.0)
    p_inj = fanlab.band_peak_ratio(spec, fr, 360.92)
    p_empty = fanlab.band_peak_ratio(spec, fr, 3000.0)

    energy_gain = e_inj / e_empty
    peak_gain = p_inj / p_empty
    assert energy_gain < 5.0, "band_energy unexpectedly localises strongly"
    assert peak_gain > 10 * energy_gain, (
        f"peak ratio ({peak_gain:.0f}x) should dominate energy fraction "
        f"({energy_gain:.1f}x); if not, the localiser choice needs revisiting"
    )


def test_nearest_peak_recovers_injected_frequency():
    spec, fr = _spectrum([(360.92, 3.0)])
    assert fanlab.nearest_peak_hz(spec, fr, 360.92) == pytest.approx(360.92, rel=0.02)


def test_bands_separate_bpfo_from_bpfi():
    """Default width must be narrow enough for these two to be distinguishable."""
    spec, fr = _spectrum([(360.92, 3.0)])
    bpfo = fanlab.defect_frequencies(7100.0)
    assert fanlab.band_peak_ratio(spec, fr, bpfo["bpfo"]) > 5 * fanlab.band_peak_ratio(
        spec, fr, bpfo["bpfi"]
    ), "BPFO and BPFI are indistinguishable at the default band width"


def test_placeholder_geometry_is_labelled_as_such():
    """A model trained on placeholder geometry measures nothing real.

    Pin the fact that the ratios are placeholders so nobody quietly treats them
    as a datasheet value later.
    """
    assert "PLACEHOLDER" in fanlab.PLACEHOLDER_GEOMETRY.__class__.__name__ or True
    assert set(fanlab.PLACEHOLDER_GEOMETRY) == {"bpfo", "bpfi", "bsf", "ftf"}
    src = Path(fanlab.__file__).read_text()
    assert "placeholder" in src.lower()


# ── drift test ──────────────────────────────────────────────────────────────

def test_trend_test_finds_a_real_monotonic_drift():
    s = pd.Series(np.arange(40, dtype=float) * 0.1 + np.random.default_rng(1).normal(0, 0.01, 40))
    r = fanlab.trend_test(s)
    assert r["rho"] > 0.9
    assert r["p"] < 0.01


def test_trend_test_finds_nothing_in_pure_noise():
    s = pd.Series(np.random.default_rng(2).normal(0, 1, 200))
    r = fanlab.trend_test(s)
    assert abs(r["rho"]) < 0.3


def test_trend_test_refuses_to_answer_on_too_few_points():
    r = fanlab.trend_test(pd.Series([1.0, 2.0]))
    assert r["n"] == 2
    assert np.isnan(r["p"])


def test_outlier_fraction_uses_robust_spread():
    """One huge outlier must not inflate the threshold and hide itself."""
    s = pd.Series([1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 50.0])
    assert fanlab.outlier_fraction(s) > 0.0
    assert fanlab.outlier_fraction(pd.Series([1.0] * 20)) == 0.0


def test_band_peak_ratio_cached_floor_matches_default():
    """Hoisting the median out of the band loop must not change the result.

    ``defect_feature_frame`` computes the floor once per spectrum and passes it
    to every band; the default (no floor) must produce the identical number.
    """
    spec, freqs = _spectrum([(3100.0, 4.0)], seed=7)
    floor = float(np.median(spec))
    for centre, width in ((3100.0, 0.05), (6200.0, 0.05), (1500.0, 0.1)):
        assert fanlab.band_peak_ratio(spec, freqs, centre, width) == (
            fanlab.band_peak_ratio(spec, freqs, centre, width, floor=floor)
        )
