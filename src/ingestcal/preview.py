"""ROI preview: the locator frame with the patch square, central ROI and grid drawn on it,
so the operator can check them (and override the square) before the full analysis.
"""

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .analyze import GRID, locate
from .plate import open_plate
from .sequence import SequenceManifest

COLOURS = {  # legend; later entries are drawn on top
    "grid": (0, 200, 255),
    "roi": (255, 40, 40),
    "detected": (255, 200, 0),  # only drawn when an override replaces it
    "square": (40, 255, 40),
}


@dataclass(frozen=True)
class LocatorPreview:
    image: np.ndarray  # (H, W, 3) uint8: locator Y codes as grey (0…1023 → 0…255) + outlines
    start_frame: int
    square: tuple[int, int, int, int]  # used: override, or else detected (x0, y0, x1, y1, end-exclusive)
    detected_square: tuple[int, int, int, int]
    roi: tuple[int, int, int, int]  # central ROI
    colours: dict = field(default_factory=lambda: dict(COLOURS))


def _outline(img: np.ndarray, rect, colour) -> None:
    x0, y0, x1, y1 = rect
    img[y0, x0:x1] = img[y1 - 1, x0:x1] = colour
    img[y0:y1, x0] = img[y0:y1, x1 - 1] = colour


def locator_preview(
    plate_path: Path,
    manifest: SequenceManifest,
    square: tuple[int, int, int, int] | None = None,
) -> LocatorPreview:
    """``square`` overrides the detected square, exactly as in ``analyze``."""
    layout = locate(open_plate(plate_path), manifest, square)
    grey = np.round(layout.locator_y.astype(np.float64) * 255 / 1023).astype(np.uint8)
    img = np.repeat(grey[..., None], 3, axis=-1)
    gx, gy = layout.grid_x, layout.grid_y
    for r in range(GRID):
        for c in range(GRID):
            _outline(img, (gx[c], gy[r], gx[c + 1], gy[r + 1]), COLOURS["grid"])
    _outline(img, layout.roi, COLOURS["roi"])
    if layout.detected_square != layout.square:
        _outline(img, layout.detected_square, COLOURS["detected"])
    _outline(img, layout.square, COLOURS["square"])
    return LocatorPreview(img, layout.start_frame, layout.square, layout.detected_square, layout.roi)
