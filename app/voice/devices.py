"""Local microphone/speaker helpers for terminal tools (push-to-talk; explicit stop).

The browser client (Step 8) replaces these; the same VoiceSession contract applies.
Requires the optional ``sounddevice`` package (PortAudio).
"""

from __future__ import annotations

import queue
import threading

from app.voice.audio import STT_RATE, Audio, float_to_pcm16, pcm16_to_float, resample


def record_until_enter(prompt: str = "  [recording... press Enter to stop]") -> Audio:
    import numpy as np
    import sounddevice as sd

    chunks: queue.Queue = queue.Queue()

    def callback(indata, frames, time_info, status):  # noqa: ARG001
        chunks.put(indata.copy())

    with sd.InputStream(samplerate=STT_RATE, channels=1, dtype="float32", callback=callback):
        input(prompt)
    data = []
    while not chunks.empty():
        data.append(chunks.get())
    samples = np.concatenate(data)[:, 0] if data else np.zeros(0, dtype=np.float32)
    return Audio(float_to_pcm16(samples), STT_RATE)


class Player:
    """Plays a list of segments in a background thread; ``stop()`` interrupts.

    ``finished_naturally`` is True only if every segment played to its end, which is what
    the playback_finished event requires. Session calls stay on the main thread (SQLite).
    """

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.finished_naturally = False

    def play(self, segments: list[Audio]) -> None:
        self.stop()
        self._stop.clear()
        self.finished_naturally = False
        self._thread = threading.Thread(target=self._run, args=(segments,), daemon=True)
        self._thread.start()

    def _run(self, segments: list[Audio]) -> None:
        import sounddevice as sd

        for seg in segments:
            if self._stop.is_set():
                return
            audio = resample(seg, 24_000) if seg.sample_rate not in (16_000, 22_050, 24_000) else seg
            sd.play(pcm16_to_float(audio.pcm16), audio.sample_rate)
            duration = audio.duration_s
            if self._stop.wait(timeout=duration + 0.05):
                sd.stop()
                return
        self.finished_naturally = True

    @property
    def playing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self) -> bool:
        """Stop playback; returns True if something was interrupted."""
        if not self.playing:
            return False
        self._stop.set()
        self._thread.join(timeout=2)
        return True

    def wait(self) -> None:
        if self._thread is not None:
            self._thread.join()
