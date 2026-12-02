"""Step 4: repeat-patch noise floor (repeatability within a run).

Per eye, the repeat patches of one reference value are ingested with that eye's T; the floor of
a group is the mean pairwise ΔE_ITP between its repeats, the run floor the mean over groups.
"""

import colour
import numpy as np
import pytest

from ingestcal.analyze import PlateMeasurements
from ingestcal.sequence import SequenceConfig, generate_sequence
from ingestcal.solve import noise_floor
from ingestcal.ycbcr import DecodeSettings


def colour_science_delta_e_itp(a_rec709, b_rec709):
    """Independent ΔE_ITP: colour-science BT.2124, BT.2020 input in cd/m² (1.0 = 100 nits)."""
    to_2020 = colour.matrix_RGB_to_RGB(colour.RGB_COLOURSPACES["ITU-R BT.709"],
                                       colour.RGB_COLOURSPACES["ITU-R BT.2020"])

    def ictcp(rgb):
        return colour.RGB_to_ICtCp(100.0 * to_2020 @ np.asarray(rgb, dtype=float))

    return float(colour.difference.delta_E_ITP(ictcp(a_rec709), ictcp(b_rec709)))


def measurements_of(manifest, rgb_by_id):
    return PlateMeasurements(plate="hand-built", sequence_id=manifest.sequence_id, decode=DecodeSettings(),
                             start_frame=0, square=(0, 0, 16, 16), detected_square=(0, 0, 16, 16),
                             roi=(4, 4, 12, 12), rgb_by_id=rgb_by_id, grid_by_id={})


def test_floor_is_mean_pairwise_delta_e_within_each_repeat_group():
    manifest = generate_sequence(SequenceConfig(seed=20261202))
    repeats = [p for p in manifest.patches if p.role == "repeat"]
    # T = identity, so the "camera" value is the ingested Rec.709 value. Every repeat reads
    # its reference exactly, except mid-grey: two of its four repeats read 2% hot.
    rgb = {p.id: np.array(p.reference) for p in repeats}
    hot = np.full(3, 0.18 * 1.02)
    rgb["repeat_midgrey_2"] = rgb["repeat_midgrey_3"] = hot

    floor = noise_floor(measurements_of(manifest, rgb), manifest, np.eye(3))

    # Pairs {a, a, b, b}: two zero pairs, four a–b pairs → mean = 4d / 6.
    d = colour_science_delta_e_itp(manifest_reference(manifest, "repeat_midgrey_0"), hot)
    assert floor.by_group["repeat_midgrey"] == pytest.approx(4 * d / 6, rel=1e-6)
    assert set(floor.by_group) == {"repeat_midgrey", "repeat_white", "repeat_orange", "repeat_teal",
                                   "repeat_violet"}
    for group in ("repeat_white", "repeat_orange", "repeat_teal", "repeat_violet"):
        assert floor.by_group[group] == 0.0
    assert floor.mean == pytest.approx(4 * d / 6 / 5, rel=1e-6)


def manifest_reference(manifest, pid):
    return next(p.reference for p in manifest.patches if p.id == pid)
