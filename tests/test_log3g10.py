"""Log3G10 against RED's published anchor values (RED white paper, Log3G10/RWG).

18% grey encodes to 1/3 by design; linear 0 encodes to ~0.0916 (offset black).
"""

import numpy as np
import pytest

from ingestcal.log3g10 import log3g10_decode, log3g10_encode


@pytest.mark.parametrize(
    ("linear", "log"),
    [
        (0.18, 1.0 / 3.0),
        (0.0, 0.0916),
    ],
)
def test_published_anchor_values(linear, log):
    assert log3g10_encode(linear) == pytest.approx(log, abs=1e-4)
    assert log3g10_decode(log) == pytest.approx(linear, abs=1e-4)


def test_decode_inverts_encode_across_toe_and_highlights():
    # -0.05 sits on the linear toe segment (below the -0.01 break); 150 is near Log3G10's top.
    linear = np.array([-0.05, -0.01, 0.0, 0.002, 0.18, 1.0, 10.0, 150.0])
    np.testing.assert_allclose(log3g10_decode(log3g10_encode(linear)), linear, rtol=1e-12, atol=1e-12)
