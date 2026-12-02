"""Standalone OCIO config per run (CLAUDE.md section 7, "Output & validation").

Each eye's ingest space goes to the reference space as: Log3G10 decode (``LogCameraTransform``,
inverse direction = log → linear) → linear RWG → ``MatrixTransform T_eye``. OCIO's matrix
convention is column vectors, ``out = M @ in``, the same as ``T``, so ``T`` is written as is
(padded to 4×4, row-major), never transposed or inverted.
"""

import numpy as np
import PyOpenColorIO as ocio

from . import log3g10
from .solve import STANDARD_IDT, StereoSolveResult

REFERENCE_SPACE = "Linear Rec.709 (working)"
STANDARD_IDT_SPACE = "RED Log3G10 RWG (standard IDT)"
OCIO_PROFILE = (2, 0)  # only LogCameraTransform and MatrixTransform: readable by any OCIO 2.x


def ingest_space(eye: str, run_id: str) -> str:
    return f"VRStream {eye} ingest {run_id}"


def _log3g10_decode() -> ocio.LogCameraTransform:
    t = ocio.LogCameraTransform(linSideBreak=[log3g10.LIN_SIDE_BREAK] * 3)
    t.setBase(10.0)
    t.setLogSideSlopeValue([log3g10.LOG_SIDE_SLOPE] * 3)
    t.setLogSideOffsetValue([0.0] * 3)
    t.setLinSideSlopeValue([log3g10.LIN_SIDE_SLOPE] * 3)
    t.setLinSideOffsetValue([log3g10.LIN_SIDE_OFFSET] * 3)
    t.setDirection(ocio.TRANSFORM_DIR_INVERSE)
    return t


def _matrix(T: np.ndarray) -> ocio.MatrixTransform:
    m = np.eye(4)
    m[:3, :3] = T
    return ocio.MatrixTransform(matrix=m.ravel().tolist())


def _log_space(name: str, T: np.ndarray, description: str) -> ocio.ColorSpace:
    cs = ocio.ColorSpace(referenceSpace=ocio.REFERENCE_SPACE_SCENE, name=name, family="VRStream",
                         encoding="log", description=description)
    cs.setTransform(ocio.GroupTransform([_log3g10_decode(), _matrix(T)]),
                    ocio.COLORSPACE_DIR_TO_REFERENCE)
    return cs


def ocio_config(result: StereoSolveResult, run_id: str) -> str:
    cfg = ocio.Config()
    cfg.setMajorVersion(OCIO_PROFILE[0])
    cfg.setMinorVersion(OCIO_PROFILE[1])
    cfg.setDescription(f"VRStream ingest calibration, run {run_id}")
    reference = ocio.ColorSpace(referenceSpace=ocio.REFERENCE_SPACE_SCENE, name=REFERENCE_SPACE,
                                family="VRStream", encoding="scene-linear",
                                description="UE working colour space, linear sRGB/Rec.709 (reference values)")
    cfg.addColorSpace(reference)
    for eye, r in sorted(result.eyes.items()):
        cfg.addColorSpace(_log_space(ingest_space(eye, run_id), r.T,
                                     f"Eye {eye}: Log3G10/RWG -> {REFERENCE_SPACE}, ingest transform T_{eye}"))
    cfg.addColorSpace(_log_space(STANDARD_IDT_SPACE, STANDARD_IDT,
                                 f"Comparison baseline: RED Log3G10/RWG -> {REFERENCE_SPACE}, no wall or mirror knowledge"))
    cfg.setRole(ocio.ROLE_SCENE_LINEAR, REFERENCE_SPACE)
    cfg.setRole(ocio.ROLE_DEFAULT, REFERENCE_SPACE)
    cfg.addDisplayView("None", "Raw", REFERENCE_SPACE)
    cfg.validate()
    return cfg.serialize()
