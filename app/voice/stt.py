"""Speech-to-text providers (plan V5 §5: faster-whisper small, CPU INT8 first).

The contract returns text plus the evidence needed to *refuse* a transcript: language,
average log-probability and no-speech probability. The voice session treats low-confidence
or known-hallucination output as "unclear" and asks the retailer to repeat (CS18); it is
never passed on as a guessed order.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Protocol

from app.voice.audio import STT_RATE, Audio, pcm16_to_float, resample

WHISPER_CODES = {"Hindi": "hi", "English": "en", "Tamil": "ta", "Telugu": "te", "Kannada": "kn",
                 "Malayalam": "ml", "Marathi": "mr", "Gujarati": "gu", "Bengali": "bn",
                 "Assamese": "as"}  # Odia is not in Whisper's tokenizer: never claimed
CODE_TO_LANGUAGE = {v: k for k, v in WHISPER_CODES.items()}

# Whisper's well-known outputs on silence/noise (YouTube-style training artefacts).
HALLUCINATIONS = (
    "thank you for watching", "thanks for watching", "please subscribe", "subscribe",
    "like and subscribe", "सब्सक्राइब", "धन्यवाद देखने के लिए", "amara.org", "subtitles by",
)


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None          # workbook language name, e.g. "Hindi"
    language_probability: float
    avg_logprob: float            # mean over segments; closer to 0 is more confident
    no_speech_prob: float
    audio_s: float
    latency_s: float
    segments: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ConfidencePolicy:
    min_avg_logprob: float = -1.0
    max_no_speech_prob: float = 0.6
    min_audio_s: float = 0.25

    def problem(self, t: Transcript) -> str | None:
        text = t.text.strip()
        if t.audio_s < self.min_audio_s or not text:
            return "no_speech"
        if t.no_speech_prob > self.max_no_speech_prob:
            return "no_speech"
        if t.avg_logprob < self.min_avg_logprob:
            return "low_confidence"
        if any(h in text.lower() for h in HALLUCINATIONS) and len(text.split()) <= 8:
            return "hallucination"
        if is_repetitive(text):
            return "repetition"
        return None


def is_repetitive(text: str) -> bool:
    """Greedy-decoding loops ("आए आए आए ...", "वावावा"): highly compressible or one token looping."""
    import zlib

    compact = text.replace(" ", "")
    if len(compact) >= 24 and len(compact.encode()) / max(len(zlib.compress(compact.encode())), 1) > 3.0:
        return True
    words = text.split()
    run = best = 1
    for prev, cur in zip(words, words[1:]):
        run = run + 1 if cur == prev else 1
        best = max(best, run)
    return best >= 4


_PUNCT = str.maketrans({c: " " for c in ",.।?!;:"})


def is_prompt_echo(text: str, prompt: str | None) -> bool:
    """Whisper sometimes emits its own initial prompt ("पीस, सफ़ोला, लीटर।") instead of speech."""
    if not prompt:
        return False
    words = text.translate(_PUNCT).lower().split()
    vocab = set(prompt.translate(_PUNCT).lower().split())
    return bool(words) and sum(w in vocab for w in words) / len(words) >= 0.6


def transcribe_robust(stt: "SpeechToText", audio: Audio, hint: str | None,
                      policy: ConfidencePolicy, alternatives: tuple[str, ...] = ()) -> tuple[Transcript, str | None]:
    """Session-language decode first; if it fails the gate, one retry per alternative language.

    Keeps the common case to one decoder pass while letting a retailer switch to English
    without being stuck in "please repeat" (CS05). Returns (transcript, problem).
    """
    first = stt.transcribe(audio, language_hint=hint)
    problem = policy.problem(first)
    if problem in (None, "no_speech"):
        return first, problem
    best, best_problem, spent = first, problem, first.latency_s
    for alt in alternatives:
        if alt == hint:
            continue
        retry = stt.transcribe(audio, language_hint=alt)
        spent += retry.latency_s
        if policy.problem(retry) is None:
            best, best_problem = retry, None
            break
    from dataclasses import replace

    return replace(best, latency_s=spent), best_problem


class SpeechToText(Protocol):
    name: str

    def transcribe(self, audio: Audio, language_hint: str | None = None) -> Transcript: ...


class FasterWhisperSTT:
    """faster-whisper (CTranslate2). Loaded once; never reloaded per turn.

    language_mode:
      "session": decode in the session language: one encoder pass (default, measured faster).
                 An English switch is still caught: asked for explicitly, or transliterated
                 English in Devanagari is recognised, and the session language then changes.
      "auto":    detect among ``allowed`` languages first (extra encoder pass, ~1 s on CPU).
    """

    def __init__(self, model: str = "small", *, device: str = "cpu", compute_type: str = "int8",
                 beam_size: int = 1, language_mode: str = "session",
                 allowed: tuple[str, ...] = ("Hindi", "English"), cpu_threads: int = 4,
                 vad_filter: bool = True, initial_prompt: str | None = None,
                 temperature: float = 0.0, max_new_tokens: int = 128):
        from faster_whisper import WhisperModel  # optional dependency

        self.name = f"faster-whisper-{model}-{device}-{compute_type}"
        started = time.perf_counter()
        self.model = WhisperModel(model, device=device, compute_type=compute_type,
                                  cpu_threads=cpu_threads)
        self.load_s = time.perf_counter() - started
        self.beam_size = beam_size
        self.language_mode = language_mode
        self.allowed_codes = [WHISPER_CODES[l] for l in allowed if l in WHISPER_CODES]
        self.allowed_languages = tuple(l for l in allowed if l in WHISPER_CODES)
        self.vad_filter = vad_filter
        # One greedy pass: Whisper's default temperature fallback re-decodes uncertain audio
        # several times (measured up to ~18 s); uncertain audio is re-asked instead (CS18).
        self.temperature = temperature
        self.max_new_tokens = max_new_tokens
        # Biases spelling of brand names without forcing them (keeps STT honest). Generic words
        # (पीस, लीटर) were dropped from it: measured to be echoed back on unclear audio.
        self.initial_prompt = initial_prompt if initial_prompt is not None else (
            "Parachute, Saffola, Livon, Set Wet, Nihar, Marico. पैराशूट, सफ़ोला।")
        self.prompt_echoes = 0

    def _pick_language(self, samples, hint_code: str | None) -> tuple[str | None, float]:
        if self.language_mode != "auto":
            return hint_code, 1.0
        try:
            _, _, probs = self.model.detect_language(samples)
        except Exception:  # older faster-whisper: no standalone detector
            return hint_code, 0.0
        allowed = [(code, p) for code, p in probs if code in self.allowed_codes]
        if not allowed:
            return hint_code, 0.0
        code, p = max(allowed, key=lambda x: x[1])
        return code, p

    def _decode(self, samples, code: str | None, prompt: str | None):
        segments, info = self.model.transcribe(
            samples, language=code, beam_size=self.beam_size, vad_filter=self.vad_filter,
            condition_on_previous_text=False, initial_prompt=prompt,
            without_timestamps=True, temperature=self.temperature,
            max_new_tokens=self.max_new_tokens, repetition_penalty=1.1)
        return list(segments), info  # decoding happens while iterating

    def transcribe(self, audio: Audio, language_hint: str | None = None) -> Transcript:
        started = time.perf_counter()
        audio16 = resample(audio, STT_RATE)
        samples = pcm16_to_float(audio16.pcm16)
        hint = WHISPER_CODES.get(language_hint or "")
        code, p = self._pick_language(samples, hint)
        segs, info = self._decode(samples, code, self.initial_prompt)
        text = " ".join(s.text.strip() for s in segs).strip()
        if is_prompt_echo(text, self.initial_prompt):   # re-decode once without the prompt
            self.prompt_echoes += 1
            segs, info = self._decode(samples, code, None)
            text = " ".join(s.text.strip() for s in segs).strip()
        avg = sum(s.avg_logprob for s in segs) / len(segs) if segs else -10.0
        no_speech = max((s.no_speech_prob for s in segs), default=1.0)
        lang_code = code or info.language
        return Transcript(
            text=text, language=CODE_TO_LANGUAGE.get(lang_code), language_probability=p or
            float(getattr(info, "language_probability", 0.0)), avg_logprob=avg,
            no_speech_prob=no_speech, audio_s=audio16.duration_s,
            latency_s=time.perf_counter() - started, segments=[s.text for s in segs])


class ScriptedSTT:
    """Test/dry-run provider: returns queued transcripts (or a fixed confidence profile)."""

    name = "scripted"

    def __init__(self, texts: list[str] | None = None, *, avg_logprob: float = -0.2,
                 no_speech_prob: float = 0.01, language: str | None = None):
        self.texts = list(texts or [])
        self.avg_logprob = avg_logprob
        self.no_speech_prob = no_speech_prob
        self.language = language

    def transcribe(self, audio: Audio, language_hint: str | None = None) -> Transcript:
        text = self.texts.pop(0) if self.texts else ""
        return Transcript(text=text, language=self.language or language_hint, language_probability=1.0,
                          avg_logprob=self.avg_logprob, no_speech_prob=self.no_speech_prob,
                          audio_s=max(audio.duration_s, 0.5 if text else 0.0), latency_s=0.0)
