"""Step 3 (CLAUDE.md section 8): solving both eyes of a run, with per-eye scale and the
eye-to-eye metric (hard goal: held-out mean ΔE_ITP < 1).

L is the tinted example eye. R is a pure-gain eye that sees exactly 2× what the standard
IDT expects: camera c = 2 · M_709→RWG · r for in-model patches (column vectors), so its
ingest transform is M_RWG→709 / 2 and its scale relative to the standard IDT is −1 EV.
"""

import numpy as np
import pytest

from ingestcal.analyze import analyze
from ingestcal.colorimetry import rgb_to_rgb_matrix
from ingestcal.sequence import SequenceConfig, generate_sequence
from ingestcal.solve import solve_eyes
from support.simulator import NDISPLAY_EXPOSURE, SimulatedEye, simulate_plate


@pytest.fixture(scope="module")
def manifest():
    return generate_sequence(SequenceConfig(seed=20261202))


@pytest.fixture(scope="module")
def stereo(tmp_path_factory, manifest):
    folder = tmp_path_factory.mktemp("plates")
    eyes = {
        "L": SimulatedEye.example(seed=1),
        "R": SimulatedEye((2.0 / NDISPLAY_EXPOSURE) * rgb_to_rgb_matrix("rec709", "rwg"), seed=2),
    }
    measurements = {name: analyze(simulate_plate(manifest, eye, folder / f"{name}.mov"), manifest)
                     for name, eye in eyes.items()}
    return solve_eyes(measurements, manifest)


def test_pure_gain_eye_reports_minus_one_ev(stereo):
    assert stereo.eyes["R"].scale_ev == pytest.approx(-1.0, abs=0.01)
    np.testing.assert_allclose(stereo.eyes["R"].T, rgb_to_rgb_matrix("rwg", "rec709") / 2, atol=1e-3)


def test_eye_to_eye_on_held_out_patches(stereo, manifest):
    held_out = {p.id for p in manifest.patches if p.held_out and not p.outside_model}
    e2e = stereo.eye_to_eye_delta_e_itp
    assert set(e2e) == held_out
    assert stereo.eye_to_eye_mean_delta_e_itp < 0.1

    # ΔE_ITP is a Euclidean distance in ITP: eye-to-eye ≤ |L − ref| + |R − ref| per patch.
    left, right = stereo.eyes["L"].held_out_delta_e_itp, stereo.eyes["R"].held_out_delta_e_itp
    for pid in held_out:
        assert e2e[pid] <= left[pid] + right[pid] + 1e-9
