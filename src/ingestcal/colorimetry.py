"""Colorimetry: RGB↔XYZ matrices from primaries, ACES 1.3 gamut compression, ΔE_ITP.

All matrices act on column vectors: ``out = M @ in``.
"""

import numpy as np

D65 = (0.3127, 0.3290)
ACES_WHITE = (0.32168, 0.33767)

PRIMARIES = {
    "rec709": ((0.640, 0.330), (0.300, 0.600), (0.150, 0.060), D65),
    "bt2020": ((0.708, 0.292), (0.170, 0.797), (0.131, 0.046), D65),
    "rwg": ((0.780308, 0.304253), (0.121595, 1.493994), (0.095612, -0.084589), D65),
    "ap1": ((0.713, 0.293), (0.165, 0.830), (0.128, 0.044), ACES_WHITE),
}

_BRADFORD = np.array(
    [
        [0.8951, 0.2664, -0.1614],
        [-0.7502, 1.7135, 0.0367],
        [0.0389, -0.0685, 1.0296],
    ]
)


def _xy_to_XYZ(xy):
    x, y = xy
    return np.array([x / y, 1.0, (1.0 - x - y) / y])


def rgb_to_xyz_matrix(space: str) -> np.ndarray:
    """Linear RGB → CIE XYZ (Y of white = 1), at the space's own white."""
    r, g, b, w = PRIMARIES[space]
    P = np.column_stack([_xy_to_XYZ(r), _xy_to_XYZ(g), _xy_to_XYZ(b)])
    scale = np.linalg.solve(P, _xy_to_XYZ(w))
    return P * scale


def bradford(src_white, dst_white) -> np.ndarray:
    """XYZ at src_white → XYZ at dst_white (von Kries in Bradford cone space)."""
    s = _BRADFORD @ _xy_to_XYZ(src_white)
    d = _BRADFORD @ _xy_to_XYZ(dst_white)
    return np.linalg.inv(_BRADFORD) @ np.diag(d / s) @ _BRADFORD


def rgb_to_rgb_matrix(src: str, dst: str) -> np.ndarray:
    """Linear src RGB → linear dst RGB, Bradford-adapting if the whites differ."""
    m = rgb_to_xyz_matrix(src)
    src_white, dst_white = PRIMARIES[src][3], PRIMARIES[dst][3]
    if src_white != dst_white:
        m = bradford(src_white, dst_white) @ m
    return np.linalg.inv(rgb_to_xyz_matrix(dst)) @ m


REC709_LUMINANCE = rgb_to_xyz_matrix("rec709")[1]


# --- ACES 1.3 reference gamut compression (operates on ACEScg / AP1 linear) ------------------

RGC_THRESHOLD = np.array([0.815, 0.803, 0.880])  # cyan, magenta, yellow
RGC_LIMIT = np.array([1.147, 1.264, 1.312])
RGC_POWER = 1.2


def rgc_distance(acescg):
    """Per-channel distance from the achromatic axis, as defined by the ACES 1.3 RGC."""
    rgb = np.asarray(acescg, dtype=np.float64)
    ach = rgb.max(axis=-1, keepdims=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        d = np.where(ach != 0, (ach - rgb) / np.abs(ach), 0.0)
    return d


def aces_gamut_compress(acescg):
    """ACES 1.3 reference gamut compression; identity below the thresholds."""
    rgb = np.asarray(acescg, dtype=np.float64)
    ach = rgb.max(axis=-1, keepdims=True)
    d = rgc_distance(rgb)
    thr, lim, p = RGC_THRESHOLD, RGC_LIMIT, RGC_POWER
    s = (lim - thr) / (((1.0 - thr) / (lim - thr)) ** (-p) - 1.0) ** (1.0 / p)
    over = np.maximum(d - thr, 0.0)
    dc = np.where(d < thr, d, thr + over / (1.0 + (over / s) ** p) ** (1.0 / p))
    return ach - dc * np.abs(ach)


def in_gamut_compression_zone(rec709, margin: float = 0.05):
    """True where a linear Rec.709 value would be touched (within ``margin``) by the RGC.

    Approximation: the wall OCIO applies the RGC after its calibration matrices, which sit
    within a few % of identity (CLAUDE.md section 6); ``margin`` absorbs that.
    """
    acescg = np.asarray(rec709, dtype=np.float64) @ rgb_to_rgb_matrix("rec709", "ap1").T
    return (rgc_distance(acescg) > RGC_THRESHOLD - margin).any(axis=-1)


# --- ΔE_ITP (ITU-R BT.2124), absolute luminance -----------------------------------------------

NITS_PER_UNIT = 100.0  # reference value 1.0 = 100 nits

_LMS_FROM_2020 = np.array([[1688, 2146, 262], [683, 2951, 462], [99, 309, 3688]]) / 4096
_ICTCP_FROM_LMS = np.array([[2048, 2048, 0], [6610, -13613, 7003], [17933, -17390, -543]]) / 4096
_M1, _M2 = 2610 / 16384, 2523 / 4096 * 128
_C1, _C2, _C3 = 3424 / 4096, 2413 / 4096 * 32, 2392 / 4096 * 32


def _pq_encode(nits):
    y = np.abs(nits) / 10000.0
    ym = y**_M1
    return np.sign(nits) * ((_C1 + _C2 * ym) / (1.0 + _C3 * ym)) ** _M2


def rec709_to_itp(rec709):
    """Linear Rec.709 (1.0 = 100 nits) → ITP (BT.2124: T = 0.5·Ct)."""
    rgb2020 = np.asarray(rec709, dtype=np.float64) @ rgb_to_rgb_matrix("rec709", "bt2020").T
    lms = _pq_encode(NITS_PER_UNIT * rgb2020 @ _LMS_FROM_2020.T)
    ictcp = lms @ _ICTCP_FROM_LMS.T
    return ictcp * np.array([1.0, 0.5, 1.0])


def delta_e_itp(a_rec709, b_rec709):
    return 720.0 * np.linalg.norm(rec709_to_itp(a_rec709) - rec709_to_itp(b_rec709), axis=-1)
