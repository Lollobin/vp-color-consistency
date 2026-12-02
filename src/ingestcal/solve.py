"""Ingest transform solve (ADR 0001).

T maps linear RWG → linear Rec.709 with column vectors (``r ≈ T @ c``), the same convention
as OCIO's MatrixTransform. It is fitted directly in this output direction (never as a forward
matrix that is then inverted): linear least squares to initialise, then ΔE_ITP.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from .analyze import PlateMeasurements
from .colorimetry import REC709_LUMINANCE, delta_e_itp, rec709_to_itp, rgb_to_rgb_matrix
from .sequence import SequenceManifest

FIT_ROLES = ("grey", "colour")
STANDARD_IDT = rgb_to_rgb_matrix("rwg", "rec709")  # linear RWG → linear Rec.709, column vectors


FIT_SETTINGS = {
    "roles": list(FIT_ROLES),
    "excluded": "held_out, outside_model",
    "initialisation": "linear least squares, row vectors c_row @ X = r_row, T = X^T",
    "loss": "sum of (720 * (dI, dT, dP))^2, i.e. sum of dE_ITP^2 (BT.2124, 1.0 = 100 nits)",
    "optimiser": "scipy.optimize.least_squares, x_scale='jac'",
}


def ingest(c: np.ndarray, T: np.ndarray) -> np.ndarray:
    """Apply T to measurements stored as rows (N, 3): row-wise ``T @ c``, i.e. ``c @ T.T``."""
    return np.asarray(c) @ T.T


@dataclass(frozen=True)
class SolveResult:
    T: np.ndarray
    scale_ev: float  # log2 Y(T·c) / Y(STANDARD_IDT·c) on the measured greys; < 0: ingest darkens
    fit_ids: tuple[str, ...]
    held_out_delta_e_itp: dict[str, float]
    outside_model_delta_e_itp: dict[str, float]

    @property
    def held_out_mean_delta_e_itp(self) -> float:
        return float(np.mean(list(self.held_out_delta_e_itp.values())))


def solve(measurements: PlateMeasurements, manifest: SequenceManifest) -> SolveResult:
    if measurements.sequence_id != manifest.sequence_id:
        raise ValueError("measurements belong to a different patch sequence")

    def arrays(patches):
        c = np.array([measurements.rgb_by_id[p.id] for p in patches]).reshape(-1, 3)
        r = np.array([p.reference for p in patches]).reshape(-1, 3)
        return c, r

    fit = [p for p in manifest.patches
           if p.role in FIT_ROLES and not p.held_out and not p.outside_model]
    held = [p for p in manifest.patches
            if p.role in FIT_ROLES and p.held_out and not p.outside_model]
    outside = [p for p in manifest.patches if p.outside_model]

    c, r = arrays(fit)
    # Row-vector least squares c_row @ X ≈ r_row, so T = Xᵀ (column-vector convention).
    X, *_ = np.linalg.lstsq(c, r, rcond=None)
    target = rec709_to_itp(r)

    def residuals(t):
        return (720.0 * (rec709_to_itp(ingest(c, t.reshape(3, 3))) - target)).ravel()

    T = least_squares(residuals, X.T.ravel(), x_scale="jac").x.reshape(3, 3)

    def report(patches):
        cc, rr = arrays(patches)
        return dict(zip((p.id for p in patches), map(float, delta_e_itp(ingest(cc, T), rr))))

    # Per-eye scale relative to the standard IDT, evaluated in the measured grey direction.
    grey = np.array([measurements.rgb_by_id[p.id] for p in fit if p.role == "grey"]).sum(axis=0)
    scale_ev = float(np.log2((REC709_LUMINANCE @ T @ grey) / (REC709_LUMINANCE @ STANDARD_IDT @ grey)))

    return SolveResult(
        T=T,
        scale_ev=scale_ev,
        fit_ids=tuple(p.id for p in fit),
        held_out_delta_e_itp=report(held),
        outside_model_delta_e_itp=report(outside),
    )


@dataclass(frozen=True)
class NoiseFloor:
    by_group: dict[str, float]  # repeat group → mean pairwise ΔE_ITP between its ingested repeats
    mean: float  # mean over groups


def noise_floor(measurements: PlateMeasurements, manifest: SequenceManifest, T: np.ndarray) -> NoiseFloor:
    """Repeatability within a run: repeat patches grouped by reference value, ingested with T
    (column vectors), mean pairwise ΔE_ITP within each group."""
    groups: dict[tuple[float, ...], list[str]] = {}
    for p in manifest.patches:
        if p.role == "repeat":
            groups.setdefault(p.reference, []).append(p.id)
    by_group = {}
    for ids in groups.values():
        c = ingest(np.array([measurements.rgb_by_id[pid] for pid in ids]), T)
        i, j = np.triu_indices(len(ids), k=1)
        by_group[ids[0].rsplit("_", 1)[0]] = float(np.mean(delta_e_itp(c[i], c[j])))
    return NoiseFloor(by_group=by_group, mean=float(np.mean(list(by_group.values()))))


@dataclass(frozen=True)
class StereoSolveResult:
    eyes: dict[str, SolveResult]
    eye_to_eye_delta_e_itp: dict[str, float]  # held-out patches: T_L·c_L vs T_R·c_R

    @property
    def eye_to_eye_mean_delta_e_itp(self) -> float:
        return float(np.mean(list(self.eye_to_eye_delta_e_itp.values())))


def solve_eyes(measurements: dict[str, PlateMeasurements], manifest: SequenceManifest) -> StereoSolveResult:
    """Solve L and R independently, then compare their ingested held-out patches."""
    if set(measurements) != {"L", "R"}:
        raise ValueError(f"expected eyes L and R, got {sorted(measurements)}")
    eyes = {name: solve(m, manifest) for name, m in measurements.items()}
    held = list(eyes["L"].held_out_delta_e_itp)

    def ingested(name):
        c = np.array([measurements[name].rgb_by_id[pid] for pid in held]).reshape(-1, 3)  # rows
        return ingest(c, eyes[name].T)

    eye_to_eye = dict(zip(held, map(float, delta_e_itp(ingested("L"), ingested("R")))))
    return StereoSolveResult(eyes=eyes, eye_to_eye_delta_e_itp=eye_to_eye)


def load_solve(path) -> tuple[str, StereoSolveResult]:
    """Read a solve.json written by ``solve``: (sequence ID, result)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    eyes = {
        name: SolveResult(
            T=np.array(e["T"]),
            scale_ev=e["scale_ev"],
            fit_ids=tuple(e["fit_ids"]),
            held_out_delta_e_itp=e["held_out_delta_e_itp"],
            outside_model_delta_e_itp=e["outside_model_delta_e_itp"],
        )
        for name, e in data["eyes"].items()
    }
    return data["sequence_id"], StereoSolveResult(eyes=eyes, eye_to_eye_delta_e_itp=data["eye_to_eye_delta_e_itp"])


def stereo_to_json(result: StereoSolveResult, sequence_id: str, manifest_path, measurements_path) -> str:
    eyes = {
        name: {
            "T": r.T.tolist(),
            "scale_ev": r.scale_ev,
            "held_out_mean_delta_e_itp": r.held_out_mean_delta_e_itp,
            "held_out_delta_e_itp": r.held_out_delta_e_itp,
            "outside_model_delta_e_itp": r.outside_model_delta_e_itp,
            "fit_ids": list(r.fit_ids),
        }
        for name, r in result.eyes.items()
    }
    return json.dumps({
        "sequence_id": sequence_id,
        "inputs": {"manifest": str(manifest_path), "measurements": str(measurements_path)},
        "fit": FIT_SETTINGS,
        "matrix_convention": "column vectors: out = T @ in; in = linear RWG, out = linear Rec.709 (working)",
        "scale_ev_convention": "log2 Y(T c) / Y(standard IDT c) on the measured greys; < 0: ingest darkens",
        "eyes": eyes,
        "eye_to_eye_mean_delta_e_itp": result.eye_to_eye_mean_delta_e_itp,
        "eye_to_eye_delta_e_itp": result.eye_to_eye_delta_e_itp,
    }, indent=2)
