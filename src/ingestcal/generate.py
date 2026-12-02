"""Write a patch sequence as EXRs for the UE player (CLAUDE.md section 7, "Patch sequence v1").

One image per manifest entry, named ``<order:04d>_<id>.exr`` so alphabetical order is
played order. Every image is the full wall raster, RGBA half, ZIP-compressed: a centred
square of about a quarter of the wall area holds the reference value, the surround is 0.
"""

from pathlib import Path

import numpy as np
import OpenEXR
from PIL import Image, ImageDraw, ImageFont

from .sequence import Patch, SequenceManifest

WALL_WIDTH = 2560
WALL_HEIGHT = 1536
# Even side so the square sits exactly centred on the even wall raster; 992² ≈ 25.0% of the wall.
SQUARE_SIDE = 992


def square_bounds() -> tuple[int, int, int, int]:
    """Patch square as ``(x0, y0, x1, y1)``, end-exclusive, in wall pixels."""
    x0 = (WALL_WIDTH - SQUARE_SIDE) // 2
    y0 = (WALL_HEIGHT - SQUARE_SIDE) // 2
    return x0, y0, x0 + SQUARE_SIDE, y0 + SQUARE_SIDE


def patch_filename(patch: Patch) -> str:
    return f"{patch.order:04d}_{patch.id}.exr"


def _blank() -> np.ndarray:
    image = np.zeros((WALL_HEIGHT, WALL_WIDTH, 4), dtype=np.float16)
    image[..., 3] = 1
    return image


def patch_image(patch: Patch) -> np.ndarray:
    image = _blank()
    x0, y0, x1, y1 = square_bounds()
    image[y0:y1, x0:x1, :3] = np.asarray(patch.reference, dtype=np.float16)
    return image


# Setup frame (shown paused before the start marker). Wall pixels, end-exclusive boxes.
HELPER_SIDE = 200
CHECKER_WIDTH = 32  # 1-px checker ring just outside the square
CHECKER_VALUE = 1.0
TEXT_VALUE = 0.5
TEXT_SIZE = 30
EXPOSURE_HELPERS = (0.17, 0.19)


def setup_checklist(manifest: SequenceManifest) -> list[str]:
    c = manifest.config
    return [
        f"VRStream ingest calibration  |  {manifest.sequence_id}  |  hold {c.hold_frames} frames @ {c.fps} fps",
        "[ ] Wall warmed up, room dark, practical lights off",
        "[ ] Both eyes: Log3G10 / RWG SDI bypass, settings locked and logged",
        "[ ] Square fills 60-70% of vertical FOV",
        "[ ] Centre 0.18 reads 0.333 Log3G10 in false colour (left: top 0.17, bottom 0.19)",
        f"[ ] Right: clipping check {max(max(p.reference) for p in manifest.timed):g} not clipped",
        "[ ] Checker border blurred to flat grey (defocused, no moire)",
        "[ ] Record both eyes 1080p60 v210, then play",
    ]


def _text_mask(lines: list[str], width: int, height: int) -> np.ndarray:
    canvas = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=TEXT_SIZE)
    text = "\n".join(lines)
    left, top, right, bottom = draw.multiline_textbbox((0, 0), text, font=font, spacing=6)
    if right > width or bottom > height:
        raise ValueError(f"setup text needs {right}x{bottom} px, band is {width}x{height}")
    draw.multiline_text((0, 0), text, fill=255, font=font, spacing=6)
    return np.asarray(canvas) >= 128  # binary, so the frame holds only exact values


def setup_image(manifest: SequenceManifest) -> np.ndarray:
    image = _blank()
    x0, y0, x1, y1 = square_bounds()
    cy = (y0 + y1) // 2

    # Checker ring first; the square then covers its inner part.
    yy, xx = np.mgrid[y0 - CHECKER_WIDTH:y1 + CHECKER_WIDTH, x0 - CHECKER_WIDTH:x1 + CHECKER_WIDTH]
    image[yy, xx, :3] = (((xx + yy) % 2) * CHECKER_VALUE)[..., None]
    image[y0:y1, x0:x1, :3] = np.asarray(manifest.patches[0].reference, dtype=np.float16)

    # Exposure helpers left of the square, stacked; clipping check right of it.
    hx = (x0 - CHECKER_WIDTH) // 2 - HELPER_SIDE // 2
    for value, top in zip(EXPOSURE_HELPERS, (cy - HELPER_SIDE - 20, cy + 20)):
        image[top:top + HELPER_SIDE, hx:hx + HELPER_SIDE, :3] = value
    clip = max(max(p.reference) for p in manifest.timed)
    cx = (x1 + CHECKER_WIDTH + WALL_WIDTH) // 2 - HELPER_SIDE // 2
    image[cy - HELPER_SIDE // 2:cy + HELPER_SIDE // 2, cx:cx + HELPER_SIDE, :3] = clip

    # Checklist in two columns in the band above the checker ring.
    lines = setup_checklist(manifest)
    half = (len(lines) + 1) // 2
    top, bottom = 30, y0 - CHECKER_WIDTH - 30
    col_width = (WALL_WIDTH - 3 * 60) // 2
    for i, column in enumerate((lines[:half], lines[half:])):
        left = 60 + i * (col_width + 60)
        mask = _text_mask(column, col_width, bottom - top)
        image[top:bottom, left:left + col_width, :3][mask] = TEXT_VALUE
    return image


def _write_exr(path: Path, image: np.ndarray) -> None:
    header = {"compression": OpenEXR.ZIP_COMPRESSION, "type": OpenEXR.scanlineimage}
    OpenEXR.File(header, {"RGBA": image}).write(str(path))


def write_sequence(manifest: SequenceManifest, out_dir: Path) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if any(out_dir.glob("*.exr")):
        raise FileExistsError(f"{out_dir} already holds EXRs; the UE player would play them too")
    for patch in manifest.patches:
        image = setup_image(manifest) if patch.role == "setup" else patch_image(patch)
        _write_exr(out_dir / patch_filename(patch), image)
    (out_dir / "manifest.json").write_text(manifest.to_json(), encoding="utf-8")
