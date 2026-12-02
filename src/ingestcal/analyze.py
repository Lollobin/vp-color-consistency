"""Plate analysis: find the start marker, lay out the cadence, check it against the end
marker, detect the central ROI from the locator, and average each patch's middle frames.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .log3g10 import log3g10_decode
from .plate import open_plate
from .sequence import END_MARKER, START_MARKER, SequenceManifest
from .ycbcr import DecodeSettings

SAMPLED_FRAMES = 8  # middle frames averaged per patch


class SegmentationError(RuntimeError):
    pass


@dataclass(frozen=True)
class PlateMeasurements:
    sequence_id: str
    decode: DecodeSettings
    start_frame: int  # first frame of the locator (first white start marker)
    roi: tuple[int, int, int, int]  # central ROI x0, y0, x1, y1 (exclusive), image pixels
    rgb_by_id: dict[str, np.ndarray]  # central-ROI mean, linear RWG, per timed patch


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
    w, h = x1 - x0, y1 - y0
    cx0, cx1 = x0 + w // 4, x1 - w // 4
    cx0, cx1 = cx0 + cx0 % 2, cx1 - cx1 % 2  # whole 4:2:2 chroma pairs
    return cx0, y0 + h // 4, cx1, y1 - h // 4


def analyze(plate_path: Path, manifest: SequenceManifest, decode: DecodeSettings = DecodeSettings()) -> PlateMeasurements:
    reader = open_plate(plate_path)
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
    x0, y0, x1, y1 = _central_roi(*_locate_square(y[0]))

    # 4. Middle frames of every timed image, ROI rows only, one patch at a time (bounded memory).
    offset = (hold - SAMPLED_FRAMES) // 2
    roi_rows = np.arange(y0, y1)
    rgb_by_id = {}
    for i, p in enumerate(timed):
        frames = start + hold * i + offset + np.arange(SAMPLED_FRAMES)
        y, cb, cr = reader.read(frames, roi_rows)
        cb = np.repeat(cb, 2, axis=-1)  # 4:2:2 → nearest chroma per pixel
        cr = np.repeat(cr, 2, axis=-1)
        linear = log3g10_decode(decode.to_rgb(y[..., x0:x1], cb[..., x0:x1], cr[..., x0:x1]))
        rgb_by_id[p.id] = linear.reshape(-1, 3).mean(axis=0)

    return PlateMeasurements(
        sequence_id=manifest.sequence_id,
        decode=decode,
        start_frame=start,
        roi=(x0, y0, x1, y1),
        rgb_by_id=rgb_by_id,
    )
