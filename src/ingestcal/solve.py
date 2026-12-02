"""Ingest transform solve (ADR 0001).

T maps linear RWG → linear Rec.709 with column vectors (``r ≈ T @ c``), the same convention
as OCIO's MatrixTransform. It is fitted directly in this output direction (never as a forward
matrix that is then inverted): linear least squares to initialise, then ΔE_ITP.
"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from .analyze import PlateMeasurements
from .colorimetry import delta_e_itp, rec709_to_itp
from .sequence import SequenceManifest

FIT_ROLES = ("grey", "colour")


@dataclass(frozen=True)
class SolveResult:
    T: np.ndarray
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
        return (720.0 * (rec709_to_itp(c @ t.reshape(3, 3).T) - target)).ravel()

    T = least_squares(residuals, X.T.ravel(), x_scale="jac").x.reshape(3, 3)

    def report(patches):
        cc, rr = arrays(patches)
        return dict(zip((p.id for p in patches), map(float, delta_e_itp(cc @ T.T, rr))))

    return SolveResult(
        T=T,
        fit_ids=tuple(p.id for p in fit),
        held_out_delta_e_itp=report(held),
        outside_model_delta_e_itp=report(outside),
    )
