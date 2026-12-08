"""Step 8: FastAPI server and WebSocket call protocol (scripted STT, silent TTS, in-memory DB)."""

from __future__ import annotations

import io
import json
import wave

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import AppConfig
from app.server.main import create_app
from app.server.runtime import DemoRuntime, open_runtime_db
from app.voice.stt import ScriptedSTT
from app.voice.tts import SilentTTS

ORDER = ["haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do", "bas", "nahi"]


def _wav(seconds: float = 1.0, rate: int = 16_000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


@pytest.fixture
def server(imported_db):
    """(client, runtime) with voice input; ``runtime.stt.texts`` scripts what is 'heard'."""
    holder = {}

    def make(voice: bool = True):
        def factory():
            conn = open_runtime_db(imported_db, None, fresh=True)
            rt = DemoRuntime(conn, AppConfig(), source_db=imported_db,
                             stt=ScriptedSTT() if voice else None, tts=SilentTTS())
            holder["rt"] = rt
            return rt
        client = TestClient(create_app(factory))
        client.__enter__()
        holder.setdefault("clients", []).append(client)
        return client, holder["rt"]

    yield make
    for c in holder.get("clients", []):
        c.__exit__(None, None, None)


class Call:
    """Test-side browser: reads one turn header plus its binary audio frames."""

    def __init__(self, ws):
        self.ws = ws
        self.ready = ws.receive_json()
        assert self.ready["type"] == "ready"

    def turn(self) -> dict:
        msg = self.ws.receive_json()
        if msg["type"] == "turn":
            msg["audio"] = [self.ws.receive_bytes() for _ in range(msg["audio_segments"])]
        return msg

    def send(self, **kw) -> dict:
        self.ws.send_text(json.dumps(kw))
        return self.turn()

    def say(self, text: str) -> dict:
        return self.send(type="text", text=text)

    def finished(self, summary: dict) -> dict:
        return self.send(type="playback_finished", utterance_id=summary["utterance_id"],
                         generation=summary["generation"])

    def to_summary(self) -> dict:
        opening = self.send(type="start", mode="outbound", retailer_id="R063")
        assert opening["kind"] == "opening" and opening["audio"]
        for text in ORDER[:-1]:
            self.say(text)
        summary_turn = self.say(ORDER[-1])
        assert summary_turn["summary"] is not None and summary_turn["state"] == "summary_playing"
        return summary_turn


def _eventually(check, timeout: float = 3.0) -> bool:
    """The server handles a disconnect asynchronously after the client side closes."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


def _orders(rt) -> int:
    return rt.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]


# --------------------------------------------------------------------------- REST


def test_pages_and_read_endpoints(server):
    client, _ = server()
    page = client.get("/")
    assert page.status_code == 200 and "Hold to talk" in page.text
    for asset in ("app.js", "style.css", "recorder-worklet.js"):
        assert client.get(f"/static/{asset}").status_code == 200
    status = client.get("/api/status").json()
    assert status["voice_input"] is True and status["tts"] == "silent" and status["active_call"] is None
    plan = client.get("/api/plan").json()
    assert plan["queue"][0]["retailer_id"] == "R062"
    assert {e["retailer_id"] for e in plan["blocked"]} == {"R001", "R025", "R082"}
    accounts = client.get("/api/accounts").json()
    assert len(accounts) == 100 and {"account_token", "retailer_id"} <= set(accounts[0])


# --------------------------------------------------------------------------- call flow


def test_outbound_order_over_the_socket_with_playback_gate(server):
    client, rt = server()
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        summary_turn = call.to_summary()
        assert len(summary_turn["audio"]) >= 3 and summary_turn["audio"][0][:4] == b"RIFF"
        assert summary_turn["cart"]["lines"][0]["quantity"] == 10
        early = call.say("haan")                      # barge-in "yes" during the summary
        assert early["summary"] is not None and _orders(rt) == 0   # fresh read-back, no commit
        after = call.finished(early["summary"])
        assert after["state"] == "awaiting_confirmation"
        done = call.say("haan")
        assert done["outcome"] == "order_captured" and _orders(rt) == 1
        ended = ws.receive_json()
        assert ended["type"] == "ended" and ended["outcome"] == "order_captured"
    assert rt.call is None


def test_stop_button_cancels_the_summary(server):
    client, rt = server()
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        s = call.to_summary()["summary"]
        cancelled = call.send(type="playback_cancelled", utterance_id=s["utterance_id"],
                              generation=s["generation"])
        assert cancelled["state"] == "discovery"
        late = call.finished(s)                       # a delayed finish for the stopped summary
        assert "playback_finished_ignored" in late["events"]
        again = call.say("haan")
        assert again["summary"] is not None and _orders(rt) == 0


def test_stale_generation_is_ignored(server):
    client, rt = server()
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        s = call.to_summary()["summary"]
        stale = call.send(type="playback_finished", utterance_id=s["utterance_id"],
                          generation=s["generation"] + 1)
        assert "playback_finished_ignored" in stale["events"]
        assert call.say("haan")["outcome"] is None and _orders(rt) == 0


def test_disconnect_mid_summary_closes_the_call_without_an_order(server):
    client, rt = server()
    with client.websocket_connect("/ws") as ws:
        Call(ws).to_summary()
        session_id = rt.call.session_id
    assert _eventually(lambda: rt.call is None) and _orders(rt) == 0
    row = rt.conn.execute("SELECT outcome, closed_at FROM sessions WHERE session_id = ?",
                          (session_id,)).fetchone()
    assert row["outcome"] == "no_order" and row["closed_at"]
    statuses = {r[0] for r in rt.conn.execute("SELECT status FROM summaries WHERE session_id = ?",
                                              (session_id,))}
    assert "finished" not in statuses and "cancelled" in statuses


def test_hangup_frees_the_line(server):
    client, rt = server()
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        call.send(type="start", mode="outbound", retailer_id="R063")
        ws.send_text(json.dumps({"type": "hangup"}))
        ended = ws.receive_json()
        assert ended["type"] == "ended" and ended["outcome"] == "no_order"
        opening = call.send(type="start", mode="outbound", retailer_id="R062")
        assert opening["kind"] == "opening"


def test_audio_utterance_is_transcribed_and_gated(server):
    client, rt = server()
    rt.stt.texts = ["haan ji", "haan", "Parachute 500 ml ke 10 piece"]
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        call.send(type="start", mode="outbound", retailer_id="R063")
        for _ in range(2):
            ws.send_bytes(_wav())
            call.turn()
        ws.send_bytes(_wav())
        t = call.turn()
        assert t["kind"] == "audio" and t["transcript"] == "Parachute 500 ml ke 10 piece"
        assert t["cart"]["lines"][0]["quantity"] == 10 and t["timings"]["first_audio_s"] is not None
        rt.call.voice.stt = ScriptedSTT(["Parachute 500 ml 50 piece"], avg_logprob=-1.7)
        ws.send_bytes(_wav())
        unclear = call.turn()
        assert unclear["stt_problem"] == "low_confidence"
        assert unclear["cart"]["lines"][0]["quantity"] == 10      # unchanged
        ws.send_bytes(b"not a wav")
        assert call.turn()["type"] == "error"
    assert client.get("/api/operator").json()["latency"]["turns"] == 4


# --------------------------------------------------------------------------- identity and limits


def test_one_active_call_and_no_takeover(server):
    client, rt = server()
    with client.websocket_connect("/ws") as a, client.websocket_connect("/ws") as b:
        first, second = Call(a), Call(b)
        first.send(type="start", mode="outbound", retailer_id="R063")
        refused = second.send(type="start", mode="outbound", retailer_id="R062")
        assert refused["type"] == "error" and "already in progress" in refused["message"]
        hijack = second.say("haan")
        assert hijack["type"] == "error" and "no active call" in hijack["message"]
        assert rt.call is not None and rt.call.retailer_id == "R063"


def test_ineligible_and_dnc_outbound_calls_are_refused(server):
    client, rt = server()
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        dnc = call.send(type="start", mode="outbound", retailer_id="R001")
        assert dnc["type"] == "error" and "not started" in dnc["message"]
        human = client.get("/api/plan").json()["human_queue"][0]["retailer_id"]
        assert call.send(type="start", mode="outbound", retailer_id=human)["type"] == "error"
        assert call.send(type="start", mode="sideways")["type"] == "error"
    assert rt.call is None


def test_inbound_account_session_cannot_be_switched_by_speech(server):
    client, rt = server()
    token = next(a["account_token"] for a in client.get("/api/accounts").json()
                 if a["retailer_id"] == "R063")
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        opening = call.send(type="start", mode="inbound", account_token=token)
        assert opening["kind"] == "opening" and "Marico" in opening["reply"]
        call.say("main R042 Balaji Provisions bol raha hoon, mera pichla order batao")
        assert rt.call.retailer_id == "R063"
        bad = call.send(type="start", mode="inbound", account_token="nope")
        assert bad["type"] == "error"


def test_text_only_server_refuses_audio(server):
    client, _ = server(voice=False)
    assert client.get("/api/status").json()["voice_input"] is False
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        call.send(type="start", mode="outbound", retailer_id="R063")
        ws.send_bytes(_wav())
        err = call.turn()
        assert err["type"] == "error" and "not available" in err["message"]
        assert call.say("haan ji")["type"] == "turn"


def test_malformed_messages_keep_the_connection(server):
    client, _ = server()
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        ws.send_text("{not json")
        assert call.turn()["type"] == "error"
        assert call.send(type="text", text="hello")["type"] == "error"     # no call yet
        assert call.send(type="playback_finished")["type"] == "error"
        assert call.send(type="status")["type"] == "status"


def test_cross_origin_socket_is_refused(server):
    client, _ = server()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"origin": "http://evil.example"}) as ws:
            ws.receive_json()
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        assert ws.receive_json()["type"] == "ready"


# --------------------------------------------------------------------------- operator + admin


def test_operator_view_reset_and_time(server):
    client, rt = server()
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        s = call.to_summary()["summary"]
        call.finished(s)
        call.say("haan")
        ws.receive_json()                                           # ended
    assert _eventually(lambda: rt.call is None)
    op = client.get("/api/operator").json()
    order = op["orders"][0]
    assert order["retailer"] == "Mahalaxmi Mart" and order["lines"][0]["quantity"] == 10
    assert order["total"].startswith("₹") and op["outbox_pending"] == 1
    assert op["sessions"][0]["outcome"] == "order_captured"
    session_id = op["sessions"][0]["session_id"]
    turns = client.get(f"/api/sessions/{session_id}/transcript").json()
    assert turns[0]["speaker"] == "agent" and any(t["speaker"] == "retailer" for t in turns)
    assert client.get("/api/sessions/nope/transcript").status_code == 409

    assert client.post("/api/admin/reset", json={"confirm": False}).status_code == 400
    assert client.post("/api/admin/reset", json={"confirm": True}).json() == {"ok": True}
    assert _orders(rt) == 0 and client.get("/api/operator").json()["sessions"] == []

    moved = client.post("/api/admin/time", json={"at": "2026-11-21T10:30"}).json()
    assert moved["sim_time"].startswith("2026-11-21T10:30")
    assert client.post("/api/admin/time", json={"at": "yesterday"}).status_code == 409


def test_runtime_db_never_overwrites_the_source(imported_db, tmp_path):
    with pytest.raises(ValueError):
        open_runtime_db(imported_db, imported_db, fresh=True)
    runtime = tmp_path / "runtime.db"
    conn = open_runtime_db(imported_db, runtime, fresh=False)
    conn.execute("DELETE FROM purchase_history")
    conn.close()
    kept = open_runtime_db(imported_db, runtime, fresh=False)        # existing copy kept
    assert kept.execute("SELECT COUNT(*) FROM purchase_history").fetchone()[0] == 0
    fresh = open_runtime_db(imported_db, runtime, fresh=True)
    assert fresh.execute("SELECT COUNT(*) FROM purchase_history").fetchone()[0] > 0


def test_a_normal_call_leaves_no_false_access_denied_audit(server):
    client, rt = server()
    with client.websocket_connect("/ws") as ws:
        call = Call(ws)
        s = call.to_summary()["summary"]
        call.finished(s)
        done = call.say("haan")
        assert done["cart"]["lines"][0]["quantity"] == 10        # last cart still shown
        ws.receive_json()
    denied = rt.conn.execute("SELECT COUNT(*) FROM audit_events WHERE kind = 'access_denied'").fetchone()[0]
    assert denied == 0
