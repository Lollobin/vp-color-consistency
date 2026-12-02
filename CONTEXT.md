# Camera Ingest Calibration (VRStream)

Calibrates the camera ingest of a stereo ICVFX rig so that filmed LED-wall content reproduces the values Unreal rendered.

## Language

### Calibration stages

**Wall calibration** (Cal 1):
The OpenVPCal solve that maps Unreal content to LED wall light for the camera. Done outside this tool; treated as a fixed part of the wall chain.
_Avoid_: wall OCIO (when the calibration itself is meant, not the file)

**Ingest calibration** (Cal 2/3):
Solving one ingest transform per eye from filmed patches. Covers camera and beam splitter together.
_Avoid_: camera calibration, mirror calibration

### Signal chain

**Reference value**:
A patch's emissive material value in Unreal's working colour space (currently linear sRGB/Rec.709), *before* the nDisplay exposure. The single ground truth that ingested plates must reproduce.
_Avoid_: scene-linear value, rendered value, target value

**Wall chain**:
Everything between a reference value and the light leaving the wall: nDisplay exposure (−0.464 EV), wall calibration OCIO, PQ encode, HELIOS, LED panels.
_Avoid_: wall pipeline, display chain

**Eye**:
One of the two cameras together with its optical path through the beam splitter. Named **L** or **R** by stereo meaning; on this rig R is always the transmitted eye and L the reflected one.
_Avoid_: camera (when the mirror path is implied), transmitted/reflected eye as a name

**Eye path**:
The full measured map from reference value to an eye's Log3G10/RWG signal: wall chain + mirror + lens + camera.

**Ingest transform**:
The per-eye inverse of the eye path: Log3G10/RWG → working colour space linear. Absolute, including global scale, so it is only valid for the camera settings it was solved with.
_Avoid_: IDT (that's the standard one), camera LUT

**Standard IDT**:
RED's generic Log3G10/RWG → working space conversion, with no wall or mirror knowledge. Used only as a comparison baseline.

**Mirror differential**:
A diagnostic measurement of the beam splitter's contribution (eye with vs. without mirror). Not part of the ingest transform.

### Measurement

**Patch**:
A single uniform reference value shown as a square in the middle of the wall, on a black surround, for the sequence's hold time.

**Marker**:
A patch with a fixed role in the start/end code of a patch sequence, used for segmentation and timing checks. The first white marker is the **locator** that the patch rectangle is detected from.

**Setup frame**:
The first image of a patch sequence, shown paused for as long as needed for camera framing, exposure and clipping checks. It is not a patch: analysis starts at the start marker.

**Sequence manifest**:
The record of a patch sequence: every patch's exact (half-float) reference value, role and order. It links filmed segments to reference values.
_Avoid_: playlist

**Patch sequence**:
An ordered set of patches with one shared hold time (currently 12 frames at 60 fps), played once and filmed by both eyes at the same time.

**Held-out patch**:
A patch excluded from the solve and used only to evaluate it.

**Central ROI**:
The region in the middle of a patch whose samples feed the solve. Other ROIs are measured only to report spatial non-uniformity.

**Run**:
One capture of a patch sequence, plus its manifest of every setting needed to reproduce the solve.

## Relationships

- An **ingest transform** is only valid for the **wall calibration** and locked camera settings of the **run** it was solved from.
- Because the **eye path** includes the **wall chain**, the ingest transform implicitly undoes the nDisplay exposure and the wall calibration's camera white-balance matrix. Nothing may correct those separately.
