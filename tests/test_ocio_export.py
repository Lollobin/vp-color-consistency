"""Step 4 (CLAUDE.md section 8): the run's standalone .ocio, checked only through PyOpenColorIO.

Per eye: ``VRStream <eye> ingest <run-id>`` = Log3G10 decode → linear RWG → MatrixTransform T_eye
(column vectors, ``out = T @ in``), referenced to ``Linear Rec.709 (working)``.
"""

import numpy as np
import PyOpenColorIO as ocio
import pytest

from ingestcal.analyze import analyze
from ingestcal.export import REFERENCE_SPACE, STANDARD_IDT_SPACE, ingest_space, ocio_config
from ingestcal.log3g10 import log3g10_encode
from ingestcal.sequence import SequenceConfig, generate_sequence
from ingestcal.solve import solve_eyes
from support.simulator import SimulatedEye, simulate_plate

RUN_ID = "2026-12-02-test"


@pytest.fixture(scope="module")
def manifest():
    return generate_sequence(SequenceConfig(seed=20261202))


@pytest.fixture(scope="module")
def stereo(tmp_path_factory, manifest):
    folder = tmp_path_factory.mktemp("plates")
    eyes = {"L": SimulatedEye.example(seed=1), "R": SimulatedEye.example(seed=2)}
    eyes["R"] = SimulatedEye(eyes["R"].camera_matrix @ np.diag([1.04, 1.0, 0.97]), seed=2)
    measurements = {name: analyze(simulate_plate(manifest, eye, folder / f"{name}.mov",
                                                 width=192, height=108), manifest)
                    for name, eye in eyes.items()}
    return measurements, solve_eyes(measurements, manifest)


@pytest.fixture(scope="module")
def config(stereo):
    _, result = stereo
    cfg = ocio.Config.CreateFromStream(ocio_config(result, RUN_ID))
    cfg.validate()
    return cfg


def apply(config, src, dst, rgb_rows):
    cpu = config.getProcessor(src, dst).getDefaultCPUProcessor()
    out = np.ascontiguousarray(rgb_rows, dtype=np.float32).copy()
    cpu.applyRGB(out)
    return out.astype(np.float64)


@pytest.mark.parametrize("eye", ["L", "R"])
def test_ingest_space_reproduces_held_out_reference_values(config, stereo, manifest, eye):
    measurements, _ = stereo
    held_out = [p for p in manifest.patches if p.held_out and not p.outside_model]
    log_signal = log3g10_encode(np.array([measurements[eye].rgb_by_id[p.id] for p in held_out]))
    ingested = apply(config, ingest_space(eye, RUN_ID), REFERENCE_SPACE, log_signal)
    reference = np.array([p.reference for p in held_out])
    np.testing.assert_allclose(ingested, reference, rtol=5e-3, atol=3e-4)


def test_standard_idt_space_matches_red_and_colour_science(config):
    # RED: 18% grey sits at Log3G10 code 1/3 (the camera exposure reference, CLAUDE.md section 4).
    grey = apply(config, STANDARD_IDT_SPACE, REFERENCE_SPACE, [[1 / 3, 1 / 3, 1 / 3]])
    np.testing.assert_allclose(grey, [[0.18, 0.18, 0.18]], atol=2e-4)

    # Saturated RWG values, encoded and converted independently by colour-science. Its "sRGB"
    # uses the IEC matrix rounded to 4 decimals (2e-4 off); "ITU-R BT.709" is derived from the
    # primaries, like UE's working space.
    import colour
    rwg = np.array([[0.9, 0.1, 0.05], [0.05, 0.6, 0.2], [0.1, 0.05, 2.0]])
    log_signal = colour.models.log_encoding_Log3G10(rwg)
    expected = colour.RGB_to_RGB(rwg, colour.RGB_COLOURSPACES["REDWideGamutRGB"],
                                 colour.RGB_COLOURSPACES["ITU-R BT.709"], chromatic_adaptation_transform=None)
    np.testing.assert_allclose(apply(config, STANDARD_IDT_SPACE, REFERENCE_SPACE, log_signal),
                               expected, rtol=1e-4, atol=1e-5)
