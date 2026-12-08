"""Minimal audio helpers (standard library + optional numpy). Audio is never stored by default."""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass

STT_RATE = 16_000


@dataclass(frozen=True)
class Audio:
    pcm16: bytes          # little-endian signed 16-bit mono
    sample_rate: int

    @property
    def duration_s(self) -> float:
        return len(self.pcm16) / 2 / self.sample_rate if self.sample_rate else 0.0

    def to_wav(self) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.sample_rate)
            w.writeframes(self.pcm16)
        return buf.getvalue()


def from_wav(data: bytes) -> Audio:
    """Decode a PCM WAV (any rate, mono or stereo) to mono 16-bit."""
    with wave.open(io.BytesIO(data), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("only 16-bit PCM WAV is supported")
        channels, rate = w.getnchannels(), w.getframerate()
        frames = w.readframes(w.getnframes())
    if channels == 1:
        return Audio(frames, rate)
    import numpy as np

    samples = np.frombuffer(frames, dtype="<i2").reshape(-1, channels).mean(axis=1)
    return Audio(samples.astype("<i2").tobytes(), rate)


def float_to_pcm16(samples) -> bytes:
    import numpy as np

    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def pcm16_to_float(pcm16: bytes):
    import numpy as np

    return np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0


def resample(audio: Audio, rate: int) -> Audio:
    """Linear-interpolation resample (adequate for speech into 16 kHz STT)."""
    if audio.sample_rate == rate or not audio.pcm16:
        return Audio(audio.pcm16, rate) if audio.sample_rate == rate else audio
    import numpy as np

    x = pcm16_to_float(audio.pcm16)
    n_out = int(round(len(x) * rate / audio.sample_rate))
    positions = np.linspace(0, len(x) - 1, n_out)
    return Audio(float_to_pcm16(np.interp(positions, np.arange(len(x)), x)), rate)


def silence(seconds: float, rate: int = STT_RATE) -> Audio:
    return Audio(b"\x00\x00" * int(seconds * rate), rate)


def concat(parts: list[Audio], gap_s: float = 0.15) -> Audio:
    if not parts:
        return Audio(b"", 24_000)
    rate = parts[0].sample_rate
    gap = b"\x00\x00" * int(gap_s * rate)
    return Audio(gap.join(resample(p, rate).pcm16 for p in parts), rate)
