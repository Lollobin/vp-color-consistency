"""Step 3 (CLAUDE.md section 8): ``ingestcal analyze`` and ``ingestcal solve`` on both eyes.

Matrix convention in solve.json: column vectors, ``out = T @ in``, linear RWG → linear Rec.709.
"""

import json

import numpy as np
import pytest

from ingestcal.cli import main
from ingestcal.sequence import SequenceConfig, generate_sequence
from support.simulator import SimulatedEye, simulate_plate


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    folder = tmp_path_factory.mktemp("run")
    manifest = generate_sequence(SequenceConfig(seed=20261202))
    (folder / "manifest.json").write_text(manifest.to_json(), encoding="utf-8")
    eyes = {"L": SimulatedEye.example(seed=1), "R": SimulatedEye.example(seed=2)}
    eyes["R"] = SimulatedEye(eyes["R"].camera_matrix @ np.diag([1.04, 1.0, 0.97]), seed=2)
    for name, eye in eyes.items():
        simulate_plate(manifest, eye, folder / f"{name}.mov")
    return folder, eyes


@pytest.fixture(scope="module")
def solved(run):
    folder, _ = run
    assert main(["analyze", "--manifest", str(folder / "manifest.json"),
                 "--plate", f"L={folder / 'L.mov'}", "--plate", f"R={folder / 'R.mov'}",
                 "--out", str(folder / "measurements.json")]) == 0
    assert main(["solve", "--manifest", str(folder / "manifest.json"),
                 "--measurements", str(folder / "measurements.json"),
                 "--out", str(folder / "solve.json")]) == 0
    return json.loads((folder / "solve.json").read_text(encoding="utf-8"))


def test_solve_json_holds_each_eyes_ingest_transform(solved, run):
    _, eyes = run
    for name, eye in eyes.items():
        true_T = np.linalg.inv(eye.reference_to_camera)  # c = A @ r → T = A⁻¹
        np.testing.assert_allclose(np.array(solved["eyes"][name]["T"]), true_T, atol=1e-3)
        assert solved["eyes"][name]["held_out_mean_delta_e_itp"] < 0.1
        assert isinstance(solved["eyes"][name]["scale_ev"], float)
    assert solved["eye_to_eye_mean_delta_e_itp"] < 0.1
    assert "column vectors" in solved["matrix_convention"]


def test_output_files_log_every_setting_that_shapes_the_numbers(solved, run):
    folder, _ = run
    measured = json.loads((folder / "measurements.json").read_text(encoding="utf-8"))
    assert measured["manifest"].endswith("manifest.json")
    assert measured["analysis"] == {"hold_frames": 12, "sampled_frames": 8, "grid": 3, "grid_span": 0.8,
                                    "central_roi_fraction": 0.5}
    assert solved["inputs"]["manifest"].endswith("manifest.json")
    assert solved["inputs"]["measurements"].endswith("measurements.json")
    assert solved["fit"]["roles"] == ["grey", "colour"]
    assert {"loss", "initialisation", "optimiser"} <= set(solved["fit"])


def test_measurements_record_settings_and_square_override(run):
    folder, _ = run
    out = folder / "measurements_override.json"
    assert main(["analyze", "--manifest", str(folder / "manifest.json"),
                 "--plate", f"L={folder / 'L.mov'}", "--plate", f"R={folder / 'R.mov'}",
                 "--square", "R=60,20,120,80", "--out", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["eyes"]["R"]["square"] == [60, 20, 120, 80]
    assert data["eyes"]["R"]["detected_square"] != [60, 20, 120, 80]
    assert data["eyes"]["L"]["square"] == data["eyes"]["L"]["detected_square"]
    assert data["eyes"]["L"]["decode"] == {"matrix": "bt709", "range": "legal"}
    assert data["eyes"]["L"]["plate"].endswith("L.mov")


def test_solve_refuses_measurements_from_another_sequence(run, solved, tmp_path):
    folder, _ = run
    other = tmp_path / "other.json"
    other.write_text(generate_sequence(SequenceConfig(seed=7)).to_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="different patch sequence"):
        main(["solve", "--manifest", str(other), "--measurements", str(folder / "measurements.json"),
              "--out", str(tmp_path / "solve.json")])
