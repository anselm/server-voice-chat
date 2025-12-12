from pathlib import Path
import sys

import numpy as np

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from webrtc import _resample_pcm16


def test_resample_identity():
    data = np.array([0, 1000, -2000, 1234], dtype=np.int16)
    out = _resample_pcm16(data, 16000, 16000)
    assert np.array_equal(out, data)


def test_resample_basic_upsample():
    data = np.array([0, 32767], dtype=np.int16)
    out = _resample_pcm16(data, 8000, 16000)
    assert len(out) == 4
    assert out[0] == 0
    assert out[-1] == 32767
