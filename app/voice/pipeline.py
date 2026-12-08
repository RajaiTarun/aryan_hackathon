"""Voice session: one utterance in, spoken reply out (plan V5 §4.1, §5.1).

Flow per retailer turn (push-to-talk / endpointed utterance):
  audio -> STT -> confidence gate -> controller (interpreter + business) -> TTS segments.
The order summary is synthesised as natural sentence segments; the client must play *all*
of them and then report ``playback_finished`` (or ``playback_cancelled`` on stop/barge-in).

Latency is recorded per stage with wall-clock timers: end of speech (utterance received) ->
transcript -> controller result -> first playable TTS segment -> all segments.
"""

from __future__ import annotations

import json
import statistics
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterator

from app.conversation.controller import ConversationController, Turn
from app.voice.audio import Audio
from app.voice.normalize import split_sentences
from app.voice.stt import ConfidencePolicy, SpeechToText, Transcript, transcribe_robust
from app.voice.tts import Speech, TextToSpeech


@dataclass
class VoiceTurn:
    turn: Turn
    transcript: Transcript | None = None
    stt_problem: str | None = None
    segments: list[Speech] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)

    @property
    def reply(self) -> str:
        return self.turn.reply


class LatencyLog:
    """Per-turn stage timings with median / p95 summaries. Measured, never estimated."""

    STAGES = ("stt_s", "controller_s", "tts_first_s", "tts_total_s", "first_audio_s", "total_s")

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, row: dict) -> None:
        self.rows.append(row)

    def summary(self, *, skip_first: int = 0) -> dict:
        rows = self.rows[skip_first:]
        out: dict = {"turns": len(rows)}
        for stage in self.STAGES:
            values = sorted(r[stage] for r in rows if r.get(stage) is not None)
            if values:
                out[stage] = {"median": round(statistics.median(values), 3),
                              "p95": round(_percentile(values, 95), 3),
                              "max": round(values[-1], 3), "n": len(values)}
        return out

    def write_jsonl(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            for row in self.rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _percentile(sorted_values: list[float], pct: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    k = (len(sorted_values) - 1) * pct / 100
    lo, hi = int(k), min(int(k) + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


class VoiceSession:
    def __init__(self, controller: ConversationController, stt: SpeechToText, tts: TextToSpeech,
                 *, confidence: ConfidencePolicy | None = None, log: LatencyLog | None = None):
        self.controller = controller
        self.stt = stt
        self.tts = tts
        self.confidence = confidence or ConfidencePolicy()
        self.log = log or LatencyLog()

    # ------------------------------------------------------------------ events

    def start(self) -> VoiceTurn:
        started = time.perf_counter()
        return self._speak(self.controller.opening(), started, {"kind": "opening"})

    def on_audio(self, audio: Audio) -> VoiceTurn:
        """A complete retailer utterance (after push-to-talk release or VAD endpoint)."""
        started = time.perf_counter()
        transcript, problem = transcribe_robust(
            self.stt, audio, self.controller.language, self.confidence,
            getattr(self.stt, "allowed_languages", ()))
        stt_done = time.perf_counter()
        turn = self.controller.handle_unclear(problem) if problem else \
            self.controller.handle(transcript.text)
        meta = {"kind": "audio", "stt_s": stt_done - started, "audio_s": transcript.audio_s,
                "stt_problem": problem, "transcript": transcript.text,
                "avg_logprob": round(transcript.avg_logprob, 3),
                "stt_language": transcript.language}
        voice = self._speak(turn, started, meta, controller_started=stt_done)
        voice.transcript, voice.stt_problem = transcript, problem
        return voice

    def on_text(self, text: str) -> VoiceTurn:
        """Typed input in the same call (UI fallback when the microphone fails)."""
        started = time.perf_counter()
        return self._speak(self.controller.handle(text), started, {"kind": "text"})

    def on_playback_finished(self, utterance_id: str, generation: int) -> VoiceTurn:
        started = time.perf_counter()
        return self._speak(self.controller.playback_finished(utterance_id, generation), started,
                           {"kind": "playback_finished"})

    def on_playback_cancelled(self, utterance_id: str, generation: int) -> VoiceTurn:
        started = time.perf_counter()
        return self._speak(self.controller.playback_cancelled(utterance_id, generation), started,
                           {"kind": "playback_cancelled"})

    # ------------------------------------------------------------------ speech

    def speak_iter(self, text: str, language: str) -> Iterator[Speech]:
        """Synthesise sentence by sentence so the first segment can play while the rest render."""
        for sentence in split_sentences(text):
            yield self.tts.synthesize(sentence, language)

    def _speak(self, turn: Turn, started: float, meta: dict,
               controller_started: float | None = None) -> VoiceTurn:
        controller_done = time.perf_counter()
        segments: list[Speech] = []
        first = None
        if turn.reply:
            for speech in self.speak_iter(turn.reply, turn.language):
                segments.append(speech)
                if first is None:
                    first = time.perf_counter()
        done = time.perf_counter()
        timings = {
            "stt_s": meta.get("stt_s"),
            "controller_s": controller_done - (controller_started or started),
            "tts_first_s": (first - controller_done) if first else None,
            "tts_total_s": done - controller_done if segments else None,
            "first_audio_s": (first - started) if first else None,
            "total_s": done - started,
            "audio_out_s": sum(s.audio.duration_s for s in segments),
        }
        row = {**meta, **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in timings.items()},
               "state": turn.state.value, "reply_chars": len(turn.reply),
               "segments": len(segments), "interpreter": turn.source,
               "summary": bool(turn.summary)}
        if meta.get("kind") == "audio":
            self.log.add(row)
        return VoiceTurn(turn=turn, segments=segments, timings=timings)


def as_dict(voice: VoiceTurn) -> dict:
    """JSON-safe view (no audio bytes) for logs and the UI."""
    return {"reply": voice.reply, "state": voice.turn.state.value,
            "transcript": voice.transcript.text if voice.transcript else None,
            "stt_problem": voice.stt_problem, "timings": voice.timings,
            "summary": voice.turn.summary.model_dump() if voice.turn.summary else None,
            "segments": [s.spoken_text for s in voice.segments],
            "transcript_detail": asdict(voice.transcript) if voice.transcript else None}
