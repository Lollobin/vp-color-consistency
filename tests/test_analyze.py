"""Step 3 (CLAUDE.md section 8): ``analyze`` on plates with spatial non-uniformity.

The simulated square carries a horizontal gain ramp 0.9 → 1.1 from its left to its right
edge. A linear ramp averages to its value at a region's centre, so expected values follow
from geometry alone: gain(u) = 0.9 + 0.2·u, u = 0 … 1 across the square.
"""

import numpy as np
import pytest

from ingestcal.analyze import analyze
from ingestcal.sequence import SequenceConfig, generate_sequence
from support.simulator import SimulatedEye, simulate_plate

SHORT = SequenceConfig(seed=5, grey_levels=4, hues=3, saturations=(0.5,), colour_levels=(1.0,), repeats=1)


def gain(u):
    return 0.9 + 0.2 * u


@pytest.fixture(scope="module")
def manifest():
    return generate_sequence(SHORT)


@pytest.fixture(scope="module")
def plate(tmp_path_factory, manifest):
    return simulate_plate(manifest, SimulatedEye.example(seed=3), tmp_path_factory.mktemp("plates") / "ramp.mov",
                          width=384, height=216, ramp=(0.9, 1.1))


@pytest.fixture(scope="module")
def measurements(plate, manifest):
    return analyze(plate, manifest)


def in_model(manifest):
    return [p for p in manifest.timed if p.role in ("grey", "colour") and not p.outside_model]


def test_grid_reports_non_uniformity_across_the_square(measurements, manifest):
    # Grid = 3×3 cells over the inner 80% of the square: cell-column centres at
    # u = 0.1 + 0.8·(k + 0.5)/3 → 0.2333, 0.5, 0.7667.
    expected = gain(np.array([0.1 + 0.8 * (k + 0.5) / 3 for k in range(3)])) / gain(0.5)
    for p in in_model(manifest):
        grid = measurements.grid_by_id[p.id]  # [row, column, channel], linear RWG
        assert grid.shape == (3, 3, 3)
        relative = grid / grid[1, 1]
        for row in range(3):
            np.testing.assert_allclose(relative[row], np.repeat(expected[:, None], 3, axis=1), atol=4e-3)


def test_central_roi_is_unaffected_by_symmetric_ramp(measurements, manifest):
    # Inner 50% spans u = 0.25 … 0.75: mean gain 1.0, the same as the centre grid cell.
    for p in in_model(manifest):
        np.testing.assert_allclose(measurements.rgb_by_id[p.id], measurements.grid_by_id[p.id][1, 1], rtol=4e-3)


def test_manual_square_override_is_used_and_recorded(plate, manifest, measurements):
    # Override with the left third of the detected square: its central ROI spans
    # u = 1/12 … 3/12 of the true square, mean gain = gain(1/6) relative to gain(0.5) = 1.
    x0, y0, x1, y1 = measurements.square
    override = (x0, y0, x0 + (x1 - x0) // 3, y1)
    overridden = analyze(plate, manifest, square=override)

    assert overridden.square == override
    assert overridden.detected_square == measurements.square
    assert measurements.detected_square == measurements.square  # no override: detection is used
    for p in in_model(manifest):
        np.testing.assert_allclose(overridden.rgb_by_id[p.id] / measurements.rgb_by_id[p.id],
                                   np.full(3, gain(1 / 6) / gain(0.5)), atol=6e-3)


def test_non_v210_plate_falls_back_to_ffmpeg_with_identical_results(tmp_path, manifest, measurements):
    # FFV1 is lossless over the same 10-bit 4:2:2 codes the v210 plate holds, so the fallback
    # reader must reproduce the fast path's measurements exactly.
    plate = simulate_plate(manifest, SimulatedEye.example(seed=3), tmp_path / "ffv1.mov",
                           width=384, height=216, ramp=(0.9, 1.1), codec="ffv1")
    fallback = analyze(plate, manifest)
    assert fallback.square == measurements.square
    for p in manifest.timed:
        np.testing.assert_array_equal(fallback.rgb_by_id[p.id], measurements.rgb_by_id[p.id])


@pytest.mark.parametrize("override", [
    (200, 50, 100, 150),   # inverted x
    (100, 150, 200, 50),   # inverted y
    (300, 50, 400, 150),   # beyond the 384 px frame width
    (-4, 50, 100, 150),    # negative
    (100, 50, 106, 150),   # too narrow for a central ROI of whole chroma pairs
])
def test_invalid_square_override_is_refused(plate, manifest, override):
    with pytest.raises(ValueError, match="square"):
        analyze(plate, manifest, square=override)
