"""Patch sequence v1 and its sequence manifest (CLAUDE.md section 7, "Patch sequence v1").

Played order: setup frame (paused, untimed) → start marker W-B-W-W-B → shuffled patches →
end marker (start reversed). Every timed image is held for ``hold_frames`` frames.
Reference values are linear Rec.709 in UE's working space, rounded to half float exactly.
"""

import colorsys
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .colorimetry import REC709_LUMINANCE, in_gamut_compression_zone

MARKER_WHITE = 5.0
START_MARKER = "WBWWB"
END_MARKER = START_MARKER[::-1]


@dataclass(frozen=True)
class SequenceConfig:
    seed: int
    hold_frames: int = 12
    fps: int = 60
    grey_levels: int = 16
    grey_min: float = 0.02
    grey_max: float = 10.0
    hues: int = 12
    saturations: tuple[float, ...] = (0.25, 0.5, 0.75)
    colour_levels: tuple[float, ...] = (0.1, 1.0, 5.0)
    max_channel: float = 10.0
    repeats: int = 4
    held_out_fraction: float = 0.2


@dataclass(frozen=True)
class Patch:
    id: str
    role: str  # setup | marker | grey | colour | primary | repeat
    reference: tuple[float, float, float]
    order: int  # position in played order; setup is 0, first timed image is 1
    held_out: bool = False
    outside_model: bool = False


@dataclass(frozen=True)
class SequenceManifest:
    config: SequenceConfig
    patches: tuple[Patch, ...]
    sequence_id: str = field(default="")

    @property
    def timed(self) -> tuple[Patch, ...]:
        """Everything held for ``hold_frames``: markers and patches, in played order."""
        return tuple(p for p in self.patches if p.role != "setup")

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


def _half(rgb) -> tuple[float, float, float]:
    return tuple(float(v) for v in np.asarray(rgb, dtype=np.float16))


def _colour(hue: float, saturation: float, luminance: float, max_channel: float) -> np.ndarray:
    """Linear Rec.709 value with HSV hue/saturation (``1 - min/max``), scaled to ``luminance``.

    If a channel would exceed ``max_channel`` the whole value is scaled down, so the
    luminance is then only approximately the requested level.
    """
    rgb = np.array(colorsys.hsv_to_rgb(hue, saturation, 1.0))
    rgb *= luminance / (REC709_LUMINANCE @ rgb)
    return rgb * min(1.0, max_channel / rgb.max())


def generate_sequence(config: SequenceConfig) -> SequenceManifest:
    rng = np.random.default_rng(config.seed)
    body: list[tuple[str, str, np.ndarray]] = []

    for i, y in enumerate(np.geomspace(config.grey_min, config.grey_max, config.grey_levels)):
        body.append((f"grey_{i:02d}", "grey", np.full(3, y)))
    for h in range(config.hues):
        for s_i, s in enumerate(config.saturations):
            for l_i, y in enumerate(config.colour_levels):
                rgb = _colour(h / config.hues, s, y, config.max_channel)
                body.append((f"colour_h{h:02d}_s{s_i}_l{l_i}", "colour", rgb))
    for name, rgb in {"red": (1, 0, 0), "green": (0, 1, 0), "blue": (0, 0, 1),
                      "cyan": (0, 1, 1), "magenta": (1, 0, 1), "yellow": (1, 1, 0)}.items():
        body.append((f"primary_{name}", "primary", np.array(rgb, dtype=float)))
    repeat_values = {
        "midgrey": np.full(3, 0.18),
        "white": np.full(3, 1.0),
        "orange": _colour(1 / 12, 0.5, 1.0, config.max_channel),
        "teal": _colour(6 / 12, 0.5, 1.0, config.max_channel),
        "violet": _colour(9 / 12, 0.5, 1.0, config.max_channel),
    }
    for name, rgb in repeat_values.items():
        for k in range(config.repeats):
            body.append((f"repeat_{name}_{k}", "repeat", rgb))

    body = [body[i] for i in rng.permutation(len(body))]

    fit_candidates = [
        i for i, (_, role, rgb) in enumerate(body)
        if role in ("grey", "colour") and not in_gamut_compression_zone(rgb)
    ]
    n_held = round(config.held_out_fraction * len(fit_candidates))
    held = set(rng.choice(fit_candidates, size=n_held, replace=False).tolist())

    patches = [Patch("setup", "setup", _half((0.18, 0.18, 0.18)), 0)]
    markers = [(f"start_{i}_{c}", c) for i, c in enumerate(START_MARKER)]
    end = [(f"end_{i}_{c}", c) for i, c in enumerate(END_MARKER)]

    def marker(name, c):
        return Patch(name, "marker", _half(np.full(3, MARKER_WHITE if c == "W" else 0.0)), len(patches))

    for name, c in markers:
        patches.append(marker(name, c))
    for i, (name, role, rgb) in enumerate(body):
        ref = _half(rgb)
        patches.append(Patch(name, role, ref, len(patches), held_out=i in held,
                             outside_model=role == "primary" or bool(in_gamut_compression_zone(ref))))
    for name, c in end:
        patches.append(marker(name, c))

    return SequenceManifest(config, tuple(patches), sequence_id=_sequence_id(config, tuple(patches)))


def _sequence_id(config: SequenceConfig, patches: tuple[Patch, ...]) -> str:
    """Hash of the manifest content (everything except the ID itself)."""
    digest = hashlib.sha256(SequenceManifest(config, patches).to_json().encode()).hexdigest()[:12]
    return f"seq-{digest}"


def load_manifest(path) -> SequenceManifest:
    """Read a sequence manifest written by ``generate``; refuse it if its content was edited."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    cfg = data["config"]
    config = SequenceConfig(**{k: tuple(v) if isinstance(v, list) else v for k, v in cfg.items()})
    patches = tuple(Patch(**{**p, "reference": tuple(p["reference"])}) for p in data["patches"])
    expected = _sequence_id(config, patches)
    if data["sequence_id"] != expected:
        raise ValueError(
            f"{path}: content does not match its sequence ID {data['sequence_id']} "
            f"(content hashes to {expected}); the manifest was edited after generation"
        )
    return SequenceManifest(config, patches, sequence_id=expected)
