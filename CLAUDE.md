# CLAUDE.md — Camera Ingest Calibration Tool (VRStream / TU Wien MR Lab)

Context file for Claude Code. Read fully before proposing designs or writing code.
The first session will use the grill-me skill to settle the architecture and the open questions at the bottom: **do not start implementing until those are answered.** Nothing in this file decides the architecture of the camera-side calibration (Cal 2/3); that design work is Claude Code's job together with the user.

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
- **Cal 2 / Cal 3 — camera ingest and beam splitter (this tool): architecture still open.** The user's earlier ideas are listed here as background only, not as decisions:
  - an ingest chain built by hand from OpenVPCal's matrices (ACES2065-1 → Linear RWG → `camera_white_balance_matrix` → Linear BT.2020 → `target_to_screen` inverse → Linear Rec.709/sRGB). It worked but was tedious and imperfect.
  - a separate beam-splitter differential solved with numpy least squares (`M_mirror = M_with · M_without⁻¹`). It needs identical settings for the with- and without-mirror runs.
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

## 7. Design space (input for grill-me, not decisions)

Possible approaches for the correction model, with tradeoffs to discuss:

| Model | Pros | Cons |
|---|---|---|
| 3×3 matrix in linear (per eye) | Robust, few patches needed, invertible, easy to explain, exact in OCIO (`MatrixTransform`) | Can't fix non-linearities or hue-dependent errors |
| 3×3 + per-channel 1D curves | Also captures per-channel tone non-linearity; still compact | More patches; risk of fitting noise at the low end |
| Root-polynomial or polynomial regression | Better on saturated colours; root-poly is exposure-invariant | Not native in OCIO, so it would have to be baked to a LUT |
| 3D LUT (`.cube` / CLF via `FileTransform`) | Can represent anything | Needs many patches plus smoothing; overfits camera noise; harder to justify and to validate |

Other topics the design has to cover:
- the reference definition, and how camera exposure and global scale are handled
- input and output colour spaces of the ingest OCIO, i.e. what the Composure / media source path expects
- one end-to-end solve per eye, or separating the camera and mirror effects
- patch set design, playback timing, segmentation and sampling, and how they're validated
- the per-patch report and metrics, eye-to-eye comparison, and validation on held-out patches
- making each run replicable from its recorded inputs and settings

## 8. Open questions (grill-me these first)

1. **Architecture of Cal 2/3:** one end-to-end solve per eye through the mirror, a separate camera solve plus mirror differential, or something else?
2. **Reference colour space and normalisation:** which exact space are the patch values defined in? Which space does the ingest output go to (Composure / media source working space)? How are camera exposure and scale handled?
3. **Patch set:** how many patches, which levels, and is there one sequence for both eyes (both cameras recording at the same time) or one shoot per eye?
4. **Model:** which model to start with, and what evidence would justify a more complex one?
5. **Plate source:** DeckLink .mov recorded by which app, with which codec and bit depth? Legal or full range? Are both cameras recorded at the same time?
6. **Thermal state / drift:** warm-up protocol, drift-check patches, and the outcome of testing Thermal Effects Removal.
7. **Where the tool lives:** repo location (TU Wien GitLab / Azure DevOps / Perforce), OS (Windows wall PC vs CachyOS laptop), and Python version.
8. **Success criteria for the thesis:** which metric and threshold counts as "calibrated" (e.g. mean ΔE below X on the validation set, eye-to-eye difference below Y)?

## 9. Working conventions

- Explain matrix direction explicitly every time (forward vs inverse, row vs column vectors). The user has caught direction errors before.
- Everything in linear unless stated otherwise. Show the numbers, not "looks better".
- Every output file is reproducible from inputs and a config / manifest. Log all settings.
- Keep it minimal: no GUI unless asked.
