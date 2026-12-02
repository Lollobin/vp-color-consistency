"""Step 2 (CLAUDE.md section 8): ``generate`` writes the patch sequence for the UE player.

EXRs are read back with the OpenEXR library directly, not through the writer's code.
"""

import numpy as np
import OpenEXR
import pytest

from ingestcal.cli import main
from ingestcal.generate import WALL_HEIGHT, WALL_WIDTH, write_sequence
from ingestcal.sequence import SequenceConfig, generate_sequence, load_manifest


def read_exr(path):
    with OpenEXR.File(str(path)) as f:
        header = dict(f.header())
        return f.channels()["RGBA"].pixels, header


@pytest.fixture(scope="module")
def manifest():
    return generate_sequence(SequenceConfig(seed=20261202))


@pytest.fixture(scope="module")
def out_dir(tmp_path_factory, manifest):
    out = tmp_path_factory.mktemp("sequence")
    write_sequence(manifest, out)
    return out


def test_alphabetical_file_order_is_played_order(out_dir, manifest):
    files = sorted(p.name for p in out_dir.glob("*.exr"))
    assert len(files) == len(manifest.patches)
    for name, patch in zip(files, manifest.patches):
        assert patch.id in name


def test_patch_exr_holds_exact_reference_in_centred_quarter_square(out_dir, manifest):
    wall_area = WALL_WIDTH * WALL_HEIGHT
    for path, patch in zip(sorted(out_dir.glob("*.exr")), manifest.patches):
        if patch.role == "setup":
            continue
        pixels, header = read_exr(path)
        assert pixels.dtype == np.float16
        assert pixels.shape == (1536, 2560, 4)
        assert header["compression"] == OpenEXR.ZIP_COMPRESSION
        assert np.all(pixels[..., 3] == 1)

        rgb = pixels[..., :3]
        ref = np.asarray(patch.reference, dtype=np.float16)
        np.testing.assert_array_equal(rgb[768, 1280], ref)  # wall centre
        np.testing.assert_array_equal(rgb[0, 0], 0)  # black surround
        if np.any(ref > 0):
            inside = np.all(rgb == ref, axis=-1)
            assert np.all(inside | np.all(rgb == 0, axis=-1)), "only reference and black"
            ys, xs = np.nonzero(inside)
            h, w = np.ptp(ys) + 1, np.ptp(xs) + 1
            assert h == w, "square"
            assert inside.sum() == h * w, "filled rectangle"
            assert abs(h * w / wall_area - 0.25) < 0.01
            assert abs((ys.min() + ys.max()) / 2 - 767.5) <= 0.5
            assert abs((xs.min() + xs.max()) / 2 - 1279.5) <= 0.5


def test_manifest_round_trips(out_dir, manifest):
    assert load_manifest(out_dir / "manifest.json") == manifest


def test_manifest_edited_after_generation_is_refused(out_dir, tmp_path, manifest):
    # Analysis links segments to reference values through the manifest, so a manifest
    # that no longer matches the EXRs that were played must not load silently.
    text = (out_dir / "manifest.json").read_text()
    red = next(p.reference[0] for p in manifest.timed if p.reference[0] > 0)
    assert str(red) in text
    edited = tmp_path / "manifest.json"
    edited.write_text(text.replace(str(red), str(red * 2), 1))
    with pytest.raises(ValueError, match="sequence ID"):
        load_manifest(edited)


def _filled_squares_of(rgb, value, min_side):
    """True if some grey region of exactly ``value`` contains a min_side × min_side block."""
    mask = np.all(rgb == np.float16(value), axis=-1)
    # summed-area table: any window fully inside the mask?
    sat = np.pad(mask.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    k = min_side
    window = sat[k:, k:] - sat[:-k, k:] - sat[k:, :-k] + sat[:-k, :-k]
    return bool(np.any(window == k * k))


@pytest.fixture(scope="module")
def setup_frame(out_dir):
    (path,) = out_dir.glob("0000_setup.exr")
    pixels, header = read_exr(path)
    assert pixels.shape == (1536, 2560, 4) and pixels.dtype == np.float16
    assert header["compression"] == OpenEXR.ZIP_COMPRESSION
    return pixels[..., :3]


@pytest.fixture(scope="module")
def patch_square(out_dir):
    """Square bounds as seen in a played image (the locator), end-exclusive."""
    (path,) = out_dir.glob("0001_start_0_W.exr")
    ys, xs = np.nonzero(read_exr(path)[0][..., 0] > 0)
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def test_setup_frame_shows_mid_grey_exactly_where_patches_play(setup_frame, patch_square):
    x0, y0, x1, y1 = patch_square
    assert np.all(setup_frame[y0:y1, x0:x1] == np.float16(0.18))


def test_setup_frame_has_exposure_helpers_and_clipping_check(setup_frame, manifest):
    assert max(max(p.reference) for p in manifest.timed) == 10.0
    for value in (0.17, 0.19, 10.0):
        assert _filled_squares_of(setup_frame, value, 150), value


def test_setup_frame_has_pixel_checker_border_around_square(setup_frame, patch_square):
    # A 1-px checker only blurs to uniform grey when the camera is defocused.
    x0, y0, x1, y1 = patch_square
    for line in (setup_frame[y0 - 1, x0:x1, 0], setup_frame[y1, x0:x1, 0],
                 setup_frame[y0:y1, x0 - 1, 0], setup_frame[y0:y1, x1, 0]):
        assert line.max() > 0
        assert np.all(line[1:] != line[:-1]), "alternates every pixel"


def test_cli_generate_writes_the_seeded_sequence(tmp_path):
    out = tmp_path / "seq"
    assert main(["generate", "--seed", "7", "--out", str(out)]) == 0
    expected = generate_sequence(SequenceConfig(seed=7))
    assert load_manifest(out / "manifest.json") == expected
    assert len(list(out.glob("*.exr"))) == len(expected.patches)


def test_refuses_to_write_into_a_directory_with_exrs(out_dir, manifest):
    # The UE player plays every EXR in the folder, so stale files would join the sequence.
    with pytest.raises(FileExistsError):
        write_sequence(manifest, out_dir)
