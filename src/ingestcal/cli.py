"""Command line: ``ingestcal generate | analyze | solve | report``."""

import argparse
from pathlib import Path

from .analyze import analyze, load_measurements, measurements_to_json
from .generate import write_sequence
from .report import check_run_id, write_run_bundle
from .sequence import SequenceConfig, generate_sequence, load_manifest
from .solve import load_solve, solve_eyes, stereo_to_json
from .ycbcr import DecodeSettings


def _eye_assignment(text: str) -> tuple[str, str]:
    eye, sep, value = text.partition("=")
    if not sep or eye not in ("L", "R"):
        raise argparse.ArgumentTypeError(f"expected L=... or R=..., got {text!r}")
    return eye, value


def _square(text: str) -> tuple[str, tuple[int, int, int, int]]:
    eye, value = _eye_assignment(text)
    parts = value.split(",")
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(f"square must be x0,y0,x1,y1, got {value!r}")
    return eye, tuple(int(v) for v in parts)


def _run_id(text: str) -> str:
    try:
        return check_run_id(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ingestcal")
    commands = parser.add_subparsers(dest="command", required=True)

    gen = commands.add_parser("generate", help="write the patch sequence EXRs and sequence manifest")
    gen.add_argument("--seed", type=int, required=True, help="seeds patch shuffle and hold-out split")
    gen.add_argument("--out", type=Path, required=True, help="output folder (must hold no EXRs)")

    ana = commands.add_parser("analyze", help="measure both eyes' plates against the sequence manifest")
    ana.add_argument("--manifest", type=Path, required=True)
    ana.add_argument("--plate", type=_eye_assignment, action="append", required=True, metavar="EYE=PATH",
                     help="L=... and R=... capture .mov")
    ana.add_argument("--square", type=_square, action="append", default=[], metavar="EYE=x0,y0,x1,y1",
                     help="manual override of the detected patch square (end-exclusive pixels)")
    ana.add_argument("--matrix", default="bt709", choices=["bt709", "bt2020", "bt601"])
    ana.add_argument("--range", default="legal", choices=["legal", "full"])
    ana.add_argument("--out", type=Path, required=True, help="measurements .json")

    sol = commands.add_parser("solve", help="solve each eye's ingest transform from the measurements")
    sol.add_argument("--manifest", type=Path, required=True)
    sol.add_argument("--measurements", type=Path, required=True)
    sol.add_argument("--out", type=Path, required=True, help="solve result .json")

    rep = commands.add_parser("report", help="bundle the run: .ocio, HTML report, run manifest, inputs")
    rep.add_argument("--manifest", type=Path, required=True)
    rep.add_argument("--measurements", type=Path, required=True)
    rep.add_argument("--solve", type=Path, required=True)
    rep.add_argument("--camera", type=_eye_assignment, action="append", required=True, metavar="EYE=PATH",
                     help="L=... and R=... JSON of the locked camera settings, logged verbatim")
    rep.add_argument("--run-id", type=_run_id, required=True, help="names the OCIO ingest spaces: [A-Za-z0-9_-]+")
    rep.add_argument("--out", type=Path, required=True, help="run bundle .zip")

    args = parser.parse_args(argv)
    if args.command == "generate":
        manifest = generate_sequence(SequenceConfig(seed=args.seed))
        write_sequence(manifest, args.out)
        print(f"{manifest.sequence_id}: {len(manifest.patches)} images -> {args.out}")
    elif args.command == "analyze":
        manifest = load_manifest(args.manifest)
        plates, squares = dict(args.plate), dict(args.square)
        if set(plates) != {"L", "R"}:
            parser.error("analyze needs --plate L=... and --plate R=...")
        decode = DecodeSettings(matrix=args.matrix, range=args.range)
        measured = {eye: analyze(Path(path), manifest, decode, square=squares.get(eye))
                    for eye, path in sorted(plates.items())}
        args.out.write_text(measurements_to_json(measured, manifest, args.manifest), encoding="utf-8")
        for eye, m in measured.items():
            print(f"{eye}: start frame {m.start_frame}, square {m.square}, ROI {m.roi}")
    elif args.command == "solve":
        manifest = load_manifest(args.manifest)
        result = solve_eyes(load_measurements(args.measurements), manifest)
        args.out.write_text(stereo_to_json(result, manifest.sequence_id, args.manifest, args.measurements), encoding="utf-8")
        for eye, r in result.eyes.items():
            print(f"{eye}: scale {r.scale_ev:+.3f} EV, held-out mean dE_ITP {r.held_out_mean_delta_e_itp:.3f}")
        print(f"eye to eye: held-out mean dE_ITP {result.eye_to_eye_mean_delta_e_itp:.3f}")
    elif args.command == "report":
        manifest = load_manifest(args.manifest)
        cameras = dict(args.camera)
        if set(cameras) != {"L", "R"}:
            parser.error("report needs --camera L=... and --camera R=...")
        sequence_id, result = load_solve(args.solve)
        measurements = load_measurements(args.measurements)
        if {sequence_id, *(m.sequence_id for m in measurements.values())} != {manifest.sequence_id}:
            raise ValueError("solve, measurements and manifest belong to different patch sequences")
        write_run_bundle(args.out, args.run_id, manifest=manifest, manifest_path=args.manifest,
                         measurements=measurements, measurements_path=args.measurements,
                         result=result, solve_path=args.solve,
                         camera_paths={eye: Path(p) for eye, p in cameras.items()})
        print(f"{args.run_id}: {args.out}")
    return 0
