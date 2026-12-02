"""RED Log3G10 transfer function.

Parameters as in the Cal 1 OCIO's ``LogCameraTransform`` (CLAUDE.md section 6):
base 10, log_side_slope 0.224282, lin_side_slope 155.975327,
lin_side_offset 2.55975327, lin_side_break -0.01. Equivalent to RED's form
``y = 0.224282 * log10((x + 0.01) * 155.975327 + 1)``, with a linear toe below the break.
"""

import numpy as np

LOG_SIDE_SLOPE = 0.224282
LIN_SIDE_SLOPE = 155.975327
LIN_SIDE_OFFSET = 2.55975327
LIN_SIDE_BREAK = -0.01

# Linear toe y = TOE_SLOPE * (x - LIN_SIDE_BREAK); slope matched to the log segment at the break
# (OCIO derives it the same way: value and first derivative are continuous).
_Y_BREAK = LOG_SIDE_SLOPE * np.log10(LIN_SIDE_SLOPE * LIN_SIDE_BREAK + LIN_SIDE_OFFSET)
_TOE_SLOPE = LOG_SIDE_SLOPE * LIN_SIDE_SLOPE / (
    (LIN_SIDE_SLOPE * LIN_SIDE_BREAK + LIN_SIDE_OFFSET) * np.log(10.0)
)


def log3g10_encode(linear):
    """Linear → Log3G10 code value (0–1 signal, not 10-bit)."""
    x = np.asarray(linear, dtype=np.float64)
    log_arg = np.maximum(LIN_SIDE_SLOPE * x + LIN_SIDE_OFFSET, 1e-12)
    log_seg = LOG_SIDE_SLOPE * np.log10(log_arg)
    toe_seg = _Y_BREAK + _TOE_SLOPE * (x - LIN_SIDE_BREAK)
    y = np.where(x >= LIN_SIDE_BREAK, log_seg, toe_seg)
    return y if y.ndim else float(y)


def log3g10_decode(log):
    """Log3G10 code value (0–1 signal) → linear."""
    y = np.asarray(log, dtype=np.float64)
    log_seg = (10.0 ** (y / LOG_SIDE_SLOPE) - LIN_SIDE_OFFSET) / LIN_SIDE_SLOPE
    toe_seg = LIN_SIDE_BREAK + (y - _Y_BREAK) / _TOE_SLOPE
    x = np.where(y >= _Y_BREAK, log_seg, toe_seg)
    return x if x.ndim else float(x)
