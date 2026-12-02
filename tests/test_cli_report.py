"""Step 4 (CLAUDE.md section 8): ``ingestcal report`` bundles a run into one zip:
the standalone .ocio, the HTML report and the run manifest, plus the inputs they came from.
"""

import io
import json
import zipfile

import numpy as np
import PyOpenColorIO as ocio
import pytest

from ingestcal.cli import main
from ingestcal.sequence import SequenceConfig, generate_sequence
from support.simulator import SimulatedEye, simulate_plate

RUN_ID = "2026-12-02-zoom35"
CAMERA = {
    "L": {"camera": "V-Raptor XE #A", "iso": 800, "shutter_deg": 180, "wb_k": 5600, "tint": 0, "t_stop": 4.0,
          "focal_mm": 35, "nd": 0.0},
    "R": {"camera": "V-Raptor XE #B", "iso": 800, "shutter_deg": 180, "wb_k": 5600, "tint": 0, "t_stop": 2.8,
          "focal_mm": 35, "nd": 0.0},
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    folder = tmp_path_factory.mktemp("run")
    manifest = generate_sequence(SequenceConfig(seed=20261202))
    (folder / "manifest.json").write_text(manifest.to_json(), encoding="utf-8")
    eyes = {"L": SimulatedEye.example(seed=1), "R": SimulatedEye.example(seed=2)}
    eyes["R"] = SimulatedEye(eyes["R"].camera_matrix @ np.diag([1.04, 1.0, 0.97]), seed=2)
    for name, eye in eyes.items():
        simulate_plate(manifest, eye, folder / f"{name}.mov", width=192, height=108)
        (folder / f"cam_{name}.json").write_text(json.dumps(CAMERA[name]), encoding="utf-8")
    m, mf, s = folder / "manifest.json", folder / "measurements.json", folder / "solve.json"
    assert main(["analyze", "--manifest", str(m), "--plate", f"L={folder / 'L.mov'}",
                 "--plate", f"R={folder / 'R.mov'}", "--out", str(mf)]) == 0
    assert main(["solve", "--manifest", str(m), "--measurements", str(mf), "--out", str(s)]) == 0
    out = folder / f"{RUN_ID}.zip"
    assert main(["report", "--manifest", str(m), "--measurements", str(mf), "--solve", str(s),
                 "--camera", f"L={folder / 'cam_L.json'}", "--camera", f"R={folder / 'cam_R.json'}",
                 "--run-id", RUN_ID, "--out", str(out)]) == 0
    return folder, zipfile.ZipFile(out)


def run_manifest(bundle):
    _, z = bundle
    return json.loads(z.read("run_manifest.json"))


def test_bundle_holds_ocio_report_run_manifest_and_inputs(bundle):
    _, z = bundle
    assert set(z.namelist()) == {f"{RUN_ID}.ocio", "report.html", "run_manifest.json",
                                 "inputs/manifest.json", "inputs/measurements.json", "inputs/solve.json",
                                 "inputs/camera_L.json", "inputs/camera_R.json"}
    cfg = ocio.Config.CreateFromStream(z.read(f"{RUN_ID}.ocio").decode("utf-8"))
    cfg.validate()
    names = {cs.getName() for cs in cfg.getColorSpaces()}
    assert {f"VRStream L ingest {RUN_ID}", f"VRStream R ingest {RUN_ID}"} <= names


def test_run_manifest_logs_camera_settings_and_inputs(bundle):
    folder, z = bundle
    rm = run_manifest(bundle)
    assert rm["run_id"] == RUN_ID
    assert rm["sequence_id"] == json.loads(z.read("inputs/manifest.json"))["sequence_id"]
    assert rm["camera_settings"] == CAMERA
    import hashlib
    for name in ("manifest", "measurements", "solve"):
        data = (folder / f"{name}.json").read_bytes()
        assert z.read(f"inputs/{name}.json") == data
        assert rm["inputs"][name]["sha256"] == hashlib.sha256(data).hexdigest()
        assert rm["inputs"][name]["path"].endswith(f"{name}.json")


@pytest.mark.parametrize("eye", ["L", "R"])
def test_run_manifest_logs_validation_through_the_generated_ocio(bundle, eye):
    v = run_manifest(bundle)["validation"]["eyes"][eye]
    # The .ocio, applied by PyOpenColorIO, reproduces the simulated reference values …
    assert v["ocio_held_out_mean_delta_e_itp"] < 0.1
    assert v["ocio_held_out_max_delta_e_itp"] < 0.3
    # … and agrees with the solve's own T·c to float32 precision (lossless OCIO optimisation;
    # relative to the patch's largest channel, since values reach 10).
    assert v["ocio_vs_solve_max_rel_diff"] < 1e-5
    # The standard IDT knows nothing of the tinted, −0.1 EV simulated eye path: clearly worse.
    assert v["standard_idt_held_out_mean_delta_e_itp"] > 1.0
    # Simulated noise is ~1 code value per pixel, averaged over the ROI and 8 frames.
    assert 0.0 < v["noise_floor"]["mean"] < 0.1
    assert set(v["noise_floor"]["by_group"]) == {"repeat_midgrey", "repeat_white", "repeat_orange",
                                                 "repeat_teal", "repeat_violet"}


def test_colorchecker_deviation_from_standard_idt(bundle):
    """Camera value the standard IDT maps to each ColorChecker patch: c = IDT⁻¹ · cc; then
    ΔE_ITP(T · c, cc). Recomputed here with colour-science's ColorChecker, IDT and ΔE_ITP."""
    import colour
    _, z = bundle
    rm = run_manifest(bundle)
    T = np.array(json.loads(z.read("inputs/solve.json"))["eyes"]["L"]["T"])
    checker = colour.CCS_COLOURCHECKERS["ColorChecker24 - After November 2014"]
    bt709, bt2020 = colour.RGB_COLOURSPACES["ITU-R BT.709"], colour.RGB_COLOURSPACES["ITU-R BT.2020"]
    dark_skin = colour.XYZ_to_RGB(colour.xyY_to_XYZ(checker.data["dark skin"]), bt709,
                                  illuminant=checker.illuminant, chromatic_adaptation_transform="Bradford")
    c = colour.matrix_RGB_to_RGB(bt709, colour.RGB_COLOURSPACES["REDWideGamutRGB"]) @ dark_skin

    def ictcp(rgb709):
        return colour.RGB_to_ICtCp(100.0 * colour.matrix_RGB_to_RGB(bt709, bt2020) @ rgb709)

    expected = colour.difference.delta_E_ITP(ictcp(T @ c), ictcp(dark_skin))

    cc = rm["validation"]["eyes"]["L"]["colorchecker_delta_e_itp"]
    assert len(cc) == 24
    assert cc["dark skin"] == pytest.approx(float(expected), rel=1e-4)
    assert rm["validation"]["colorchecker"] == "ColorChecker24 - After November 2014 (colour-science), " \
                                               "Bradford D50 -> D65, Y as published (white ~0.9 = 90 nits)"


def test_run_manifest_logs_eye_summary_and_tool_versions(bundle):
    _, z = bundle
    rm = run_manifest(bundle)
    solved = json.loads(z.read("inputs/solve.json"))
    for eye in ("L", "R"):
        assert rm["validation"]["eyes"][eye]["scale_ev"] == solved["eyes"][eye]["scale_ev"]
    assert rm["validation"]["eye_to_eye_mean_delta_e_itp"] == solved["eye_to_eye_mean_delta_e_itp"]
    assert set(rm["tool_versions"]) == {"ingestcal", "opencolorio", "colour-science", "numpy", "scipy"}


def test_grid_non_uniformity_of_a_uniform_simulated_square_is_flat(bundle):
    for eye in ("L", "R"):
        grid = np.array(run_manifest(bundle)["validation"]["eyes"][eye]["grid_relative_luminance"])
        assert grid.shape == (3, 3)
        assert grid[1, 1] == 1.0
        np.testing.assert_allclose(grid, 1.0, atol=2e-3)


def test_html_report_shows_the_key_numbers(bundle):
    _, z = bundle
    html = z.read("report.html").decode("utf-8")
    rm = run_manifest(bundle)
    solved = json.loads(z.read("inputs/solve.json"))
    assert RUN_ID in html and rm["sequence_id"] in html
    assert f"{rm['validation']['eye_to_eye_mean_delta_e_itp']:.3f}" in html
    for eye in ("L", "R"):
        v = rm["validation"]["eyes"][eye]
        assert f"{v['scale_ev']:+.3f} EV" in html
        for key in ("ocio_held_out_mean_delta_e_itp", "standard_idt_held_out_mean_delta_e_itp"):
            assert f"{v[key]:.3f}" in html
        assert f"{v['noise_floor']['mean']:.3f}" in html
        assert f"{solved['eyes'][eye]['T'][0][1]:.6f}" in html  # T, row 0 column 1
        assert CAMERA[eye]["camera"] in html


@pytest.mark.parametrize("run_id", ["", "has space", "../escape", "a/b"])
def test_rejects_run_ids_that_are_not_plain_names(bundle, run_id, tmp_path):
    folder, _ = bundle
    with pytest.raises(SystemExit):
        main(["report", "--manifest", str(folder / "manifest.json"),
              "--measurements", str(folder / "measurements.json"), "--solve", str(folder / "solve.json"),
              "--camera", f"L={folder / 'cam_L.json'}", "--camera", f"R={folder / 'cam_R.json'}",
              "--run-id", run_id, "--out", str(tmp_path / "x.zip")])
