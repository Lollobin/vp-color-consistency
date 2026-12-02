"""Run bundle (CLAUDE.md section 7, "Output & validation"): one zip per run holding the
standalone .ocio, the HTML report, the run manifest and copies of every input file.
"""

import hashlib
import html
import json
import re
import warnings
import zipfile
from importlib.metadata import version
from pathlib import Path

import numpy as np
import PyOpenColorIO as ocio

from .colorimetry import REC709_LUMINANCE, delta_e_itp
from .export import REFERENCE_SPACE, ingest_space, ocio_config
from .log3g10 import log3g10_encode
from .solve import FIT_ROLES, STANDARD_IDT, ingest, noise_floor

COLORCHECKER = "ColorChecker24 - After November 2014"
COLORCHECKER_NOTE = (f"{COLORCHECKER} (colour-science), Bradford D50 -> D65, "
                     "Y as published (white ~0.9 = 90 nits)")
TOOLS = ("ingestcal", "opencolorio", "colour-science", "numpy", "scipy")

RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


def check_run_id(run_id: str) -> str:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError(f"run ID must match {RUN_ID_PATTERN.pattern}, got {run_id!r}")
    return run_id


def _input(path: Path) -> dict:
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def colorchecker_rec709() -> dict[str, np.ndarray]:
    """ColorChecker 24 as linear Rec.709 (D65), Y as published (reflectance, 1.0 = 100 nits)."""
    with warnings.catch_warnings():  # colour-science warns once that matplotlib is not installed
        warnings.filterwarnings("ignore", message=".*Matplotlib.*")
        import colour
    checker = colour.CCS_COLOURCHECKERS[COLORCHECKER]
    bt709 = colour.RGB_COLOURSPACES["ITU-R BT.709"]
    return {name: colour.XYZ_to_RGB(colour.xyY_to_XYZ(xyY), bt709, illuminant=checker.illuminant,
                                    chromatic_adaptation_transform="Bradford")
            for name, xyY in checker.data.items()}


def _ocio_apply(config: ocio.Config, src: str, rgb_rows: np.ndarray) -> np.ndarray:
    # Lossless: the default CPU optimisation's fast log/pow approximation costs ~2e-5 relative,
    # which would hide the file's own maths at the float32 level (~1e-6 after the log decode).
    cpu = config.getProcessor(src, REFERENCE_SPACE).getOptimizedCPUProcessor(ocio.OPTIMIZATION_LOSSLESS)
    out = np.ascontiguousarray(rgb_rows, dtype=np.float32).copy()
    cpu.applyRGB(out)
    return out.astype(np.float64)


def _max_rel_diff(a: np.ndarray, b: np.ndarray) -> float:
    """Max |a − b| per row, relative to the row's largest |b| channel."""
    return float((np.abs(a - b).max(axis=1) / np.abs(b).max(axis=1)).max())


def grid_relative_luminance(measurements, manifest, T: np.ndarray) -> np.ndarray:
    """3×3 non-uniformity: each cell's ingested Rec.709 luminance relative to the centre cell,
    averaged over all grey patches. Measured only; the fit uses the central ROI."""
    greys = [p.id for p in manifest.patches if p.role == "grey"]
    Y = np.array([ingest(measurements.grid_by_id[pid], T) @ REC709_LUMINANCE for pid in greys])  # (n, 3, 3)
    centre = Y[:, Y.shape[1] // 2, Y.shape[2] // 2]
    return (Y / centre[:, None, None]).mean(axis=0)


def validate(ocio_text: str, run_id: str, manifest, measurements, result) -> dict:
    """Validation of the generated .ocio (parsed back from its text) on the held-out patches,
    against the standard IDT, the repeat-patch noise floor and a ColorChecker."""
    config = ocio.Config.CreateFromStream(ocio_text)
    held = [p for p in manifest.patches if p.role in FIT_ROLES and p.held_out and not p.outside_model]
    reference = np.array([p.reference for p in held])
    checker = colorchecker_rec709()
    checker_ref = np.array(list(checker.values()))
    checker_camera = checker_ref @ np.linalg.inv(STANDARD_IDT).T  # rows: c = IDT⁻¹ · cc
    eyes = {}
    for eye, r in sorted(result.eyes.items()):
        c = np.array([measurements[eye].rgb_by_id[p.id] for p in held])
        via_ocio = _ocio_apply(config, ingest_space(eye, run_id), log3g10_encode(c))
        de = delta_e_itp(via_ocio, reference)
        floor = noise_floor(measurements[eye], manifest, r.T)
        eyes[eye] = {
            "scale_ev": r.scale_ev,
            "ocio_held_out_mean_delta_e_itp": float(de.mean()),
            "ocio_held_out_max_delta_e_itp": float(de.max()),
            "ocio_vs_solve_max_rel_diff": _max_rel_diff(via_ocio, ingest(c, r.T)),
            "standard_idt_held_out_mean_delta_e_itp": float(delta_e_itp(ingest(c, STANDARD_IDT), reference).mean()),
            "noise_floor": {"mean": floor.mean, "by_group": floor.by_group},
            "grid_relative_luminance": grid_relative_luminance(measurements[eye], manifest, r.T).tolist(),
            "colorchecker_delta_e_itp": dict(zip(checker, map(float, delta_e_itp(ingest(checker_camera, r.T),
                                                                                  checker_ref)))),
        }
    return {
        "held_out_patches": len(held),
        "colorchecker": COLORCHECKER_NOTE,
        "eyes": eyes,
        "eye_to_eye_mean_delta_e_itp": result.eye_to_eye_mean_delta_e_itp,
    }


def _table(rows, header=None) -> str:
    head = "<tr>" + "".join(f"<th>{html.escape(str(h))}</th>" for h in header) + "</tr>" if header else ""
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table>{head}{body}</table>"


def render_html(run_manifest: dict, result) -> str:
    v = run_manifest["validation"]
    eyes = sorted(v["eyes"])
    e = {eye: v["eyes"][eye] for eye in eyes}
    summary = _table([
        ["scale vs standard IDT (< 0: ingest darkens)"] + [f"{e[x]['scale_ev']:+.3f} EV" for x in eyes],
        ["held-out mean ΔE_ITP (via .ocio)"] + [f"{e[x]['ocio_held_out_mean_delta_e_itp']:.3f}" for x in eyes],
        ["held-out max ΔE_ITP (via .ocio)"] + [f"{e[x]['ocio_held_out_max_delta_e_itp']:.3f}" for x in eyes],
        ["held-out mean ΔE_ITP, standard IDT (baseline)"]
        + [f"{e[x]['standard_idt_held_out_mean_delta_e_itp']:.3f}" for x in eyes],
        ["noise floor: repeat patches, mean pairwise ΔE_ITP"] + [f"{e[x]['noise_floor']['mean']:.3f}" for x in eyes],
        [".ocio vs solve T·c, max relative difference"] + [f"{e[x]['ocio_vs_solve_max_rel_diff']:.1e}" for x in eyes],
    ], ["", *eyes])
    parts = [
        f"<h1>VRStream ingest calibration — run {html.escape(run_manifest['run_id'])}</h1>",
        f"<p>Sequence {html.escape(run_manifest['sequence_id'])}, {v['held_out_patches']} held-out patches. "
        "Goals (held-out mean ΔE_ITP): eye to eye &lt; 1, absolute &lt; 2 (stretch &lt; 1).</p>",
        f"<p><b>Eye to eye, held-out mean ΔE_ITP: {v['eye_to_eye_mean_delta_e_itp']:.3f}</b></p>",
        summary,
    ]
    for eye in eyes:
        r = result.eyes[eye]
        parts += [
            f"<h2>Eye {eye}</h2>",
            "<h3>T: linear RWG → linear Rec.709 (working), column vectors, out = T · in</h3>",
            _table([[f"{x:.6f}" for x in row] for row in r.T]),
            "<h3>Non-uniformity: cell luminance / centre cell, grey patches</h3>",
            _table([[f"{x:.4f}" for x in row] for row in e[eye]["grid_relative_luminance"]]),
            "<h3>Noise floor by repeat group (ΔE_ITP)</h3>",
            _table(sorted((g, f"{x:.3f}") for g, x in e[eye]["noise_floor"]["by_group"].items())),
            "<h3>Outside model (reported, not fitted), ΔE_ITP</h3>",
            _table(sorted((pid, f"{x:.3f}") for pid, x in r.outside_model_delta_e_itp.items())),
            f"<h3>Deviation from the standard IDT on a ColorChecker, ΔE_ITP</h3><p>{html.escape(v['colorchecker'])}</p>",
            _table((name, f"{x:.3f}") for name, x in e[eye]["colorchecker_delta_e_itp"].items()),
            "<h3>Camera settings</h3>",
            _table(run_manifest["camera_settings"][eye].items()),
        ]
    parts += ["<h2>Inputs</h2>",
              _table(((k, i["path"], i["sha256"]) for k, i in run_manifest["inputs"].items()), ["", "path", "sha256"]),
              "<h2>Tool versions</h2>", _table(run_manifest["tool_versions"].items())]
    style = ("body{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem}"
             "table{border-collapse:collapse;margin:.5rem 0 1rem}td,th{border:1px solid #ccc;padding:.2rem .6rem;"
             "font-variant-numeric:tabular-nums;text-align:right}td:first-child,th:first-child{text-align:left}")
    return (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<title>Ingest calibration {html.escape(run_manifest['run_id'])}</title><style>{style}</style></head>"
            f"<body>{''.join(parts)}</body></html>")


def write_run_bundle(out: Path, run_id: str, *, manifest, manifest_path: Path, measurements, measurements_path: Path,
                     result, solve_path: Path, camera_paths: dict[str, Path]) -> dict:
    """Write the bundle; return the run manifest."""
    check_run_id(run_id)
    ocio_text = ocio_config(result, run_id)
    camera = {eye: json.loads(Path(p).read_text(encoding="utf-8")) for eye, p in sorted(camera_paths.items())}
    run_manifest = {
        "run_id": run_id,
        "sequence_id": manifest.sequence_id,
        "inputs": {"manifest": _input(manifest_path), "measurements": _input(measurements_path),
                   "solve": _input(solve_path)},
        "camera_settings": camera,
        "tool_versions": {name: version(name) for name in TOOLS},
        "validation": validate(ocio_text, run_id, manifest, measurements, result),
    }
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{run_id}.ocio", ocio_text)
        z.writestr("report.html", render_html(run_manifest, result))
        z.writestr("run_manifest.json", json.dumps(run_manifest, indent=2))
        z.write(manifest_path, "inputs/manifest.json")
        z.write(measurements_path, "inputs/measurements.json")
        z.write(solve_path, "inputs/solve.json")
        for eye, p in sorted(camera_paths.items()):
            z.write(p, f"inputs/camera_{eye}.json")
    return run_manifest
