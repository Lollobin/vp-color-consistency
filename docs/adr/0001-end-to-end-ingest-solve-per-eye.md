# 0001 — End-to-end ingest solve per eye

Status: accepted (2026-12-02)

## Context

Each eye sees a reference value `r` (linear Rec.709, column vector) through
`c_eye = Cam_eye(Mirror_eye(Wall(r)))`, where `c` is the decoded linear RWG
camera signal. The ingest needs the inverse of this whole composition.

An earlier approach factorised it: solve the camera without the mirror
(`M_without`), with the mirror (`M_with`), and derive the beam splitter as
`M_mirror = M_with · M_without⁻¹` (column vectors: `M_with = M_mirror · M_without`).

## Decision

Solve one ingest transform `T_eye` per eye directly from patches filmed through
the eye's real optical path. Fit in the output direction: minimise ΔE_ITP between
`T_eye · c` and `r`, rather than fitting the forward matrix and inverting it.
`T_eye` maps linear RWG → linear Rec.709 and goes into the OCIO `MatrixTransform`
as is (OCIO convention `out = M · in`).

## Why

- Production only ever uses the product. Solving the factors separately compounds
  two solve errors and gains no accuracy.
- The factorised approach needs identical settings with and without the mirror, and
  in practice it can't have them: the mirror costs ~1 stop, and the camera without
  the mirror can't see the same wall area from the same angle and position.
- A beam splitter is a spectral, angle-dependent filter. It behaves like a 3×3 only
  together with this particular wall, so a "reusable mirror matrix" is an illusion.
- The wall chain (−0.464 EV, OpenVPCal camera WB matrix, `target_to_screen`) is
  part of the measured path, so double-correcting it becomes structurally impossible.

## Consequences

- `T_eye` is valid only for one wall-calibration state, mirror alignment, lens/focal
  length and set of locked camera settings. If any of these changes, re-shoot Cal 2.
- No camera characterisation can be reused across wall states or walls.
- The camera / mirror / wall breakdown is lost. A no-mirror run remains available as
  an optional diagnostic (mirror differential) for thesis analysis, never as product.
- Revisit if wall recalibration becomes so frequent that re-shooting Cal 2 becomes the bottleneck,
  or if a portable camera model is needed.
