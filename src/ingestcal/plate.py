"""Plate readers: return selected rows of selected frames as 10-bit Y'CbCr 4:2:2 codes.

``read(frames, rows)`` → (Y, Cb, Cr) uint16 arrays of shape (F, R, W) and (F, R, W/2).
"""

import json
import struct
import subprocess
from pathlib import Path

import numpy as np


class FfmpegReader:
    """Fallback reader for any codec ffmpeg decodes. Keeps one decode pipe open and moves
    forward through the file; a request for an earlier frame restarts the pipe. ``analyze``
    reads in increasing frame order, so a plate is decoded about twice in total."""

    def __init__(self, path: Path):
        self.path = Path(path)
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
             "-show_entries", "stream=width,height,nb_read_packets", "-of", "json", str(self.path)],
            capture_output=True, text=True, check=True,
        )
        stream = json.loads(probe.stdout)["streams"][0]
        self.width, self.height = int(stream["width"]), int(stream["height"])
        self.n_frames = int(stream["nb_read_packets"])
        self._proc = None
        self._next = 0  # index of the frame the pipe yields next

    def _restart(self):
        self.close()
        self._proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-i", str(self.path), "-f", "rawvideo", "-pix_fmt", "yuv422p10le", "-"],
            stdout=subprocess.PIPE,
        )
        self._next = 0

    def close(self):
        if self._proc is not None:
            self._proc.stdout.close()
            self._proc.kill()
            self._proc.wait()
            self._proc = None

    def __del__(self):
        self.close()

    def read(self, frames, rows):
        frames = np.asarray(frames, dtype=np.int64)
        rows = np.asarray(rows, dtype=np.int64)
        if frames.min() < 0 or frames.max() >= self.n_frames:
            raise IndexError("requested frame beyond end of plate")
        w, h = self.width, self.height
        frame_bytes = (w * h + 2 * (w // 2) * h) * 2
        if self._proc is None or frames.min() < self._next:
            self._restart()

        wanted = {int(f): None for f in frames}
        while self._next <= frames.max():
            buf = self._proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                raise IndexError("requested frame beyond end of plate")
            if self._next in wanted:
                raw = np.frombuffer(buf, dtype="<u2")
                y = raw[: w * h].reshape(h, w)
                cb = raw[w * h: w * h + (w // 2) * h].reshape(h, w // 2)
                cr = raw[w * h + (w // 2) * h:].reshape(h, w // 2)
                wanted[self._next] = (y[rows], cb[rows], cr[rows])
            self._next += 1

        out = [wanted[int(f)] for f in frames]
        return tuple(np.stack([o[c] for o in out]) for c in range(3))


_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}


def _boxes(f, start: int, end: int):
    """Yield (type, payload_start, payload_end) for the boxes in [start, end)."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        size, kind = struct.unpack(">I4s", f.read(8))
        header = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header:
            raise ValueError(f"corrupt box {kind!r} at {pos}")
        yield kind, pos + header, pos + size
        pos += size


def _video_sample_table(path: Path) -> dict:
    with open(path, "rb") as f:
        end = f.seek(0, 2)
        moov = next(((s, e) for k, s, e in _boxes(f, 0, end) if k == b"moov"), None)
        if moov is None:
            raise ValueError(f"{path}: no moov box")
        for kind, s, e in _boxes(f, *moov):
            if kind != b"trak":
                continue
            atoms: dict[bytes, bytes] = {}

            def walk(s, e):
                for k, ps, pe in _boxes(f, s, e):
                    if k in _CONTAINERS:
                        walk(ps, pe)
                    elif k in (b"hdlr", b"stsd", b"stsz", b"stsc", b"stco", b"co64"):
                        f.seek(ps)
                        atoms.setdefault(k, f.read(pe - ps))  # first hdlr = media handler (minf has a dhlr)

            walk(s, e)
            if atoms.get(b"hdlr", b"")[8:12] == b"vide":
                return atoms
    raise ValueError(f"{path}: no video track")


class V210MovReader:
    """Fast path: memory-maps a v210 .mov and unpacks only the requested rows of each frame."""

    def __init__(self, path: Path):
        self.path = Path(path)
        atoms = _video_sample_table(self.path)

        stsd = atoms[b"stsd"]
        codec = stsd[12:16]  # first entry: size(4) format(4) after version/flags(4) + count(4)
        if codec != b"v210":
            raise ValueError(f"{self.path}: codec {codec!r}, expected v210")
        self.width, self.height = struct.unpack(">HH", stsd[8 + 32: 8 + 36])

        stsz = atoms[b"stsz"]
        fixed, count = struct.unpack(">II", stsz[4:12])
        sizes = np.full(count, fixed, np.int64) if fixed else np.frombuffer(stsz, ">u4", count, 12).astype(np.int64)
        if b"co64" in atoms:
            n = struct.unpack(">I", atoms[b"co64"][4:8])[0]
            chunks = np.frombuffer(atoms[b"co64"], ">u8", n, 8).astype(np.int64)
        else:
            n = struct.unpack(">I", atoms[b"stco"][4:8])[0]
            chunks = np.frombuffer(atoms[b"stco"], ">u4", n, 8).astype(np.int64)
        n_runs = struct.unpack(">I", atoms[b"stsc"][4:8])[0]
        runs = np.frombuffer(atoms[b"stsc"], ">u4", 3 * n_runs, 8).reshape(-1, 3).astype(np.int64)

        offsets = np.empty(count, np.int64)
        sample = 0
        for i, (first, per_chunk, _) in enumerate(runs):
            last = runs[i + 1][0] - 1 if i + 1 < len(runs) else len(chunks)
            for chunk in range(first - 1, last):
                within = np.concatenate([[0], np.cumsum(sizes[sample: sample + per_chunk - 1])])
                offsets[sample: sample + per_chunk] = chunks[chunk] + within
                sample += per_chunk
        self.n_frames = count
        self._offsets = offsets

        self._stride = (self.width + 47) // 48 * 128  # v210: 48-pixel groups of 128 bytes
        if not np.all(sizes == self._stride * self.height):
            raise ValueError(f"{self.path}: frame size {sizes[0]} != v210 {self.width}x{self.height}")
        self._map = np.memmap(self.path, dtype=np.uint8, mode="r")

    def read(self, frames, rows):
        frames = np.asarray(frames, dtype=np.int64)
        rows = np.asarray(rows, dtype=np.int64)
        if frames.min() < 0 or frames.max() >= self.n_frames:
            raise IndexError("requested frame beyond end of plate")
        row_index = (rows[:, None] * self._stride + np.arange(self._stride)).ravel()
        raw = np.stack([self._map[off + row_index] for off in self._offsets[frames]])
        words = raw.view("<u4").reshape(len(frames), len(rows), -1)
        # Each 32-bit word packs three 10-bit components; the stream runs Cb Y Cr Y ...
        comps = np.stack([words & 0x3FF, (words >> 10) & 0x3FF, (words >> 20) & 0x3FF], axis=-1)
        stream = comps.reshape(len(frames), len(rows), -1).astype(np.uint16)
        w = self.width
        return stream[..., 1::2][..., :w], stream[..., 0::4][..., : w // 2], stream[..., 2::4][..., : w // 2]


def open_plate(path: Path):
    """v210 .mov → memmap fast path; anything the fast path can't parse → ffmpeg fallback
    (which raises its own error if ffmpeg can't read the file either)."""
    try:
        return V210MovReader(path)
    except (ValueError, KeyError, struct.error):
        return FfmpegReader(path)
