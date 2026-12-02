"""Command line: ``ingestcal generate`` (analyze / solve / report follow in later steps)."""

import argparse
from pathlib import Path

from .generate import write_sequence
from .sequence import SequenceConfig, generate_sequence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ingestcal")
    commands = parser.add_subparsers(dest="command", required=True)

    gen = commands.add_parser("generate", help="write the patch sequence EXRs and sequence manifest")
    gen.add_argument("--seed", type=int, required=True, help="seeds patch shuffle and hold-out split")
    gen.add_argument("--out", type=Path, required=True, help="output folder (must hold no EXRs)")

    args = parser.parse_args(argv)
    if args.command == "generate":
        manifest = generate_sequence(SequenceConfig(seed=args.seed))
        write_sequence(manifest, args.out)
        print(f"{manifest.sequence_id}: {len(manifest.patches)} images -> {args.out}")
    return 0
