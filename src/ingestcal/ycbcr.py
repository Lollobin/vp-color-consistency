"""10-bit Y'CbCr code values → R'G'B' (non-linear, here Log3G10-encoded RWG)."""

from dataclasses import dataclass

import numpy as np

_KR_KB = {"bt709": (0.2126, 0.0722), "bt2020": (0.2627, 0.0593), "bt601": (0.299, 0.114)}


@dataclass(frozen=True)
class DecodeSettings:
    """How the capture's Y'CbCr is decoded. Default BT.709 / legal (CLAUDE.md section 7);
    confirm once against a UE media-texture EXR dump."""

    matrix: str = "bt709"
    range: str = "legal"

    def to_rgb(self, y, cb, cr) -> np.ndarray:
        """Y, Cb, Cr 10-bit codes of equal shape → R'G'B' with a trailing channel axis."""
        y, cb, cr = (np.asarray(a, dtype=np.float64) for a in (y, cb, cr))
        if self.range == "legal":
            yn, cbn, crn = (y - 64) / 876, (cb - 512) / 896, (cr - 512) / 896
        elif self.range == "full":
            yn, cbn, crn = y / 1023, (cb - 512) / 1023, (cr - 512) / 1023
        else:
            raise ValueError(f"unknown range {self.range!r}")
        kr, kb = _KR_KB[self.matrix]
        kg = 1.0 - kr - kb
        r = yn + 2 * (1 - kr) * crn
        b = yn + 2 * (1 - kb) * cbn
        g = (yn - kr * r - kb * b) / kg
        return np.stack([r, g, b], axis=-1)
