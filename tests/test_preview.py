"""Step 5 (CLAUDE.md section 8): the ROI preview behind the Streamlit Analyse page.

``locator_preview`` finds the locator frame (first white start marker) and draws the patch
square, central ROI and 3×3 grid on it, so the operator can check them, and override the
square if needed, before running the full analysis.

The simulator puts the square at side = round(0.65·216) = 140 (even), x0 = (384 − 140)//2 + 7
= 129, y0 = (216 − 140)//2 − 3 = 35 → (129, 35, 269, 175), end-exclusive.
"""

import numpy as np
import pytest

from ingestcal.analyze import analyze
from ingestcal.preview import locator_preview
from ingestcal.sequence import SequenceConfig, generate_sequence
from support.simulator import SimulatedEye, simulate_plate

SHORT = SequenceConfig(seed=5, grey_levels=4, hues=3, saturations=(0.5,), colour_levels=(1.0,), repeats=1)
TRUE_SQUARE = (129, 35, 269, 175)


@pytest.fixture(scope="module")
def manifest():
    return generate_sequence(SHORT)


@pytest.fixture(scope="module")
def plate(tmp_path_factory, manifest):
    return simulate_plate(manifest, SimulatedEye.example(seed=3), tmp_path_factory.mktemp("plates") / "p.mov",
                          width=384, height=216)


@pytest.fixture(scope="module")
def preview(plate, manifest):
    return locator_preview(plate, manifest)


def test_preview_finds_the_square_and_the_rois_analyze_will_use(preview, plate, manifest):
    assert preview.detected_square == TRUE_SQUARE
    assert preview.square == TRUE_SQUARE
    measured = analyze(plate, manifest)
    assert preview.start_frame == measured.start_frame
    assert preview.roi == measured.roi


def test_image_shows_the_locator_with_square_roi_and_grid_outlined(preview):
    # Outlines lie on the rectangles' own edge pixels (end-exclusive → last pixel is x1 − 1).
    # Central ROI = inner 50%: inset int(140·0.25) = 35 → (164, 70, 234, 140).
    # Grid cells over the inner 80%: x edges 129 + 140·(0.1 + 0.8k/3) → 143, 180, 218, 255;
    # y edges 35 + 140·(…) → 49, 86, 124, 161.
    img = preview.image
    colour = preview.colours
    assert img.shape == (216, 384, 3) and img.dtype == np.uint8
    assert preview.roi == (164, 70, 234, 140)

    for y, x in [(35, 199), (174, 199), (105, 129), (105, 268)]:  # square: top, bottom, left, right
        assert tuple(img[y, x]) == colour["square"]
    for y, x in [(70, 199), (139, 199), (105, 164), (105, 233)]:
        assert tuple(img[y, x]) == colour["roi"]
    for y, x in [(55, 143), (55, 180), (55, 218), (55, 254), (49, 150), (86, 150), (160, 150)]:
        assert tuple(img[y, x]) == colour["grid"]

    centre, surround = img[105, 199], img[5, 5]  # the locator itself, shown as grey
    assert centre[0] == centre[1] == centre[2] and surround[0] == surround[1] == surround[2]
    assert centre[0] > surround[0] + 100


def test_override_moves_square_and_roi_and_still_shows_the_detection(plate, manifest):
    # Left third of the true square: x 129 … 175. ROI inset int(46·0.25) = 11 → x 140 … 164.
    override = (129, 35, 175, 175)
    p = locator_preview(plate, manifest, square=override)
    assert p.square == override and p.detected_square == TRUE_SQUARE
    assert p.roi == (140, 70, 164, 140)
    assert tuple(p.image[105, 174]) == p.colours["square"]  # override's right edge
    assert tuple(p.image[105, 268]) == p.colours["detected"]  # detected square's right edge
    assert tuple(p.image[105, 163]) == p.colours["roi"]


def test_invalid_override_is_refused(plate, manifest):
    with pytest.raises(ValueError, match="square"):
        locator_preview(plate, manifest, square=(300, 50, 400, 150))  # beyond the 384 px frame
