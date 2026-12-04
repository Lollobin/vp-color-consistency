"""Thin local Streamlit UI: Generate / Analyse / Result. File paths only, no uploads.

Every step runs the CLI (``ingestcal.cli.main``) with the arguments shown, so the UI does
exactly what the CLI does and all logic stays in the library. Start it with
``uv run python -m streamlit run src/ingestcal/app.py``.
"""

import contextlib
import io
import json
import shlex
import zipfile
from pathlib import Path

import streamlit as st

from ingestcal.cli import main
from ingestcal.preview import locator_preview
from ingestcal.sequence import load_manifest

EYES = ("L", "R")


def run_cli(argv: list[str]) -> bool:
    """Run one CLI command, show its command line and output; False on failure."""
    st.code("uv run python -m ingestcal " + shlex.join(argv), language="bash")
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            main(argv)
    except SystemExit as e:  # argparse usage errors
        st.error(f"{out.getvalue()}\n(exit {e.code})")
        return False
    except Exception as e:  # noqa: BLE001 — show any library error to the operator
        st.error(f"{type(e).__name__}: {e}")
        return False
    if out.getvalue():
        st.text(out.getvalue())
    return True


def parse_square(text: str):
    text = text.strip()
    if not text:
        return None
    parts = [int(v) for v in text.split(",")]
    if len(parts) != 4:
        raise ValueError(f"square must be x0,y0,x1,y1, got {text!r}")
    return tuple(parts)


def page_generate():
    st.subheader("Generate patch sequence")
    seed = st.number_input("Seed (patch shuffle and hold-out split)", value=20261202, step=1)
    out = st.text_input("Output folder (must hold no EXRs)", key="gen_out")
    if st.button("Generate", disabled=not out):
        if run_cli(["generate", "--seed", str(int(seed)), "--out", out]):
            st.session_state["manifest"] = str(Path(out) / "manifest.json")
            st.success(f"Manifest: {st.session_state['manifest']}")


def page_analyse():
    st.subheader("Analyse both eyes")
    manifest = st.text_input("Sequence manifest", key="manifest")
    plates = {eye: st.text_input(f"Plate {eye} (.mov)", key=f"plate_{eye}") for eye in EYES}
    col_m, col_r = st.columns(2)
    matrix = col_m.selectbox("Y'CbCr matrix", ["bt709", "bt2020", "bt601"])
    rng = col_r.selectbox("Range", ["legal", "full"])
    squares = {eye: st.text_input(f"Square override {eye}: x0,y0,x1,y1 (end-exclusive, empty = detected)",
                                  key=f"square_{eye}") for eye in EYES}
    ready = manifest and all(plates.values())

    if st.button("Preview ROIs", disabled=not ready):
        m = load_manifest(manifest)
        cols = st.columns(2)
        for col, eye in zip(cols, EYES):
            with col:
                try:
                    p = locator_preview(Path(plates[eye]), m, square=parse_square(squares[eye]))
                except Exception as e:  # noqa: BLE001
                    st.error(f"{eye}: {type(e).__name__}: {e}")
                    continue
                st.image(p.image, caption=f"{eye}: locator at frame {p.start_frame}", width="stretch")
                st.text(f"square   {p.square}\ndetected {p.detected_square}\nROI      {p.roi}")
        st.caption("Green: square used · yellow: detected square (shown when overridden) · "
                   "red: central ROI · cyan: 3×3 grid")

    folder = st.text_input("Output folder for measurements.json and solve.json", key="ana_out")
    if st.button("Analyse and solve", disabled=not (ready and folder)):
        Path(folder).mkdir(parents=True, exist_ok=True)
        measurements, solve = str(Path(folder) / "measurements.json"), str(Path(folder) / "solve.json")
        argv = ["analyze", "--manifest", manifest, "--matrix", matrix, "--range", rng, "--out", measurements]
        for eye in EYES:
            argv += ["--plate", f"{eye}={plates[eye]}"]
            if squares[eye].strip():
                argv += ["--square", f"{eye}={squares[eye].strip()}"]
        if run_cli(argv) and run_cli(["solve", "--manifest", manifest, "--measurements", measurements,
                                      "--out", solve]):
            st.session_state["measurements"], st.session_state["solve"] = measurements, solve
            st.success("Done: continue on the Result tab.")


def page_result():
    st.subheader("Report and downloads")
    manifest = st.session_state.get("manifest", "")  # the Analyse tab's field
    st.text(f"Sequence manifest: {manifest or '(set it on the Analyse tab)'}")
    measurements = st.text_input("measurements.json", key="measurements")  # filled in by Analyse
    solve = st.text_input("solve.json", key="solve")
    cameras = {eye: st.text_input(f"Camera settings {eye} (.json, logged verbatim)", key=f"camera_{eye}")
               for eye in EYES}
    run_id = st.text_input("Run ID ([A-Za-z0-9_-]+)", key="run_id")
    out = st.text_input("Run bundle (.zip)", key="zip_out")
    ready = all([manifest, measurements, solve, run_id, out, *cameras.values()])
    if st.button("Build report", disabled=not ready):
        argv = ["report", "--manifest", manifest, "--measurements", measurements, "--solve", solve,
                "--run-id", run_id, "--out", out]
        for eye in EYES:
            argv += ["--camera", f"{eye}={cameras[eye]}"]
        if run_cli(argv):
            st.session_state["zip"] = out

    bundle = st.session_state.get("zip")
    if bundle and Path(bundle).is_file():
        data = Path(bundle).read_bytes()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            ocio_name = next(n for n in z.namelist() if n.endswith(".ocio"))
            ocio_text, report_html = z.read(ocio_name), z.read("report.html")
            validation = json.loads(z.read("run_manifest.json"))["validation"]
        st.download_button("Run bundle (.zip)", data, file_name=Path(bundle).name)
        st.download_button(f"OCIO config ({ocio_name})", ocio_text, file_name=ocio_name)
        st.download_button("HTML report", report_html, file_name="report.html")
        st.json(validation)


def run():
    st.set_page_config(page_title="VRStream ingest calibration", layout="wide")
    st.title("VRStream ingest calibration")
    tabs = st.tabs(["Generate", "Analyse", "Result"])
    with tabs[0]:
        page_generate()
    with tabs[1]:
        page_analyse()
    with tabs[2]:
        page_result()


run()
