"""Has the speaker finished? Uses Smart Turn v3.2 by Pipecat (BSD-2), github.com/pipecat-ai/smart-turn."""
from functools import cache
from pathlib import Path

import numpy as np

from .audio import RATE

MODEL = Path(__file__).parent.parent / "models" / "turn" / "smart-turn-v3.2-cpu.onnx"


@cache
def _load():
    import onnxruntime
    from transformers import WhisperFeatureExtractor
    return onnxruntime.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"]), WhisperFeatureExtractor(chunk_length=8)


def finished(x):
    """Chance (0 to 1) that the turn is complete. 0 without the model file, so the silence limit decides."""
    if not MODEL.exists():
        return 0.0
    session, features = _load()
    x = x[-8 * RATE:]
    x = np.pad(x, (8 * RATE - len(x), 0))  # the model expects the speech at the end of the window
    mel = features(x, sampling_rate=RATE, return_tensors="np", padding="max_length", max_length=8 * RATE,
                   truncation=True, do_normalize=True).input_features.astype("float32")
    return float(session.run(None, {"input_features": mel})[0].reshape(-1)[0])
