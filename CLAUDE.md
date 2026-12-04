# CLAUDE.md — Camera Ingest Calibration Tool (VRStream / TU Wien MR Lab)

Context file for Claude Code. Read fully before proposing designs or writing code.
The design was settled in a grilling session on 2026-12-02. It is recorded in section 7, in [CONTEXT.md](CONTEXT.md) (glossary: use its terms exactly) and in [docs/adr/](docs/adr/). Don't reopen settled decisions without the user.

---

## 1. Who / what / why

- **User:** Benno, Visual Computing master's student at TU Wien, Mixed Reality Lab, VRStream project. Communicates in English or German; prefers concise, concrete answers with explicit tradeoffs; validates numerically in linear space and will push back on wrong diagnoses.
- **Thesis:** stereo ICVFX (in-camera VFX) on an LED wall, filmed by two cameras on a beam-splitter rig. The main research focus is **colour consistency**: between the eyes, and between the camera plates and Unreal-rendered content.
- **Goal of this tool:** an OpenVPCal-like workflow for the **camera input side**:
  1. Generate EXR patch sequences.
  2. Play them through Unreal nDisplay on the already-calibrated wall.
  3. Film them with **each camera through the beam splitter**.
  4. Analyse the footage.
  5. Output **OCIO transforms per camera/eye** for the ingest path.
- **What "correct" means:** the final ingested camera video must reproduce **the colours Unreal originally rendered**, i.e. the scene-linear values *before* the wall OCIO. The wall calibration OCIO, including the camera WB matrix baked into it (red × 0.910, see section 6), is only an intermediate step on the way to the wall. It is not the reference.

## 2. Hardware & signal chain

- **LED wall:** concave, 4.95 × 3.12 m, 2560×1536 px, 10 columns × 6 panels. Megapixel **HELIOS** processor, configured in **ColorADEPT 2.2**.
- **Render:** **Unreal Engine 5.8** with nDisplay. A single Unreal node with one window across two outputs on an RTX PRO 6000 Blackwell, feeding two HELIOS inputs over DP. The HELIOS is genlocked. The HELIOS runs 3D frame-rate multiplication for stereo; calibration shows the same content to both eyes.
- **Cameras:** 2 × **RED V-Raptor XE** with zoom lenses on a **beam-splitter rig**: one eye transmitted through the mirror, one reflected. SDI output is **Log3G10 / REDWideGamutRGB (RWG)** in bypass, not the Image/LUT pipeline. SDI capture is 4K.
- **Capture:** Blackmagic **DeckLink 8K Pro G2**. Plates are recorded as .mov at 60 fps.
- **Tracking:** Qualisys / QTM. Each camera has its own Live Link controller and lens file. Not relevant for colour, but it's part of the rig.
- **Compositing:** Composure (UE 5.8) on the operator PC (RTX 5080). The two eyes run as two separate game instances. The output is live-streaming focused (OBS), not post-production.
- **Measurement:** X-Rite i1 Display Pro via ArgyllCMS `spotread` on a CachyOS laptop, rated only to 1000 nits.

## 3. Calibration pipeline (overall)

- **Cal 1 — wall (done, validation ongoing):** solved in OpenVPCal and exported as an OCIO config. The *Calibrated Output* display-view is applied to the nDisplay viewport slots. Both the inner and the outer frustum must have it assigned explicitly, because the outer viewport defaults to a plain PQ encode.
- **Cal 2 / Cal 3 — camera ingest and beam splitter (this tool):** a single end-to-end solve per eye (see section 7 and ADR 0001). Earlier approaches, kept as history only:
  - an ingest chain built by hand from OpenVPCal's matrices (ACES2065-1 → Linear RWG → `camera_white_balance_matrix` → Linear BT.2020 → `target_to_screen` inverse → Linear Rec.709/sRGB). It worked but was tedious and imperfect.
  - a separate beam-splitter differential (`M_mirror = M_with · M_without⁻¹`). Rejected as the product; it survives only as an optional diagnostic.
- **Ingest must be absolutely accurate, not just matched between the eyes.** Set extension composites Unreal-rendered foreground objects over the plates, so the plates must match Unreal's output.

## 4. Locked settings (do not change without the user)

- **60 fps everywhere:** camera, wall, genlock (1080p60) and capture. Austria has 50 Hz mains, which matters for flicker from any practical lights.
- **Wall:** peak target 1200 nits, room completely dark. ColorADEPT: PQ, PQ gain 1.0, brightness slider at 1200 (Overdrive off), PQ auto-brighten off, quantization range "From input", Dynamic Color Gamut off (native panel), Grayscale Turbo at defaults (never change after calibration), 3D frame multiplication on, **Thermal Effects Removal on** (not yet tested, see section 5).
- **Target gamut for the wall calibration:** **ITU-R BT.2020**, in both OpenVPCal and the wall setup.
- **NVIDIA:** 10 bpc RGB full range, brightness at 50% on **both** outputs. One output at 28% earlier caused a big HDMI/DP mismatch.
- **Windows HDR:** off. **Unreal:** engine HDR on, `OutputDevice 8` (linear, no tone curve; OCIO owns the PQ encode). HDR cvars go in DefaultEngine.ini, not ExecCmds.
- **Post-process on the nDisplay path:** tone curve off, expand gamut off, manual exposure, bloom off, AA off.
- **Exposure −0.464 EV** (factor 0.725) on both inner and outer frustum. It compensates the HELIOS mapping SDR-flagged PQ input with a gain of about 1.38: PQ clipped at about 870 nits got mapped to the 1200 slider. With this compensation the wall tracks PQ 1:1 within ±2% from 100 to 1100 nits, about 1192 at 1200, and clips at about 1220 (panel peak). **The Cal 1 solve was measured with this exposure on, so it is now part of the calibration.**
- **Camera exposure reference:** video false colour, 18% grey patch at 0.333 Log3G10.
- **Patch playback:** EXR textures on a mesh with an unlit, emissive-only dynamic material, so they go through the same viewport OCIO chain as real content. Texture import: sRGB off, RGBA16F, no mipmaps, no streaming, nearest filtering.

## 5. Hard-won lessons relevant to this tool

- **Patch timing must be a whole number of frames, and it must match what the analysis expects.** OpenVPCal failed (peak read as 957 instead of 1200) because the patches lasted 13.33 capture frames while the analysis expected a different cadence. Its sampling drifted and read one patch late from about 3 nits upward. Fix: OpenVPCal set to **60 fps, 12 frames per patch**, and Unreal holds each patch for exactly 12 rendered frames, locked at 60.
- **Unreal must really render at 60.** A heavy level (about 17–18 ms draw, 55 fps) breaks frame-exact holds. Use an empty calibration level with no Lumen, no shadows and no unnecessary inner frustum. If you can't get to 60, use a looping timer of N/60 s; it has ±1 frame jitter but no drift.
- **Plate timing can be checked from per-frame mean luma:**
  ```
  ffprobe -v error -f lavfi -i "movie=plates.mov,signalstats" -show_entries frame=pts_time:frame_tags=lavfi.signalstats.YAVG -of csv=p=0 > yavg.csv
  ```
  Segment on jumps above about 0.3 (8-/10-bit scale). Every patch should come out as exactly N frames. Patches below about 0.2 nits merge, because they're under the camera noise floor; the merged block should be a whole multiple of N.
- **Usable range:** below about 2 nits is camera noise and LED PWM; at or above about 1100–1200 nits is the shoulder and clip.
- **A grey ramp alone can't constrain a colour matrix.** Chromatic patches are needed.
- **The colorimeter can't validate camera-referred colour.** OpenVPCal calibrates the wall *for the camera* (it corrects for metamerism with narrow-band LEDs), so i1 chromaticities won't match the target. Use the i1 only for luminance and EOTF tracking, and for wall drift checks.
- **Possible thermal drift of red (open issue, 27 Nov):** the post-Cal-1 re-solve showed red about 7% low relative to G and B, while the OCIO only accounts for a single red reduction of about 9% and the shift was about 17%. The main hypothesis is that the red LEDs drifted as the wall warmed up between the morning pre-calibration shoot and the 13:00 post-calibration shoot. **Thermal Effects Removal is now enabled in ColorADEPT but hasn't been tested yet.** Warm-up time and wall thermal state are likely to matter for every capture.
- **Don't correct the same cast twice.** The wall OCIO already contains OpenVPCal's `camera_white_balance_matrix`. Any ingest transform has to be defined against Unreal's original rendered values (section 1), so the camera-side correction must not re-apply or double-count it.

## 6. Facts about the current Cal 1 OCIO (OpenVPCal export)

- Base: ACES studio config v2.1.0 / ACES 1.3 / OCIO 2.3. `scene_linear` = ACEScg. The view used is *Calibrated Output - CurvedWall - ITU-R BT.2020 - REDWideGamutRGB - EOTF_CS* (no rolloff).
- Recorded config settings: `target_EOTF ST 2084`, `target_gamut ITU-R BT.2020`, `calculation_order EOTF > CS`, `enable_plate_white_balance False`, `enable_gamut_compression True`, `enable_EOTF_correction True`. The EOTF correction assumes signal 1.0 = 100 nits.
- The *Calibration CSC* chain, from scene reference, in order:
  1. ACES2065-1 → linear BT.2020
  2. **`camera_white_balance_matrix`** (red × 0.910)
  3. **`target_to_screen`** (rows sum to 1, white-preserving)
  4. per-channel EOTF `GradingRGBCurveTransform` curves (R, G and B differ by at most about ±2%)
  5. ACES 1.3 gamut compression (in ACEScg)
  6. back through the inverse BT.2020 matrix

  Then AP0 → XYZ-D65 (Bradford), then BT.2020 PQ display.
- Post-calibration re-solve (27 Nov): `target_to_screen` ≈ identity within 3–7% (pre-calibration it was 1.72 / −0.63 on red), so the colour correction works. The camera WB matrix came out as red 1.094 against 0.910 pre-calibration; see the drift issue in section 5.
- Log3G10 decode parameters from the config (`LogCameraTransform`): base 10, log_side_slope 0.224282, lin_side_slope 155.975327, lin_side_offset 2.55975327, lin_side_break −0.01, followed by the RWG → ACES2065-1 matrix.

## 7. Settled design (2026-12-02)

**Reference & scope**
- Reference value = the patch's emissive value in UE's working space, **linear sRGB/Rec.709**, *before* the −0.464 EV nDisplay exposure. The nDisplay OCIO source is "Working Color Space". Ingesting patch 0.18 must give 0.18.
- Optimise for wall-emitted light. Also report how far the result deviates from the standard IDT on a ColorChecker.

**Architecture** ([ADR 0001](docs/adr/0001-end-to-end-ingest-solve-per-eye.md))
- One end-to-end solve per eye. The eyes are named **L / R**; R is always transmitted, L reflected.
- Absolute solve with all camera settings locked and logged. Report the per-eye scale in EV.
- Both eyes are filmed simultaneously from one patch sequence.

**Model & fit**
- `T_eye` is a 3×3 that maps linear RWG → linear Rec.709, using column vectors (`out = T · in`, the same convention as the OCIO `MatrixTransform`). Fit it in this output direction; never fit the forward matrix and invert it.
- Loss: ΔE_ITP (BT.2124, absolute luminance, reference 1.0 = 100 nits), initialised from linear least squares.
- Patches inside the wall OCIO's ACES 1.3 gamut-compression zone are `outside_model`: report them, never fit them.
- Move to a richer model only if held-out residuals show structure above the repeatability floor.

**Success metrics** (ΔE_ITP, held-out patches)
- Eye to eye mean < 1: the hard goal.
- Absolute mean < 2: the goal; < 1 is the stretch.
- Baseline: the standard IDT.
- Noise floor: repeat patches within a run, plus repeat runs.
- Set final thresholds after a repeatability run.

**Patch sequence v1**
- EXR format: 2560×1536 RGBA16F, compressed. One square of about ¼ of the wall area in the middle, black surround (OpenVPCal style).
- Camera framing: production distance, square fills 60–70% of vertical FOV, defocused against moiré.
- The UE player holds every image for the same number of frames (**12 @ 60 fps**) and plays the files in alphabetical order. Filenames are zero-padded.
- Order:
  1. **Setup frame** (shown paused for camera setup). It holds a 0.18 grey square, 0.17/0.19 helpers, a clipping check at the sequence's maximum value, a defocus border and a checklist.
  2. Start marker W-B-W-W-B, where W = 5.0 and the first W is the locator.
  3. Shuffled patches (seeded).
  4. End marker (start marker reversed).
- Content, about 250 patches:
  - grey ramp, 16 levels log-spaced over Y 0.02–10
  - 12 hues × 3 saturations × 3 levels (Y ≈ 0.1 / 1 / 5), every channel ≤ 10
  - saturated primaries and secondaries tagged `outside_model`
  - repeat patches (mid-grey, white, 3 colours, each ×4)
  - 20% held out (seeded)
- The **sequence manifest** stores each patch's half-float-exact reference value, role and order, plus a sequence ID.

**Capture & analysis**
- Capture: Media Express, both eyes at once, **1080p60 10-bit uncompressed YUV (v210) .mov**. UE's Blackmagic Media Source is set to "YUV 10-bit".
- Decode: configurable matrix and range, default BT.709 / legal. A one-time equivalence check against a UE media-texture EXR dump (source OCIO off, saturated patch) confirms the setting.
- Performance: read v210 directly from the .mov sample table via memmap, touching only the ROI pixel rows. Never decode full frames. ffmpeg is used for tests and as a fallback reader.
- Segmentation:
  - locate the start marker
  - lay out the known 12-frame cadence from there
  - check that the segment count from start to end matches the manifest (catches dropped or duplicated frames)
  - average the middle 8 frames of each patch
- ROIs:
  - detect the locator rectangle per eye
  - central ROI = inner 50% of it
  - 3×3 grid inside the patch for a non-uniformity report
  - preview with manual override, recorded in the manifest
- Thermal drift is out of scope for now. The user warms the wall up before every run.

**Output & validation**
- A standalone `.ocio` per run:
  - per-eye colour spaces `VRStream L/R ingest <run-id>`: `LogCameraTransform` (section 6 params) → linear RWG → `MatrixTransform T_eye`
  - the standard IDT as a comparison space
  - reference space and media-source destination explicitly `Linear Rec.709 (working)`; no reliance on UE's `aces_interchange` bridge
- Each run also gets an HTML report and a run manifest, bundled as a zip.
- Validation: apply the generated `.ocio` via PyOpenColorIO to the held-out patches. Then do one in-engine spot check of the media texture after OCIO.

**Tool**
- This repo, pulled on the MR Lab PC.
- Windows, Python 3.12 via **uv** (lockfile).
- Core library + CLI (`generate`, `analyze`, `solve`, `report`).
- A thin local **Streamlit** UI on top, taking file paths only (no uploads): Generate / Analyse / Result + downloads.

**Implementation notes (step 1, 2026-12-02)**

Decisions made while building, on top of the settled design. Code lives in `src/ingestcal/`.

*Sequence*
- **Patch count:** the content as specified gives 150 patches plus 10 markers, not "about 250": 16 grey + 108 colour + 6 primaries/secondaries + 20 repeats. All counts are `SequenceConfig` fields if more are needed.
- **Colour patches:**
  - saturation is HSV-style (`1 − min/max` of linear Rec.709), scaled to the requested luminance Y
  - if a channel would exceed 10, the whole value is scaled down, so Y is only ≈ the level
  - a luminance-weighted mix was tried first and rejected: even s = 0.25 blues landed in the gamut-compression zone
- **`outside_model`:**
  - all six primaries and secondaries are always tagged, including cyan, which is geometrically just inside the zone
  - any other patch is tagged if its reference value, converted to ACEScg, has an ACES 1.3 RGC distance above threshold − 0.05
  - the margin stands in for the wall OCIO's calibration matrices, which run before the compression. This is an approximation: check it against the real Cal 1 config once that config is in the repo.
- **Roles and the fit:**
  - only `grey` and `colour` patches can be fitted or held out (20%, seeded)
  - `repeat` patches stay out of both, reserved for the noise floor
  - `marker` and `setup` are never fitted
- **Reference values and sequence ID:** reference values are rounded to half float in the manifest. The sequence ID is a hash of the manifest content.

*Analysis*
- **Start marker:** the first frame whose score (min over W frames − max over B frames) is above half the best score.
- **End marker:** scored only at the frame the 12-frame cadence predicts. A global search is unsafe, because the tail of the start marker followed by a bright patch looks like an end marker.
- **Per-frame luma for marker search:** mean Y over 9 rows spread across 30–70% of the frame height.
- **Locator and ROI:**
  - the locator is the middle frame of the first W marker
  - the square is the bounding box of the pixels above the 5th/99.5th-percentile midpoint
  - the central ROI is the inner 50% in x and in y, with x snapped to whole 4:2:2 chroma pairs
- **Per-pixel decode:** chroma is upsampled by nearest neighbour, then YCbCr → R'G'B' → Log3G10 decode, then the mean in linear over the ROI and the middle 8 frames.
- **Reading:** one patch at a time, to bound memory (1080p: ~185 ms per patch, ~190 MB peak; superseded by step 3, which reads the whole square).
- **v210 reader:**
  - it parses the QuickTime sample table itself
  - it keeps the first `hdlr` it finds, because the `dhlr` inside `minf` would otherwise hide the `vide` media handler
  - rows are padded to 48-pixel groups (128 bytes each)

*Solve*
- **Initialisation:** linear least squares on row vectors, `c_row · X ≈ r_row`, giving `T = Xᵀ` (column vectors).
- **Refinement:** `scipy.optimize.least_squares` on the 720·(ΔI, ΔT, ΔP) residuals, i.e. it minimises the sum of ΔE_ITP².
- **PQ of negative LMS:** sign-preserving.
- **Per-eye scale in EV:** added in step 3 (see below).

*Tests*
- **Simulator** (`tests/support/simulator.py`):
  - eye path: exposure 0.725 → ACES 1.3 RGC in AP1 → camera matrix → noise (1% relative + 0.0005 absolute, about 1 code value, which dithers the 10-bit quantization) → Log3G10
  - ffmpeg zscale does R'G'B' → YCbCr BT.709 legal, independently of `ycbcr.py`
  - frame layout: square at 65% of frame height, deliberately off-centre; 41 setup frames, 23 trailing black frames
- **Test plates:** 192×108 for the end-to-end test. The reader test uses 200×112 to exercise v210 padding and partial pixel groups.
- **Baseline accuracy:** max |T − T_true| = 4.6e-4; held-out ΔE_ITP mean 0.058, max 0.16. The tests assert < 1e-3 and mean < 0.1.
- **Environment:** Windows Application Control on the dev laptop blocks the unsigned Python that uv installs, so `.venv` is built with `uv venv --python <python.org 3.12 python.exe>`. The same policy blocks the `ingestcal.exe` script launcher, so run the CLI as `uv run python -m ingestcal`.

**Implementation notes (step 2, 2026-12-02)**

- **Files:** `generate.write_sequence` writes `<order:04d>_<id>.exr` (setup is `0000`) plus `manifest.json`. It refuses a folder that already holds EXRs, because the UE player would play stale files too.
- **EXR:** 2560×1536 RGBA half, ZIP, alpha 1. The square is 992×992 (25.0% of the wall), exactly centred at x 784–1776, y 272–1264 (end-exclusive).
- **Setup frame:** it holds only exact values:
  - 0.18 square with the patch geometry
  - 32 px 1-px checker ring (0/1.0) just outside it, for the defocus check
  - 0.17 (top) / 0.19 (bottom) 200 px helpers on the left
  - clipping check on the right, at the max reference channel of the timed images (10.0)
  - checklist and sequence ID as binary 0.5 text (Pillow default font) in two columns above the ring
- **Manifest loading:** `sequence.load_manifest` recomputes the sequence ID and raises if the content was edited after generation.
- **Tests:** they read the EXRs back with OpenEXR and find the patch square from the locator EXR, not from the writer's constants. The checklist text is not tested.

**Implementation notes (step 3, 2026-12-02)**

Step 1 had already built reader → segmentation → ROI → solve for one eye. Step 3 added the rest of the design around it.

- **3×3 grid:** cells over the inner 80% of the detected square (keeps the defocused edge out), per patch, linear RWG, stored as `grid_by_id[id][row, column, channel]`. It is measured only; the fit uses the central ROI.
- **Reading the grid area (amends §7 "touching only the ROI pixel rows", agreed with the user):** analysis reads and decodes only the grid's inner 80% of the square, which contains the central ROI, one frame at a time into a linear mean image. The central ROI and grid are cut from that. 1080p (square 702 px): ~0.35 s per patch including the luma scan, ~240 MB peak, so roughly 1 min per eye for the full sequence.
- **Manual override:** it replaces the *square* (locator rectangle), not the central ROI, so the ROI and grid follow it. `detected_square` is always recorded next to the `square` actually used. CLI: `--square R=x0,y0,x1,y1` (end-exclusive). The override must lie inside the frame and be at least 16 px per side, or `analyze` raises before reading the plate.
- **Fallback reader:** `open_plate` falls back to `FfmpegReader` whenever the v210 reader can't parse the file (`ValueError`, `KeyError`, `struct.error`: other codec, no `moov`, missing atoms, size mismatch); ffmpeg then reports its own error if it can't read the file either. The ffmpeg reader keeps one pipe open and only moves forward; an earlier frame restarts it. `analyze` decodes a plate about twice this way. Tested with FFV1, which must match the v210 path bit for bit.
- **Per-eye scale:** `scale_ev = log2(Y(T·c) / Y(T_std·c))`, with `c` the sum of the fitted grey measurements, `T_std` = linear RWG → linear Rec.709 (column vectors) and Y the Rec.709 luminance row. It is the gain the ingest applies relative to the standard IDT; < 0 means the ingest darkens (the camera reads hotter than standard). Because `T` is linear, only the direction of `c` matters, not its level. Summing weights that direction towards the brighter greys (better SNR); kept deliberately.
- **Eye to eye:** `solve_eyes` solves L and R independently, then computes ΔE_ITP between `T_L·c_L` and `T_R·c_R` on the held-out patches.
- **Files:**
  - `analyze` writes `measurements.json`: per eye plate path, decode settings, start frame, square, detected square, ROI, and per patch the RGB and grid, in linear RWG.
  - `solve` writes `solve.json`: per eye `T`, scale and ΔE dicts, plus the eye-to-eye ΔE, with the matrix and scale conventions spelled out in the file.
  - Both files log their inputs (manifest / measurements paths) and every setting that shapes the numbers: hold and sampled frames, grid, grid span and central-ROI fraction; fit roles, exclusions, initialisation, loss and optimiser.
  - `solve` refuses measurements whose sequence ID differs from the manifest's.
- **Deferred, not missing:**
  - the ROI preview (detected square, ROI and grid drawn on the locator frame): step 5, Streamlit
  - the repeat-patch noise floor: step 4, report
  - the camera-settings log: step 4, run manifest

**Implementation notes (step 4, 2026-12-02)**

- **CLI:** `report --manifest --measurements --solve --camera L=… --camera R=… --run-id … --out run.zip`. The run ID must match `[A-Za-z0-9_-]+`. `report` refuses inputs whose sequence IDs differ, and it reads `T` from solve.json without re-solving.
- **Bundle (zip):** `<run-id>.ocio`, `report.html`, `run_manifest.json`, plus byte copies of every input under `inputs/` (manifest, measurements, solve, `camera_L/R.json`).
- **.ocio (`export.py`):**
  - profile 2.0 (only `LogCameraTransform` + `MatrixTransform`, so any OCIO 2.x can read it)
  - reference space `Linear Rec.709 (working)` (also the `scene_linear`/`default` roles), the per-eye spaces `VRStream L/R ingest <run-id>`, and `RED Log3G10 RWG (standard IDT)`
  - each space's `to_scene_reference` is `LogCameraTransform` (inverse = log → lin) → `MatrixTransform T`, with `T` written row-major as is: OCIO and `T` both use column vectors
- **Camera settings:** a free-form JSON per eye, required, logged verbatim in the run manifest and the report.
- **Run manifest:** run ID, sequence ID, inputs (path + sha256), camera settings, tool versions, and `validation`:
  - per eye: scale EV, held-out ΔE_ITP via the .ocio (mean / max), max relative difference between the .ocio and `T·c`, the standard-IDT held-out baseline, the noise floor, the 3×3 non-uniformity and the ColorChecker deviation
  - eye to eye
- **OCIO validation:** the config text that goes into the zip is parsed back, then applied with PyOpenColorIO to the Log3G10-encoded held-out measurements. It uses **`OPTIMIZATION_LOSSLESS`**, because the default CPU optimisation's fast log/pow is ~2e-5 relative off (lossless: ~1e-6, float32 through the log decode). The UE / default path error is negligible in ΔE.
- **Noise floor:** per eye, the `repeat` patches are grouped by reference value and ingested with that eye's `T`. A group's floor is the mean *pairwise* ΔE_ITP of its repeats; the floor is the mean over groups. Repeat *runs* are not covered yet.
- **Non-uniformity:** the grid cells are ingested with `T`, and each cell's Rec.709 luminance is divided by the centre cell's, averaged over all grey patches.
- **ColorChecker:** colour-science "ColorChecker24 - After November 2014", xyY D50 → linear Rec.709 D65 (Bradford), Y as published (white ≈ 0.9 = 90 nits). Camera value `c = IDT_std⁻¹ · cc` (the value the standard IDT maps to the patch); reported as ΔE_ITP(`T·c`, cc).
  - Use colour-science's `ITU-R BT.709`, not `sRGB`: its sRGB uses the rounded IEC matrix (2e-4 off).
- **Dependencies:**
  - `opencolorio==2.4.2` is pinned because Windows Application Control on the dev laptop blocks the PyOpenColorIO DLL in 2.6.0 and 2.3.2. Relax it on the lab PC if needed.
  - colour-science's "matplotlib missing" warning is suppressed.
- **Simulated run (192×108):** held-out ΔE_ITP via .ocio L 0.058 / R 0.046, standard IDT 8.9 / 7.3, noise floor 0.030, eye to eye 0.054, .ocio vs `T·c` < 1e-6 relative.

**Implementation notes (step 5, 2026-12-02)**

- **Start:** `uv run python -m streamlit run src/ingestcal/app.py`. `.streamlit/config.toml` turns off Streamlit's usage statistics and runs headless.
- **The UI drives the CLI:** every action builds CLI arguments and calls `ingestcal.cli.main`. The page shows the command line and its output, so a UI run can be repeated from the shell. The only library call that isn't a CLI call is the ROI preview.
- **Tabs:**
  - Generate: seed, folder.
  - Analyse: manifest, both plates, decode matrix/range, per-eye square override, *Preview ROIs*, *Analyse and solve* (writes `measurements.json` + `solve.json` into one folder).
  - Result: camera JSONs, run ID, zip path, *Build report*, then downloads (zip, .ocio, report.html) and the run manifest's `validation`.
- **ROI preview (`preview.locator_preview`):**
  - it runs analysis steps 1–3 through the shared `analyze.locate`, so the preview can't disagree with `analyze`, and a dropped-frame cadence error already shows at preview time
  - image: the locator's Y codes as grey (0…1023 → 0…255) with 1 px outlines on the rectangles' own edge pixels. Colours: grid cyan, central ROI red, detected square yellow (only when overridden), square used green.
- **Tests:** only the preview is a test seam (agreed with the user). The UI is untested; it was smoke-run once with `AppTest` through all three tabs, including an override.
- **Dependencies:** `streamlit` 1.68 (with pyarrow) loads under the dev laptop's Application Control.

## 8. Implementation order

1. Synthetic end-to-end test: known `T` → simulated eye path → Log3G10 → YUV → v210 .mov (ffmpeg) → the tool must recover `T` and reproduce the reference values.
2. `generate` (EXRs + setup frame + sequence manifest).
3. v210 reader → segmentation → ROI sampling → solve.
4. OCIO export, report, run manifest.
5. Streamlit UI.

## 9. Working conventions

- Explain matrix direction explicitly every time (forward vs inverse, row vs column vectors). The user has caught direction errors before.
- Everything in linear unless stated otherwise. Show the numbers, not "looks better".
- Every output file is reproducible from inputs and a config / manifest. Log all settings.
- Keep it minimal. The only UI is the thin Streamlit layer; all logic lives in the library/CLI.
- Performance matters: plates are ~20 GB per eye, so only read the pixels you need.
