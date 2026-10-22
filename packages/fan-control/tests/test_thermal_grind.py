"""Unit tests for thermal_guard policy and grind_detect scoring/refine."""

from __future__ import annotations

import math
import struct

from fan_control.grind_detect import GrindDetector, acoustic_features, refine
from fan_control.thermal_guard import LEVEL_ACTIONS, Thresholds, level_for_temps


TH = Thresholds(warn_c=90, hot_c=95, crit_c=97, emg_c=99, exit_c=85, hold_s=8)


def test_level_for_temps_steps():
    assert level_for_temps(80, 70, TH) == 0
    assert level_for_temps(90, 70, TH) == 1
    assert level_for_temps(95, 70, TH) == 2
    assert level_for_temps(97, 70, TH) == 3
    assert level_for_temps(99, 70, TH) == 4
    # GPU hotter than CPU still escalates
    assert level_for_temps(80, 99, TH) == 4


def test_level_actions_monotonic_cpu_cap():
    caps = [LEVEL_ACTIONS[i]["max_perf"] for i in range(5)]
    assert caps == sorted(caps, reverse=True)
    assert LEVEL_ACTIONS[0]["no_turbo"] == 0
    assert LEVEL_ACTIONS[4]["no_turbo"] == 1


def test_acoustic_features_on_silence():
    pcm = struct.pack("<200h", *([0] * 200))
    f = acoustic_features(pcm, rate=16000)
    assert f["rms"] == 0.0
    assert f["crest"] == 0.0


def test_acoustic_features_on_impulse():
    # loud impulse then quiet
    samples = [0] * 1600
    samples[100] = 30000
    samples[101] = -30000
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    f = acoustic_features(pcm, rate=16000)
    assert f["crest"] >= 1.0
    assert f["rms"] > 0


def test_detector_score_and_confirm():
    det = GrindDetector(acoustic_threshold=0.4, confirm_count=2, acoustic_weight=0.0)
    # stable high rpm → low rpm score
    s0, g0 = det.feed(7400, None)
    assert g0 is False
    # variance by alternating
    saw_grind = False
    max_s = 0.0
    for rpm in (7400, 1000, 7400, 1000, 7400, 1000, 7400, 1000):
        s, g = det.feed(rpm, None)
        max_s = max(max_s, s)
        saw_grind = saw_grind or g
    assert max_s > 0.3
    assert saw_grind or det.grind_count >= 1


def test_refine_picks_threshold_from_labels():
    rows = [
        {"label": "0", "score": "0.1"},
        {"label": "0", "score": "0.2"},
        {"label": "1", "score": "0.8"},
        {"label": "1", "score": "0.9"},
        {"label": "0", "score": "0.7"},
    ]
    out = refine(rows)
    assert out["n"] == 5
    assert 0.0 <= out["threshold"] <= 1.0
    assert out["f1"] > 0.5


def test_refine_empty():
    assert refine([])["n"] == 0


def test_goertzel_energy_on_sine():
    # feature extraction shouldn't crash on non-empty sine
    rate = 16000
    n = 1600
    pcm = struct.pack(
        f"<{n}h",
        *[
            int(20000 * math.sin(2 * math.pi * 3000 * i / rate))
            for i in range(n)
        ],
    )
    f = acoustic_features(pcm, rate=rate)
    assert f["rms"] > 0
    assert f["band_2_4k"] >= 0
