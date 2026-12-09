"""Record a short fallback demo video from the real UI (headless browser + ffmpeg).

Usage: python scripts/record_demo_video.py --config config/ollama.toml [--browser PATH]
Output: demo/fallback_demo.mp4 (about 3 minutes, 1280 px wide).

Picture: the real browser page after every turn. Sound: the exact agent audio (Kokoro WAV
frames) the page received over its WebSocket, captured via the browser's DevTools protocol;
nothing is re-synthesised. Retailer turns are TYPED (shown on screen with the "typed" tag),
so the video shows conversation logic and real agent speech, not speech recognition. A
title card says so. Needs ffmpeg (libx264 + aac) and Chrome/Brave/Chromium/Edge.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import html
import io
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.capture_screens import Page, find_browser  # noqa: E402
from scripts.rehearse import Server, start_server  # noqa: E402

RATE = 24_000
SCENES = [
    ("Outbound order with a correction",
     "R063 · Hindi · the agent proposes from the shop's own history; the retailer orders, "
     "corrects 10 → 15, hears the full read-back, then confirms",
     "R063", ["haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do", "nahi 15 kar do", "bas",
              "nahi", "haan"]),
    ("Out of stock: alternative only with consent",
     "R059 · Parachute 500 ml has zero stock at this shop's distributor", "R059",
     ["haan ji", "haan", "Parachute 500 ml 10 piece bhejo", "nahi", "bas"]),
    ("Language switch and privacy",
     "R063 · Hindi → English keeps the cart; a question about another shop is refused", "R063",
     ["haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do", "can we speak in English please",
      "make it 12", "Balaji Provisions ne pichhle mahine kitna maal liya tha?"]),
    ("Retailer calls in", "R001 · price question; no sales pitch on an inbound call", "inbound:R001",
     ["Parachute 500 ml kitne ka hai?"]),
]


class Recorder(Page):
    """Page that also keeps every binary WebSocket frame (the agent's WAV audio)."""

    def __init__(self, ws):
        super().__init__(ws)
        self.frames: list[bytes] = []

    async def reader(self):
        async for raw in self.ws:
            m = json.loads(raw)
            if m.get("id") in self.pending:
                self.pending.pop(m["id"]).set_result(m)
            elif m.get("method") == "Network.webSocketFrameReceived":
                frame = m["params"]["response"]
                if frame.get("opcode") == 2:
                    self.frames.append(base64.b64decode(frame["payloadData"]))
            elif m.get("method") == "Runtime.exceptionThrown":
                self.errors.append(m["params"]["exceptionDetails"].get("text", "error"))


def pcm_of(wavs: list[bytes], tail_s: float) -> bytes:
    out = bytearray()
    for data in wavs:
        with wave.open(io.BytesIO(data)) as w:
            if w.getframerate() != RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise ValueError("unexpected agent audio format")
            out += w.readframes(w.getnframes())
            out += b"\x00\x00" * int(0.25 * RATE)
    out += b"\x00\x00" * int(tail_s * RATE)
    return bytes(out)


def write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)


async def card(page: Page, title: str, sub: str, path: Path) -> None:
    doc = (f"<html><body style='margin:0;height:100vh;display:flex;flex-direction:column;"
           f"justify-content:center;align-items:center;background:#1f2a44;color:#fff;"
           f"font-family:system-ui,sans-serif;text-align:center'>"
           f"<div style='font-size:52px;font-weight:600;max-width:1200px'>{html.escape(title)}</div>"
           f"<div style='font-size:26px;margin-top:28px;max-width:1100px;opacity:.85;line-height:1.4'>"
           f"{html.escape(sub)}</div></body></html>")
    await page.call("Page.navigate", url="data:text/html;charset=utf-8," + urllib.request.quote(doc))
    await asyncio.sleep(0.5)
    await page.shot(path)


async def record(page: Recorder, server: Server, work: Path) -> list[tuple[Path, Path]]:
    clips: list[tuple[Path, Path]] = []
    n = 0

    def add(img: Path, pcm: bytes) -> None:
        wav = img.with_suffix(".wav")
        write_wav(wav, pcm)
        clips.append((img, wav))

    async def shoot_turn(tail: float = 0.8) -> None:
        nonlocal n
        n += 1
        img = work / f"{n:03d}.png"
        await page.shot(img)
        new, page.frames = page.frames, []
        add(img, pcm_of(new, tail if new else 1.6))

    n += 1
    await card(page, "AI retail sales assistant — fallback demo",
               "Real UI and real agent audio (Kokoro, Qwen3-4B via Ollama, local). Retailer turns "
               "are typed, so speech recognition is not shown. Synthetic workbook data.",
               work / f"{n:03d}.png")
    add(work / f"{n:03d}.png", b"\x00\x00" * int(5 * RATE))

    for title, sub, who, turns in SCENES:
        n += 1
        await card(page, title, sub, work / f"{n:03d}.png")
        add(work / f"{n:03d}.png", b"\x00\x00" * int(3.5 * RATE))
        server.reset()
        await page.call("Page.navigate", url=server.url + "/")
        await page.until("document.querySelectorAll('#queue li[data-id]').length > 0", 60)
        page.frames = []
        if who.startswith("inbound:"):
            rid = who.split(":", 1)[1]
            await page.js("document.querySelector('input[name=mode][value=inbound]').click()")
            await page.until("document.getElementById('account').options.length > 1", 30)
            await page.js("(() => { const s = document.getElementById('account'); s.value = "
                          f"[...s.options].find(o => o.textContent.startsWith({json.dumps(rid)})).value; }})()")
            await page.click("#start")
            await page.until("document.querySelectorAll('#transcript li.agent').length >= 1", 60)
            await page.idle()
        else:
            await page.start_outbound(who)
        await shoot_turn()
        for text in turns:
            await page.say(text)
            await shoot_turn()
        if who == "R063" and turns[-1] == "haan":
            await page.click('.tab[data-view="operator"]')
            await page.until("document.querySelector('#op-orders table')", 30)
            await shoot_turn(3.5)
            await page.click('.tab[data-view="call"]')
        await page.hangup_if_needed()
    server.reset()
    return clips


def assemble(clips: list[tuple[Path, Path]], work: Path, out: Path) -> None:
    parts = []
    for i, (img, wav) in enumerate(clips):
        part = work / f"part{i:03d}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(img),
                        "-i", str(wav), "-vf", "scale=1280:-2,format=yuv420p", "-r", "10",
                        "-c:v", "libx264", "-tune", "stillimage", "-crf", "28",
                        "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-shortest", str(part)],
                       check=True)
        parts.append(part)
    listing = work / "parts.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i",
                    str(listing), "-c", "copy", "-movflags", "+faststart", str(out)],
                   check=True, cwd=work)


async def drive(port: int, server: Server, work: Path) -> list[tuple[Path, Path]]:
    import websockets

    targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
    target = next(t for t in targets if t["type"] == "page")
    async with websockets.connect(target["webSocketDebuggerUrl"], max_size=128_000_000) as ws:
        page = Recorder(ws)
        reader = asyncio.create_task(page.reader())
        for domain in ("Runtime.enable", "Page.enable", "Network.enable"):
            await page.call(domain)
        await page.call("Emulation.setDeviceMetricsOverride", width=1440, height=960,
                        deviceScaleFactor=1, mobile=False)
        clips = await record(page, server, work)
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        if page.errors:
            print("page errors:", page.errors)
        return clips


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "ollama.toml")
    ap.add_argument("--browser", default="")
    ap.add_argument("--out", type=Path, default=ROOT / "demo" / "fallback_demo.mp4")
    args = ap.parse_args(argv)
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg not found")
    browser = find_browser(args.browser)
    scratch = ROOT / "demo" / ".scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="demo-video-", dir=scratch))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    profile = tempfile.mkdtemp(prefix="demo-browser-")
    proc, url, _ = start_server(args.config, False, scratch)
    chrome = subprocess.Popen([browser, "--headless=new", f"--remote-debugging-port={port}",
                               f"--user-data-dir={profile}", "--autoplay-policy=no-user-gesture-required",
                               "--no-first-run", "--no-default-browser-check", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=1)
                break
            except OSError:
                time.sleep(0.2)
        clips = asyncio.run(drive(port, Server(url), work))
    finally:
        chrome.terminate()
        proc.terminate()
        chrome.wait(10)
        proc.wait(15)
        shutil.rmtree(profile, ignore_errors=True)
    print(f"assembling {len(clips)} clips...")
    assemble(clips, work, args.out)
    shutil.rmtree(work, ignore_errors=True)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration,size",
                            "-of", "json", str(args.out)], capture_output=True, text=True)
    fmt = json.loads(probe.stdout)["format"]
    print(f"written {args.out} ({float(fmt['duration']):.0f} s, {int(fmt['size']) / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
