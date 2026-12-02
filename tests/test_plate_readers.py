"""The memmap v210 reader (fast path) must return exactly what ffmpeg decodes (reference)."""

import numpy as np
import pytest

from ingestcal.plate import FfmpegReader, V210MovReader
from ingestcal.sequence import SequenceConfig, generate_sequence
from support.simulator import SimulatedEye, simulate_plate


@pytest.fixture(scope="module")
def plate(tmp_path_factory):
    short = SequenceConfig(seed=3, grey_levels=3, hues=2, saturations=(0.5,), colour_levels=(1.0,), repeats=1)
    # 200 px: not a multiple of 48 (v210 row padding) nor of 6 (partial last group).
    return simulate_plate(generate_sequence(short), SimulatedEye.example(seed=2),
                          tmp_path_factory.mktemp("plates") / "short.mov", width=200, height=112)


def test_memmap_reader_matches_ffmpeg(plate):
    fast, reference = V210MovReader(plate), FfmpegReader(plate)
    assert (fast.width, fast.height, fast.n_frames) == (reference.width, reference.height, reference.n_frames)

    frames = [0, 7, 41, 100, fast.n_frames - 1, 7]  # unsorted, with a repeat
    rows = [111, 0, 56, 57, 3]
    for got, want in zip(fast.read(frames, rows), reference.read(frames, rows), strict=True):
        assert got.dtype == np.uint16
        np.testing.assert_array_equal(got, want)
