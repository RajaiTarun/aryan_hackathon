"""Step 7: voice layer with fake providers (real models are smoke-tested by scripts/voice_check.py)."""

from __future__ import annotations

import pytest

from app.business.catalogue import Catalogue
from app.business.sessions import SessionManager
from app.conversation.controller import ConversationController, ConvState
from app.voice.audio import Audio, concat, from_wav, resample, silence
from app.voice.normalize import english_number, hindi_number, normalize_for_tts, split_sentences
from app.voice.pipeline import LatencyLog, VoiceSession
from app.voice.stt import ConfidencePolicy, ScriptedSTT, Transcript
from app.voice.tts import SilentTTS
from tests.conftest import contact_of

SPEECH = silence(1.0)  # stands in for a recorded utterance; ScriptedSTT supplies the text


# --------------------------------------------------------------------------- normalisation


@pytest.mark.parametrize(("n", "words"), [
    (0, "शून्य"), (15, "पंद्रह"), (99, "निन्यानबे"), (100, "एक सौ"), (176, "एक सौ छिहत्तर"),
    (1680, "एक हज़ार छह सौ अस्सी"), (4320, "चार हज़ार तीन सौ बीस"),
    (125000, "एक लाख पच्चीस हज़ार"), (10_000_000, "एक करोड़"),
])
def test_hindi_numbers(n, words):
    assert hindi_number(n) == words


def test_english_numbers_indian_system():
    assert english_number(1680) == "one thousand six hundred eighty"
    assert english_number(125000) == "one lakh twenty-five thousand"


def test_hindi_tts_text_uses_approved_aliases_and_words():
    out = normalize_for_tts("Parachute Coconut Oil 500 ml 15 पीस ₹2,640, कुल ₹4,320। "
                            "टिकट CMP-0001। आज 18:00", "Hindi")
    assert out == ("पैराशूट कोकोनट ऑयल पाँच सौ एम एल पंद्रह पीस दो हज़ार छह सौ चालीस रुपये, "
                   "कुल चार हज़ार तीन सौ बीस रुपये। टिकट सी एम पी शून्य शून्य शून्य एक। "
                   "आज शाम छह बजे")
    assert not any(ch.isascii() and ch.isalnum() for ch in out)   # fully Devanagari for Hindi G2P


def test_english_tts_text():
    out = normalize_for_tts("Saffola Gold 1 litre, 10 pieces, ₹1,680. Ticket ESC-0002. "
                            "tomorrow 17:30", "English")
    assert out == ("Saffola Gold one litre, ten pieces, one thousand six hundred eighty rupees. "
                   "Ticket E S C zero zero zero two. tomorrow five thirty PM")


def test_every_catalogue_name_is_fully_devanagari_for_hindi(db_conn):
    for p in Catalogue(db_conn).all():
        spoken = normalize_for_tts(p.display_name, "Hindi")
        assert not any(ch.isascii() and ch.isalpha() for ch in spoken), (p.display_name, spoken)


def test_sentence_segments():
    assert split_sentences("आपका ऑर्डर: A। कुल ₹10। क्या कन्फर्म करूँ?") == [
        "आपका ऑर्डर: A।", "कुल ₹10।", "क्या कन्फर्म करूँ?"]


# --------------------------------------------------------------------------- audio


def test_wav_round_trip_and_resample():
    audio = Audio(b"\x01\x00\xff\x7f" * 800, 16_000)
    assert from_wav(audio.to_wav()) == audio
    up = resample(audio, 24_000)
    assert up.sample_rate == 24_000 and abs(up.duration_s - audio.duration_s) < 0.01
    assert concat([silence(0.5), silence(0.5)], gap_s=0.1).duration_s == pytest.approx(1.1, abs=0.01)


# --------------------------------------------------------------------------- confidence gate


def _t(text="Parachute 10 piece", avg=-0.3, nsp=0.05, dur=1.2):
    return Transcript(text=text, language="Hindi", language_probability=0.9, avg_logprob=avg,
                      no_speech_prob=nsp, audio_s=dur, latency_s=0.1)


@pytest.mark.parametrize(("t", "problem"), [
    (_t(), None),
    (_t(avg=-1.4), "low_confidence"),
    (_t(nsp=0.9), "no_speech"),
    (_t(dur=0.1), "no_speech"),
    (_t(text="  "), "no_speech"),
    (_t(text="Thank you for watching"), "hallucination"),
    (_t(text="सब्सक्राइब करें"), "hallucination"),
])
def test_confidence_policy(t, problem):
    assert ConfidencePolicy().problem(t) == problem


# --------------------------------------------------------------------------- voice session


@pytest.fixture
def voice(db_conn, clock):
    def make(texts, retailer="R063", **stt_kw):
        sessions = SessionManager(db_conn, clock)
        ctx = sessions.start_outbound(contact_of(db_conn, retailer))
        controller = ConversationController(db_conn, clock, Catalogue(db_conn), sessions, ctx.session_id)
        return VoiceSession(controller, ScriptedSTT(texts, **stt_kw), SilentTTS())
    return make


def _run(session, n):
    last = None
    for _ in range(n):
        last = session.on_audio(SPEECH)
        if last.turn.summary:
            s = last.turn.summary
            session.on_playback_finished(s.utterance_id, s.generation)
    return last


def test_voice_order_end_to_end(voice, db_conn):
    session = voice(["haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do", "bas", "nahi", "haan"])
    opening = session.start()
    assert opening.segments and "मैरिको" in opening.segments[0].spoken_text
    last = _run(session, 6)
    assert last.turn.outcome == "order_captured"
    assert db_conn.execute("SELECT quantity FROM order_lines").fetchone()[0] == 10
    assert len(session.log.rows) == 6
    summary = session.log.summary()
    assert summary["turns"] == 6 and summary["first_audio_s"]["n"] == 6


def test_summary_is_segmented_and_requires_full_playback(voice, db_conn):
    session = voice(["haan ji", "haan", "Parachute 500 ml 10 piece aur Saffola Gold 1 litre 5 piece",
                     "bas", "nahi"])
    session.start()
    for _ in range(4):
        session.on_audio(SPEECH)
    summary_turn = session.on_audio(SPEECH)
    assert summary_turn.turn.summary is not None and len(summary_turn.segments) >= 3
    s = summary_turn.turn.summary
    session.on_playback_cancelled(s.utterance_id, s.generation)   # stop pressed mid-read-back
    session.stt.texts = ["haan"]
    after = session.on_audio(SPEECH)
    assert db_conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert after.turn.summary is not None                          # fresh full read-back instead


def test_low_confidence_audio_never_reaches_the_order(voice, db_conn):
    session = voice(["haan ji", "haan"])
    session.start()
    _run(session, 2)
    session.stt = ScriptedSTT(["Parachute 500 ml 50 piece"], avg_logprob=-1.6)
    t = session.on_audio(SPEECH)
    assert t.stt_problem == "low_confidence" and t.turn.cart.lines == []
    assert t.turn.state == ConvState.DISCOVERY and not t.turn.ended
    log = db_conn.execute("SELECT speaker, text FROM conversation_turns ORDER BY seq DESC LIMIT 2"
                          ).fetchall()
    assert log[1]["speaker"] == "system" and "low_confidence" in log[1]["text"]


def test_two_unclear_audio_turns_escalate(voice):
    session = voice(["haan ji", "haan"])
    session.start()
    _run(session, 2)
    session.stt = ScriptedSTT(["", ""], no_speech_prob=0.95)
    session.on_audio(SPEECH)
    t = session.on_audio(SPEECH)
    assert t.turn.outcome == "escalated"


def test_typed_fallback_shares_the_call(voice, db_conn):
    session = voice(["haan ji", "haan"])
    session.start()
    _run(session, 2)
    t = session.on_text("Parachute 500 ml 10 piece")
    assert t.turn.cart.lines[0].quantity == 10 and t.segments


def test_latency_log_percentiles():
    log = LatencyLog()
    for v in (1.0, 2.0, 3.0, 4.0, 10.0):
        log.add({"total_s": v})
    s = log.summary()["total_s"]
    assert s["median"] == 3.0 and s["max"] == 10.0 and 4.0 < s["p95"] <= 10.0


# --------------------------------------------------------------------------- language fallback


class _ByLanguageSTT:
    """Hindi decode of English speech loops; the English decode is clean (as measured)."""

    name = "by-language"
    allowed_languages = ("Hindi", "English")

    def __init__(self):
        self.calls = []

    def transcribe(self, audio, language_hint=None):
        self.calls.append(language_hint)
        text = "आए आए आए आए आए आए" if language_hint == "Hindi" else "Can we speak in English please"
        return Transcript(text=text, language=language_hint, language_probability=1.0,
                          avg_logprob=-0.3, no_speech_prob=0.02, audio_s=1.5, latency_s=0.4)


def test_repetition_is_rejected_and_other_language_retried():
    from app.voice.stt import is_repetitive, transcribe_robust

    assert is_repetitive("अगर आए आए आए आए आए") and not is_repetitive("Parachute 500 ml ke 10 piece")
    stt = _ByLanguageSTT()
    t, problem = transcribe_robust(stt, SPEECH, "Hindi", ConfidencePolicy(), stt.allowed_languages)
    assert problem is None and t.text.startswith("Can we") and stt.calls == ["Hindi", "English"]
    assert t.latency_s == pytest.approx(0.8)        # both passes are counted in the latency


def test_english_switch_by_speech_reaches_the_controller(voice):
    session = voice(["haan ji", "haan"])
    session.start()
    _run(session, 2)
    session.stt = _ByLanguageSTT()
    t = session.on_audio(SPEECH)
    assert t.turn.language == "English" and t.stt_problem is None


def test_prompt_echo_is_detected():
    from app.voice.stt import is_prompt_echo

    prompt = "Parachute, Saffola, Livon, Set Wet, Nihar, Marico. पैराशूट, सफ़ोला।"
    assert is_prompt_echo("सफ़ोला, पैराशूट।", prompt)
    assert not is_prompt_echo("पैराशूट 500 ml के 10 पीस", prompt)
    assert not is_prompt_echo("anything", None)
