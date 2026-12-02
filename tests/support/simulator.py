"""Synthetic eye path + plate writer for end-to-end tests.

Per pixel, column vectors:
    wall light   = AP1→709 · RGC( 709→AP1 · exposure · r )     (identity for in-model patches)
    camera c     = camera_matrix · wall light                    (linear RWG)
    signal       = Log3G10(c + noise)                           (R'G'B')
R'G'B' → YCbCr BT.709 legal 10-bit 4:2:2 is done by ffmpeg's zscale, independently of the
tool's own decode, and ffmpeg's v210 encoder writes the .mov.
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ingestcal.colorimetry import aces_gamut_compress, rgb_to_rgb_matrix
from ingestcal.log3g10 import log3g10_encode
from ingestcal.sequence import SequenceManifest

NDISPLAY_EXPOSURE = 2.0**-0.464  # ≈ 0.725, CLAUDE.md section 4


@dataclass(frozen=True)
class SimulatedEye:
    camera_matrix: np.ndarray  # wall light (linear Rec.709) → linear RWG
    exposure: float = NDISPLAY_EXPOSURE
    noise_rel: float = 0.01  # ≈ 1 Log3G10 10-bit code: dithers quantization
    noise_abs: float = 0.0005
    seed: int = 0

    @property
    def reference_to_camera(self) -> np.ndarray:
        """A with c = A @ r for in-model reference values."""
        return self.exposure * self.camera_matrix

    @classmethod
    def example(cls, seed: int = 0) -> "SimulatedEye":
        """Plausible eye: 709→RWG, a mirror/camera tint with crosstalk, about −0.1 EV overall."""
        tint = np.array([
            [0.93, 0.05, 0.01],
            [0.02, 1.00, -0.02],
            [-0.01, 0.04, 1.06],
        ])
        scale = 0.95 / NDISPLAY_EXPOSURE
        return cls(scale * tint @ rgb_to_rgb_matrix("rec709", "rwg"), seed=seed)

    def camera_value(self, reference) -> np.ndarray:
        to_ap1 = rgb_to_rgb_matrix("rec709", "ap1")
        wall = np.linalg.inv(to_ap1) @ aces_gamut_compress(to_ap1 @ (self.exposure * np.asarray(reference)))
        return self.camera_matrix @ wall


def _square(width: int, height: int):
    side = int(round(0.65 * height)) // 2 * 2
    x0 = (width - side) // 2 + 7  # deliberately off-centre
    y0 = (height - side) // 2 - 3
    return x0, y0, side


def simulate_plate(
    manifest: SequenceManifest,
    eye: SimulatedEye,
    out_path: Path,
    width: int = 192,
    height: int = 108,
    setup_frames: int = 41,
    trailing_frames: int = 23,
    drop_frame: int | None = None,
    ramp: tuple[float, float] = (1.0, 1.0),
    codec: str = "v210",
) -> Path:
    """Film ``manifest`` through ``eye`` into a .mov. ``drop_frame`` omits one frame
    (counted from the first timed frame) to simulate a capture drop. ``ramp`` multiplies the
    square by a gain running linearly from its left edge to its right edge (non-uniformity).
    ``codec`` other than v210 (e.g. ffv1) exercises the fallback reader."""
    rng = np.random.default_rng(eye.seed)
    x0, y0, side = _square(width, height)
    black = eye.camera_value(np.zeros(3))

    # (camera value of the square, optional clip-check value) per written frame
    setup = manifest.patches[0]
    clip = max(max(p.reference) for p in manifest.timed)
    frames = [(eye.camera_value(setup.reference), eye.camera_value(np.full(3, clip)))] * setup_frames
    timed = []
    for p in manifest.timed:
        timed += [(eye.camera_value(p.reference), None)] * manifest.config.hold_frames
    if drop_frame is not None:
        del timed[drop_frame]
    frames += timed + [(black, None)] * trailing_frames

    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "gbrpf32le", "-s", f"{width}x{height}", "-framerate", "60",
        "-i", "-",
        "-vf", "zscale=matrix=709:range=limited,format=yuv422p10le",
        "-c:v", codec, str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    # Gain at each pixel-column centre, from the left square edge (0) to the right edge (1).
    gain = np.interp((np.arange(side) + 0.5) / side, [0, 1], ramp)[None, :, None]
    for square, clip_value in frames:
        img = np.broadcast_to(black, (height, width, 3)).copy()
        img[y0:y0 + side, x0:x0 + side] = square * gain
        if clip_value is not None:
            c = side // 6
            img[y0 + c:y0 + 2 * c, x0 + c:x0 + 2 * c] = clip_value
        img += rng.normal(size=img.shape) * (eye.noise_rel * np.abs(img) + eye.noise_abs)
        signal = log3g10_encode(img).astype(np.float32)
        proc.stdin.write(np.ascontiguousarray(signal[..., [1, 2, 0]].transpose(2, 0, 1)).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd)}")
    return out_path
