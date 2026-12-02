"""Step 1 (CLAUDE.md section 8): synthetic end-to-end ingest calibration.

A simulated eye path with a known reference→camera matrix films the real v1 patch
sequence into a v210 .mov. The tool must recover the ingest transform and reproduce
the reference values of the held-out patches.

Matrix convention throughout: column vectors, ``out = M @ in`` (as OCIO MatrixTransform).
"""

import numpy as np
import pytest

from ingestcal.analyze import SegmentationError, analyze
from ingestcal.sequence import SequenceConfig, generate_sequence
from ingestcal.solve import solve
from support.simulator import SimulatedEye, simulate_plate


@pytest.fixture(scope="module")
def manifest():
    return generate_sequence(SequenceConfig(seed=20261202))


@pytest.fixture(scope="module")
def eye():
    return SimulatedEye.example(seed=1)


@pytest.fixture(scope="module")
def plate(tmp_path_factory, manifest, eye):
    return simulate_plate(manifest, eye, tmp_path_factory.mktemp("plates") / "L.mov", width=192, height=108)


@pytest.fixture(scope="module")
def measurements(plate, manifest):
    return analyze(plate, manifest)


@pytest.fixture(scope="module")
def result(measurements, manifest):
    return solve(measurements, manifest)


def test_recovers_ingest_transform(result, eye):
    # Truth: c = A @ r for in-model patches, so the ingest transform is A⁻¹ (RWG → Rec.709).
    true_T = np.linalg.inv(eye.reference_to_camera)
    np.testing.assert_allclose(result.T, true_T, atol=1e-3)


def test_reproduces_held_out_reference_values(result, measurements, manifest):
    held_out = [p for p in manifest.patches if p.held_out and not p.outside_model]
    assert len(held_out) >= 20

    camera = np.array([measurements.rgb_by_id[p.id] for p in held_out])
    reference = np.array([p.reference for p in held_out])
    ingested = camera @ result.T.T  # row-wise T @ c
    np.testing.assert_allclose(ingested, reference, rtol=3e-3, atol=2e-4)
    assert result.held_out_mean_delta_e_itp < 0.1


def test_dropped_frame_is_detected(tmp_path, manifest, eye):
    # One frame lost in the middle shifts every later patch: the end marker no longer
    # sits where the 12-frame cadence puts it.
    plate = simulate_plate(manifest, eye, tmp_path / "dropped.mov", drop_frame=900)
    with pytest.raises(SegmentationError, match="end marker"):
        analyze(plate, manifest)


def test_reports_but_does_not_fit_outside_model_patches(result, manifest):
    outside = {p.id for p in manifest.patches if p.outside_model}
    assert outside, "sequence must contain outside_model patches"
    assert set(result.outside_model_delta_e_itp) == outside
    # The simulated wall gamut-compresses these, so a correct fit must leave them visibly off.
    assert max(result.outside_model_delta_e_itp.values()) > 3.0
