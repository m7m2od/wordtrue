"""Audio in, 16 kHz mono float32 out. Also the noise and phone-line effects, and turn detection."""
import io
from collections import deque

import librosa
import numpy as np
import soundfile as sf

RATE = 16000
MAX_SECONDS = 60


class BadAudio(ValueError):
    pass


def decode(source, limit=MAX_SECONDS):
    try:
        with sf.SoundFile(io.BytesIO(source) if isinstance(source, bytes) else source) as f:
            if f.frames > limit * f.samplerate:
                raise BadAudio(f"Audio is longer than {limit} seconds. Split it into shorter clips.")
            samples, rate = f.read(dtype="float32", always_2d=True), f.samplerate
    except (sf.LibsndfileError, RuntimeError) as e:
        raise BadAudio("This file is not audio we can read. Use WAV, FLAC, OGG or MP3.") from e
    mono = samples.mean(axis=1)
    if not len(mono) or not np.isfinite(mono).all():
        raise BadAudio("This file has no usable sound in it.")
    return mono if rate == RATE else librosa.resample(mono, orig_sr=rate, target_sr=RATE)


def degrade(x, condition, rng):
    """condition: clean, noisy (room noise) or phone (narrow band, light noise)."""
    if condition == "phone":
        spectrum = np.fft.rfft(x)
        hz = np.fft.rfftfreq(len(x), 1 / RATE)
        spectrum[(hz < 300) | (hz > 3400)] = 0
        x = np.fft.irfft(spectrum, len(x))
    if condition != "clean":
        snr = rng.uniform(4, 10) if condition == "noisy" else rng.uniform(14, 20)
        noise = np.cumsum(rng.standard_normal(len(x)))  # brown noise: most energy is low, like a room
        noise = noise - np.convolve(noise, np.ones(400) / 400, "same") + rng.standard_normal(len(x))
        noise *= np.sqrt(np.mean(x ** 2) / (np.mean(noise ** 2) * 10 ** (snr / 10)))
        x = x + noise
    return (x / max(1.0, float(np.abs(x).max()))).astype("float32")


def peaks(x, bars=120):
    """Loudness outline for the dashboard."""
    parts = np.array_split(np.abs(x), min(bars, len(x)))
    top = np.array([p.max() for p in parts])
    return [round(float(v), 3) for v in top / max(top.max(), 1e-6)]


class TurnDetector:
    """Find speech by loudness. A short pause gives "pause", so the caller can ask turns.finished(); long silence gives "end"."""
    FRAME = 320  # 20 ms
    PAUSE = 12  # frames, 240 ms

    def __init__(self, silence_ms=700):
        self.silence_frames = max(1, silence_ms // 20)
        self.floor, self.talking, self.loud, self.quiet = .003, False, 0, 0
        self.before = deque(maxlen=20)  # 400 ms kept from before speech, so the first word is whole
        self.rest = np.zeros(0, "float32")

    def feed(self, samples):
        """Yield (event, frame): start, speech, pause or end. A start frame includes the audio just before it."""
        data = np.concatenate([self.rest, samples])
        cut = len(data) // self.FRAME * self.FRAME
        self.rest = data[cut:]
        for i in range(0, cut, self.FRAME):
            frame = data[i:i + self.FRAME]
            level = float(np.sqrt(np.mean(frame ** 2)))
            loud = level > max(.008, self.floor * 3)
            if not self.talking:
                self.floor = .95 * self.floor + .05 * min(level, .05)
                self.before.append(frame)
                self.loud = self.loud + 1 if loud else 0
                if self.loud >= 4:
                    self.talking, self.quiet = True, 0
                    yield "start", np.concatenate(self.before)
                    self.before.clear()
            else:
                self.quiet = 0 if loud else self.quiet + 1
                if self.quiet >= self.silence_frames:
                    self.talking, self.loud = False, 0
                    yield "end", frame
                else:
                    yield "pause" if self.quiet == self.PAUSE else "speech", frame
