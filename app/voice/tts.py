"""Text-to-speech providers (plan V5 §5: Kokoro-82M on CPU first, Hindi + English).

Kokoro lang codes: 'h' Hindi (espeak-ng G2P via misaki; bundled through espeakng-loader),
'a' American English, 'b' British English. Voices: hf_alpha / hf_beta (Hindi female),
hm_omega / hm_psi (Hindi male), af_heart, bf_emma ... (English). Output is 24 kHz.
Templates use a female first person in Hindi ("बोल रही हूँ"), so default voices are female.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

from app.voice.audio import Audio, float_to_pcm16
from app.voice.normalize import normalize_for_tts

KOKORO_RATE = 24_000
# Kokoro-82M languages used here (Hindi via espeak-ng G2P). No other workbook language has a
# Kokoro voice; the language matrix reads this.
KOKORO_LANG_CODES = {"Hindi": "h", "English": "a"}


@dataclass(frozen=True)
class Speech:
    audio: Audio
    spoken_text: str     # normalised text actually synthesised
    latency_s: float


class TextToSpeech(Protocol):
    name: str

    def synthesize(self, text: str, language: str) -> Speech: ...


class KokoroTTS:
    def __init__(self, *, voices: dict[str, str] | None = None, speed: float = 1.0,
                 device: str | None = None, repo_id: str = "hexgrad/Kokoro-82M"):
        from kokoro import KPipeline  # optional dependency

        self.name = "kokoro-82m"
        self.voices = {"Hindi": "hf_alpha", "English": "af_heart", **(voices or {})}
        self.lang_codes = dict(KOKORO_LANG_CODES)
        self.speed = speed
        started = time.perf_counter()
        self._pipelines = {lang: KPipeline(lang_code=code, repo_id=repo_id, device=device)
                           for lang, code in self.lang_codes.items()}
        self.load_s = time.perf_counter() - started

    def synthesize(self, text: str, language: str) -> Speech:
        import numpy as np

        lang = language if language in self._pipelines else "English"
        spoken = normalize_for_tts(text, lang)
        started = time.perf_counter()
        chunks = []
        for result in self._pipelines[lang](spoken, voice=self.voices[lang], speed=self.speed):
            audio = getattr(result, "audio", None)
            if audio is None and isinstance(result, tuple):
                audio = result[2]
            if audio is not None:
                chunks.append(np.asarray(audio.cpu() if hasattr(audio, "cpu") else audio))
        samples = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        return Speech(Audio(float_to_pcm16(samples), KOKORO_RATE), spoken,
                      time.perf_counter() - started)


class SilentTTS:
    """Test/dry-run provider: silence whose length scales with the text (≈14 chars/s)."""

    name = "silent"

    def __init__(self, rate: int = KOKORO_RATE):
        self.rate = rate
        self.spoken: list[str] = []

    def synthesize(self, text: str, language: str) -> Speech:
        spoken = normalize_for_tts(text, language)
        self.spoken.append(spoken)
        seconds = max(0.3, len(spoken) / 14)
        return Speech(Audio(b"\x00\x00" * int(seconds * self.rate), self.rate), spoken, 0.0)
