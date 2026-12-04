"""Plate analysis: find the start marker, lay out the cadence, check it against the end
marker, detect the central ROI from the locator, and average each patch's middle frames.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .log3g10 import log3g10_decode
from .plate import open_plate
from .sequence import END_MARKER, START_MARKER, SequenceManifest
from .ycbcr import DecodeSettings

SAMPLED_FRAMES = 8  # middle frames averaged per patch
CENTRAL_ROI_FRACTION = 0.5  # central ROI = inner 50% of the square in x and in y
GRID = 3  # non-uniformity grid: GRID × GRID cells …
GRID_SPAN = 0.8  # … over the inner 80% of the square (keeps the defocused edge out)
MIN_SQUARE = 16  # px per side, so the central ROI holds whole 4:2:2 chroma pairs


class SegmentationError(RuntimeError):
    pass


@dataclass(frozen=True)
class PlateMeasurements:
    plate: str
    sequence_id: str
    decode: DecodeSettings
    start_frame: int  # first frame of the locator (first white start marker)
    square: tuple[int, int, int, int]  # patch square used: x0, y0, x1, y1 (exclusive), image pixels
    detected_square: tuple[int, int, int, int]  # square found from the locator (= square unless overridden)
    roi: tuple[int, int, int, int]  # central ROI, same convention
    rgb_by_id: dict[str, np.ndarray]  # central-ROI mean, linear RWG, per timed patch
    grid_by_id: dict[str, np.ndarray]  # (row, column, channel) cell means, linear RWG


def _marker_scores(luma: np.ndarray, pattern: str, hold: int) -> np.ndarray:
    """Score per candidate start frame: min over white frames − max over black frames."""
    n = len(luma) - len(pattern) * hold + 1
    if n <= 0:
        return np.full(1, -np.inf)
    win = sliding_window_view(luma, hold)
    wmin, wmax = win.min(axis=1), win.max(axis=1)
    white = np.min([wmin[k * hold: k * hold + n] for k, c in enumerate(pattern) if c == "W"], axis=0)
    black = np.max([wmax[k * hold: k * hold + n] for k, c in enumerate(pattern) if c == "B"], axis=0)
    return white - black


def _locate_square(y_codes: np.ndarray) -> tuple[int, int, int, int]:
    lo, hi = np.percentile(y_codes, [5, 99.5])
    mask = y_codes > (lo + hi) / 2
    rows = np.flatnonzero(mask.mean(axis=1) > 0.5 * mask.mean(axis=1).max())
    cols = np.flatnonzero(mask.mean(axis=0) > 0.5 * mask.mean(axis=0).max())
    return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1


def _central_roi(x0, y0, x1, y1) -> tuple[int, int, int, int]:
    ix, iy = (int(n * (1 - CENTRAL_ROI_FRACTION) / 2) for n in (x1 - x0, y1 - y0))
    cx0, cx1 = x0 + ix, x1 - ix
    cx0, cx1 = cx0 + cx0 % 2, cx1 - cx1 % 2  # whole 4:2:2 chroma pairs
    return cx0, y0 + iy, cx1, y1 - iy


def _grid_edges(lo: int, hi: int) -> np.ndarray:
    inset = (1 - GRID_SPAN) / 2
    return np.round(lo + (hi - lo) * (inset + GRID_SPAN * np.arange(GRID + 1) / GRID)).astype(int)


def _check_square(square, width: int, height: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = (int(v) for v in square)
    if not (0 <= x0 and x1 <= width and 0 <= y0 and y1 <= height):
        raise ValueError(f"square {square} is not inside the {width}x{height} frame")
    if x1 - x0 < MIN_SQUARE or y1 - y0 < MIN_SQUARE:
        raise ValueError(f"square {square} must be at least {MIN_SQUARE} px per side (x0 < x1, y0 < y1)")
    return x0, y0, x1, y1


@dataclass(frozen=True)
class Layout:
    """Where a plate's patches are: timing from the markers, geometry from the locator."""

    start_frame: int  # first frame of the locator (first white start marker)
    locator_y: np.ndarray  # (H, W) Y codes of the locator's middle frame
    square: tuple[int, int, int, int]  # used: override, or else the detected square
    detected_square: tuple[int, int, int, int]
    roi: tuple[int, int, int, int]  # central ROI
    grid_x: np.ndarray  # GRID + 1 cell edges in image pixels
    grid_y: np.ndarray


def locate(reader, manifest: SequenceManifest, square: tuple[int, int, int, int] | None = None) -> Layout:
    """Steps 1–3 of the analysis: start marker, end-marker cadence check, locator square,
    central ROI and grid. Shared by ``analyze`` and the ROI preview."""
    if square is not None:
        square = _check_square(square, reader.width, reader.height)
    hold = manifest.config.hold_frames
    timed = manifest.timed

    # 1. Per-frame mean luma over a few rows through the middle of the frame.
    probe_rows = np.linspace(0.3 * reader.height, 0.7 * reader.height, 9).astype(int)
    y, _, _ = reader.read(np.arange(reader.n_frames), probe_rows)
    luma = y.reshape(reader.n_frames, -1).mean(axis=1)

    # 2. Start marker; then the end marker must sit exactly where the cadence predicts.
    #    The start marker is the first strong match; patches can mimic a marker by chance,
    #    so the end marker is only checked where the cadence puts it.
    start_scores = _marker_scores(luma, START_MARKER, hold)
    strong = 0.5 * start_scores.max()
    start = int(np.flatnonzero(start_scores > strong)[0])
    expected_end = start + hold * (len(timed) - len(END_MARKER))
    end_scores = _marker_scores(luma, END_MARKER, hold)
    if expected_end >= len(end_scores) or end_scores[expected_end] <= strong:
        candidates = np.flatnonzero(end_scores > strong)
        found = f"last end-marker-like match at frame {candidates[-1]}" if len(candidates) else "no end marker found"
        raise SegmentationError(
            f"end marker not at frame {expected_end} predicted by the {hold}-frame cadence from "
            f"start frame {start}; {found} (dropped or duplicated frames?)"
        )

    # 3. Central ROI from the locator (middle frame of the first white marker).
    y, _, _ = reader.read([start + hold // 2], np.arange(reader.height))
    detected = _locate_square(y[0])
    square = square if square is not None else detected
    roi = _central_roi(*square)
    # Grid cell edges in image pixels. The grid spans the inner GRID_SPAN of the square and
    # contains the central ROI, so only the grid's pixels need to be read and decoded.
    grid_x, grid_y = _grid_edges(square[0], square[2]), _grid_edges(square[1], square[3])
    assert grid_x[0] <= roi[0] and roi[2] <= grid_x[-1] and grid_y[0] <= roi[1] and roi[3] <= grid_y[-1],         "central ROI must lie inside the grid"
    return Layout(start, y[0], square, detected, roi, grid_x, grid_y)


def analyze(
    plate_path: Path,
    manifest: SequenceManifest,
    decode: DecodeSettings = DecodeSettings(),
    square: tuple[int, int, int, int] | None = None,
) -> PlateMeasurements:
    """``square`` (x0, y0, x1, y1, end-exclusive) manually overrides the locator detection;
    the central ROI and grid are then derived from it. The detected square is still recorded."""
    reader = open_plate(plate_path)
    layout = locate(reader, manifest, square)
    hold, timed, start = manifest.config.hold_frames, manifest.timed, layout.start_frame
    x0, y0, x1, y1 = layout.roi
    grid_x, grid_y = layout.grid_x, layout.grid_y
    gx0, gx1, gy0, gy1 = grid_x[0], grid_x[-1], grid_y[0], grid_y[-1]

    # 4. Middle frames of every timed image, grid rows only, one patch at a time and one
    #    frame at a time in linear (bounded memory). Means are taken in linear.
    offset = (hold - SAMPLED_FRAMES) // 2
    rgb_by_id, grid_by_id = {}, {}
    for i, p in enumerate(timed):
        frames = start + hold * i + offset + np.arange(SAMPLED_FRAMES)
        ys, cbs, crs = reader.read(frames, np.arange(gy0, gy1))
        mean = np.zeros((gy1 - gy0, gx1 - gx0, 3))  # linear RWG over the grid area
        for y, cb, cr in zip(ys, cbs, crs):
            cb = np.repeat(cb, 2, axis=-1)[:, gx0:gx1]  # 4:2:2 → nearest chroma per pixel
            cr = np.repeat(cr, 2, axis=-1)[:, gx0:gx1]
            mean += log3g10_decode(decode.to_rgb(y[:, gx0:gx1], cb, cr))
        mean /= SAMPLED_FRAMES
        rgb_by_id[p.id] = mean[y0 - gy0:y1 - gy0, x0 - gx0:x1 - gx0].reshape(-1, 3).mean(axis=0)
        grid_by_id[p.id] = np.array([
            [mean[grid_y[r] - gy0:grid_y[r + 1] - gy0, grid_x[c] - gx0:grid_x[c + 1] - gx0].reshape(-1, 3).mean(axis=0)
             for c in range(GRID)]
            for r in range(GRID)
        ])

    return PlateMeasurements(
        plate=str(plate_path),
        sequence_id=manifest.sequence_id,
        decode=decode,
        start_frame=start,
        square=layout.square,
        detected_square=layout.detected_square,
        roi=(x0, y0, x1, y1),
        rgb_by_id=rgb_by_id,
        grid_by_id=grid_by_id,
    )


def measurements_to_json(by_eye: dict[str, PlateMeasurements], manifest: SequenceManifest, manifest_path) -> str:
    """One file per run: inputs, analysis settings, and every eye's decode settings, square,
    ROI and per-patch means (linear RWG)."""
    (sequence_id,) = {m.sequence_id for m in by_eye.values()}
    analysis = {
        "hold_frames": manifest.config.hold_frames,
        "sampled_frames": SAMPLED_FRAMES,
        "grid": GRID,
        "grid_span": GRID_SPAN,
        "central_roi_fraction": CENTRAL_ROI_FRACTION,
    }
    eyes = {}
    for name, m in by_eye.items():
        eyes[name] = {
            "plate": m.plate,
            "decode": asdict(m.decode),
            "start_frame": m.start_frame,
            "square": list(m.square),
            "detected_square": list(m.detected_square),
            "roi": list(m.roi),
            "patches": {pid: {"rgb": m.rgb_by_id[pid].tolist(), "grid": m.grid_by_id[pid].tolist()}
                        for pid in m.rgb_by_id},
        }
    return json.dumps({"sequence_id": sequence_id, "manifest": str(manifest_path), "analysis": analysis,
                       "colour_space": "linear RWG", "eyes": eyes}, indent=2)


def load_measurements(path) -> dict[str, PlateMeasurements]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        name: PlateMeasurements(
            plate=e["plate"],
            sequence_id=data["sequence_id"],
            decode=DecodeSettings(**e["decode"]),
            start_frame=e["start_frame"],
            square=tuple(e["square"]),
            detected_square=tuple(e["detected_square"]),
            roi=tuple(e["roi"]),
            rgb_by_id={pid: np.array(v["rgb"]) for pid, v in e["patches"].items()},
            grid_by_id={pid: np.array(v["grid"]) for pid, v in e["patches"].items()},
        )
        for name, e in data["eyes"].items()
    }
