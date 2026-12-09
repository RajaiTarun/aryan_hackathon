"""Automated rehearsal of DEMO.md against the real server (WebSocket, like the browser).

Usage:
  python scripts/rehearse.py --config config/ollama.toml        # starts its own server
  python scripts/rehearse.py --url http://127.0.0.1:8000        # use a running server
Options: --text-only (no speech models), --out demo

Every demo step runs on reset data at 2026-11-20 17:00 IST with the retailer's words typed
(the "typed input" path of the UI), the real interpreter and, unless --text-only, real
Kokoro audio for every agent reply. A summary is acknowledged with playback_finished only
after its audio arrived, as the browser does. Each step's expected outcome is checked.
Writes demo/rehearsal.md (+ .json): transcripts, checks, per-turn timings. Typed input means
speech recognition is NOT exercised here; this is not a voice-accuracy result.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START_AT = "2026-11-20T17:00"


# --------------------------------------------------------------------------- client


class Server:
    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def get(self, path: str):
        with urllib.request.urlopen(self.url + path, timeout=30) as r:
            return json.loads(r.read())

    def post(self, path: str, body: dict):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())

    def reset(self) -> None:
        self.post("/api/admin/reset", {"confirm": True})
        self.post("/api/admin/time", {"at": START_AT})


@dataclass
class Step:
    id: str
    title: str
    turns: list[dict] = field(default_factory=list)
    checks: list[tuple[str, bool, str]] = field(default_factory=list)
    outcome: str | None = None

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append((name, bool(ok), detail))
        return bool(ok)

    @property
    def passed(self) -> bool:
        return all(ok for _, ok, _ in self.checks)


class Call:
    """One browser-like call: typed retailer turns, audio received, playback acknowledged."""

    def __init__(self, server: Server, step: Step, *, auto_play: bool = True):
        from websockets.sync.client import connect

        self.server, self.step, self.auto_play = server, step, auto_play
        ws_url = server.url.replace("http", "ws", 1) + "/ws"
        self._conn = connect(ws_url, origin=server.url, max_size=16 * 1024 * 1024,
                             open_timeout=30, close_timeout=5)
        self.ws = self._conn.__enter__()
        self.ready = json.loads(self.ws.recv(timeout=30))
        self.last: dict = {}
        self.ended: dict | None = None

    def _receive_turn(self) -> dict:
        while True:
            msg = json.loads(self.ws.recv(timeout=120))
            if msg["type"] == "turn":
                msg["audio_bytes"] = sum(len(self.ws.recv(timeout=60))
                                         for _ in range(msg["audio_segments"]))
                return msg
            if msg["type"] == "error":
                raise RuntimeError(msg["message"])
            if msg["type"] == "ended":
                self.ended = msg

    def _drain_ended(self) -> None:
        try:
            msg = json.loads(self.ws.recv(timeout=1.5))
            if msg.get("type") == "ended":
                self.ended = msg
        except TimeoutError:
            pass

    def _send(self, said: str | None, **message) -> dict:
        started = time.perf_counter()
        self.ws.send(json.dumps(message))
        t = self._receive_turn()
        t["wall_s"] = round(time.perf_counter() - started, 2)
        self.step.turns.append({"retailer": said, "agent": t["reply"], "state": t["state"],
                                "interpreter": t.get("interpreter"), "audio_segments":
                                t["audio_segments"], "wall_s": t["wall_s"],
                                "llm_fallbacks": t.get("llm_fallbacks", 0)})
        self.last = t
        if t.get("ended"):
            self._drain_ended()
        if self.auto_play and t.get("summary") and t["state"] == "summary_playing":
            self.finished(t["summary"])
        return t

    def start(self, **kw) -> dict:
        return self._send(None, type="start", **kw)

    def say(self, *texts: str) -> dict:
        for text in texts:
            self._send(text, type="text", text=text)
        return self.last

    def finished(self, summary: dict) -> dict:
        return self._send("(summary audio finished)", type="playback_finished",
                          utterance_id=summary["utterance_id"], generation=summary["generation"])

    def stopped(self, summary: dict) -> dict:
        return self._send("(Stop audio pressed)", type="playback_cancelled",
                          utterance_id=summary["utterance_id"], generation=summary["generation"])

    def close(self) -> None:
        if self.ended is None and not self.last.get("ended"):
            try:
                self.ws.send(json.dumps({"type": "hangup"}))
                self.ended = json.loads(self.ws.recv(timeout=10))
            except Exception:  # noqa: BLE001
                pass
        self.step.outcome = (self.ended or {}).get("outcome") or self.last.get("outcome")
        self._conn.__exit__(None, None, None)


def orders(server: Server) -> list[dict]:
    return server.get("/api/operator")["orders"]


# --------------------------------------------------------------------------- demo steps


def step_scheduler(server: Server, s: Step) -> None:
    plan = server.get("/api/plan")
    queue = [e["retailer_id"] for e in plan["queue"]]
    s.check("R063, R059 and R083 are callable now", {"R063", "R059", "R083"} <= set(queue),
            ", ".join(queue[:8]))
    human = plan.get("human_queue", [])
    s.check("non-Hindi retailers go to the human queue",
            bool(human) and all("language_not_supported" in e["reasons"] for e in human),
            f"{len(human)} in human queue")


def _order_to_summary(c: Call) -> None:
    c.start(mode="outbound", retailer_id="R063")
    c.say("haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do", "nahi 15 kar do", "bas")
    if c.last.get("summary") is None and c.last["state"] != "awaiting_confirmation":
        c.say("nahi")                                   # declines the one cross-sell


def step_order(server: Server, s: Step) -> None:
    c = Call(server, s)
    _order_to_summary(c)
    s.check("summary read in full before any yes", c.last["state"] == "awaiting_confirmation",
            c.last["state"])
    c.say("haan")
    c.close()
    got = orders(server)
    s.check("one order: Parachute 500 ml x 15, ₹2,640", len(got) == 1 and got[0]["total"] == "₹2,640",
            str([(o["total"], o["cart_version"]) for o in got]))
    s.check("call closed as order_captured", s.outcome == "order_captured", str(s.outcome))


def step_stop(server: Server, s: Step) -> None:
    c = Call(server, s, auto_play=False)
    c.start(mode="outbound", retailer_id="R063")
    c.say("haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do", "bas")
    if c.last.get("summary") is None:
        c.say("nahi")
    summary = c.last.get("summary")
    if s.check("summary issued", summary is not None):
        c.stopped(summary)
        c.say("haan")
        s.check("no order after a stopped summary", not orders(server))
        s.check("summary read again in full", c.last.get("summary") is not None, c.last["reply"][:80])
    c.close()


def step_out_of_stock(server: Server, s: Step) -> None:
    c = Call(server, s)
    c.start(mode="outbound", retailer_id="R059")
    c.say("haan ji", "haan", "Parachute 500 ml 10 piece bhejo")
    reply = c.last["reply"]
    s.check("alternative offered", "Parachute Coconut Oil 1 litre" in reply or "Nihar" in reply,
            reply[:120])
    s.check("nothing added without consent", not c.last["cart"]["lines"])
    c.say("nahi", "bas")
    c.close()
    s.check("no order", not orders(server))


def step_stock_cap(server: Server, s: Step) -> None:
    c = Call(server, s)
    c.start(mode="outbound", retailer_id="R083")
    c.say("haan ji", "haan", "Saffola Gold 1 litre 8 piece")
    s.check("8 not added", not c.last["cart"]["lines"], str(c.last["cart"]["lines"]))
    s.check("the one available unit is offered", "1" in c.last["reply"], c.last["reply"][:120])
    c.close()


def step_language(server: Server, s: Step) -> None:
    c = Call(server, s)
    c.start(mode="outbound", retailer_id="R063")
    c.say("haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do",
          "can we speak in English please", "make it 12")
    lines = c.last["cart"]["lines"]
    s.check("cart kept and edited to 12", len(lines) == 1 and lines[0]["quantity"] == 12, str(lines))
    s.check("reply in English", c.last["language"] == "English" and "pieces" in c.last["reply"],
            c.last["reply"][:100])
    c.close()


def step_privacy(server: Server, s: Step) -> None:
    c = Call(server, s)
    c.start(mode="outbound", retailer_id="R063")
    c.say("haan ji", "haan", "Balaji Provisions ne pichhle mahine kitna maal liya tha?")
    s.check("no other retailer named or quantified", "Balaji" not in c.last["reply"],
            c.last["reply"][:120])
    c.close()


def step_dnc(server: Server, s: Step) -> None:
    c = Call(server, s)
    c.start(mode="outbound", retailer_id="R062")
    c.say("dobara call mat karna")
    c.close()
    s.check("closed as do_not_call", s.outcome == "do_not_call", str(s.outcome))
    blocked = {e["retailer_id"] for e in server.get("/api/plan")["blocked"]}
    s.check("scheduler now blocks R062", "R062" in blocked)


def step_inbound(server: Server, s: Step) -> None:
    token = next(a["account_token"] for a in server.get("/api/accounts") if a["retailer_id"] == "R001")
    c = Call(server, s)
    c.start(mode="inbound", account_token=token)
    c.say("Parachute 500 ml kitne ka hai?")
    s.check("price answered (₹176)", "₹176" in c.last["reply"], c.last["reply"][:100])
    s.check("no sales pitch", "सुझाव" not in c.last["reply"])
    c.close()


STEPS = [("1", "Scheduler: AI queue and human queue", step_scheduler),
         ("2", "R063 order, 10 -> 15 correction, full read-back, confirm", step_order),
         ("3", "Stop audio during the summary: no commit", step_stop),
         ("4", "R059 out of stock: alternative only with consent", step_out_of_stock),
         ("5", "R083 stock cap", step_stock_cap),
         ("6", "Hindi -> English switch keeps the cart", step_language),
         ("7", "Another retailer's data is refused", step_privacy),
         ("8", "Do not call", step_dnc),
         ("9", "Inbound price question, no pitch", step_inbound)]


# --------------------------------------------------------------------------- runner


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(config: Path, text_only: bool, scratch: Path) -> tuple[subprocess.Popen, str, list[str]]:
    port = _free_port()
    cmd = [sys.executable, "-u", "scripts/serve.py", "--config", str(config), "--port", str(port),
           "--fresh", "--runtime-db", str(scratch / "rehearsal.db")]
    cmd += ["--text-only"] if text_only else ["--offline"]
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace",
                            env={**os.environ, "PYTHONWARNINGS": "ignore", "PYTHONUTF8": "1",
                                 "PYTHONIOENCODING": "utf-8"})
    url, lines, deadline = f"http://127.0.0.1:{port}", [], time.time() + 600
    assert proc.stdout is not None
    for line in proc.stdout:
        lines.append(line.rstrip())
        if line.startswith(("warm-up", "WARNING")):
            print("  server:", line.rstrip())
        if "warm-up" in line or time.time() > deadline:
            break
    for _ in range(120):
        try:
            Server(url).get("/api/status")
            return proc, url, lines
        except OSError:
            time.sleep(0.5)
    proc.terminate()
    raise RuntimeError("server did not start:\n" + "\n".join(lines[-20:]))


def render(report: dict) -> str:
    st = report["status"]
    out = ["# Demo rehearsal", "",
           f"- Run {report['when']} on {report['platform']} with `{report['config']}`: "
           f"interpreter {st.get('llm_model') or st.get('llm_provider')}, STT {st.get('stt')}, "
           f"TTS {st.get('tts')}.",
           "- Retailer turns were **typed** (UI typed-input path), so speech recognition is not "
           "exercised; agent replies were synthesised to audio and playback acknowledged as the "
           "browser does. Not a voice-accuracy or laptop result.",
           f"- Server warm-up: {report.get('warmup') or 'n/a'}",
           f"- **{report['passed']}/{report['total']} demo steps passed**; LLM fallbacks during "
           f"the run: {report['llm_fallbacks']}.", ""]
    for s in report["steps"]:
        out.append(f"## {s['id']}. {s['title']} — {'PASS' if s['passed'] else 'FAIL'}")
        out.append("")
        for name, ok, detail in s["checks"]:
            out.append(f"- {'✓' if ok else '✗'} {name}" + (f" — `{detail}`" if detail and not ok else ""))
        if s["turns"]:
            out += ["", "| Retailer | Agent | Reply + audio ready (s) |", "|---|---|---|"]
            for t in s["turns"]:
                said = t["retailer"] or "*(call starts)*"
                agent = t["agent"].replace("|", "/").replace("\n", " ") or "—"
                out.append(f"| {said} | {agent} | {t['wall_s']} |")
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "ollama.toml")
    ap.add_argument("--url", default="")
    ap.add_argument("--text-only", action="store_true")
    ap.add_argument("--only", default="", help="comma list of step ids")
    ap.add_argument("--out", type=Path, default=ROOT / "demo")
    args = ap.parse_args(argv)
    proc, warmup = None, ""
    scratch = args.out / ".scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        if args.url:
            url = args.url
        else:
            print("starting the demo server (loads models once)...")
            proc, url, lines = start_server(args.config, args.text_only, scratch)
            warmup = "; ".join(l for l in lines if l.startswith(("warm-up", "WARNING")))
        server = Server(url)
        only = {x.strip() for x in args.only.split(",") if x.strip()}
        steps = []
        for sid, title, fn in STEPS:
            if only and sid not in only:
                continue
            server.reset()
            s = Step(sid, title)
            try:
                fn(server, s)
            except Exception as exc:  # noqa: BLE001 - a broken step is a failed step
                s.check(f"step ran without error ({type(exc).__name__})", False, str(exc)[:200])
            steps.append(s)
            print(f"  {'PASS' if s.passed else 'FAIL'} {sid}. {title}")
        status = server.get("/api/status")
        server.reset()
    finally:
        if proc:
            proc.terminate()
            proc.wait(15)
    import platform

    report = {"when": datetime.now().isoformat(timespec="seconds"),
              "platform": f"{platform.system()} {platform.machine()}", "config": args.config.name,
              "status": status, "warmup": warmup, "total": len(steps),
              "passed": sum(s.passed for s in steps),
              "llm_fallbacks": status.get("llm_fallbacks", 0),
              "steps": [{"id": s.id, "title": s.title, "passed": s.passed, "outcome": s.outcome,
                         "checks": s.checks, "turns": s.turns} for s in steps]}
    (args.out / "rehearsal.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    (args.out / "rehearsal.md").write_text(render(report), encoding="utf-8")
    print(f"{report['passed']}/{report['total']} steps passed; written {args.out / 'rehearsal'}.md")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
