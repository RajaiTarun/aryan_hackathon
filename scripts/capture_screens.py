"""Capture fallback screenshots of the demo UI (headless Chrome/Brave/Chromium via CDP).

Usage: python scripts/capture_screens.py --config config/ollama.toml [--browser PATH]
Starts the demo server and a headless browser, plays the DEMO.md flow through the real UI
with typed retailer turns (agent audio really plays; playback events come from the page),
and saves PNGs to demo/screens/. For a presentation fallback if the live demo fails; these
are not voice results (speech recognition is not exercised by typed input).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.rehearse import Server, start_server  # noqa: E402

BROWSERS = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "C:/Program Files/Google/Chrome/Application/chrome.exe",
            "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
            "C:/Program Files/BraveSoftware/Brave-Browser/Application/brave.exe",
            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
            "google-chrome", "chromium", "chromium-browser", "brave-browser", "msedge"]


def find_browser(explicit: str) -> str:
    for cand in ([explicit] if explicit else BROWSERS):
        path = cand if Path(cand).is_file() else shutil.which(cand)
        if path:
            return path
    raise SystemExit("no Chrome/Brave/Chromium found: pass --browser PATH")


class Page:
    def __init__(self, ws):
        self.ws, self.n, self.pending, self.errors = ws, 0, {}, []

    async def reader(self):
        async for raw in self.ws:
            m = json.loads(raw)
            if m.get("id") in self.pending:
                self.pending.pop(m["id"]).set_result(m)
            elif m.get("method") == "Runtime.exceptionThrown":
                self.errors.append(m["params"]["exceptionDetails"].get("text", "error"))

    async def call(self, method, **params):
        self.n += 1
        fut = asyncio.get_running_loop().create_future()
        self.pending[self.n] = fut
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        r = await fut
        if "error" in r:
            raise RuntimeError(r["error"])
        return r["result"]

    async def js(self, expr):
        r = await self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")

    async def until(self, expr, timeout=60.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if await self.js(f"!!({expr})"):       # a DOM node serialises as {} (falsy)
                return True
            await asyncio.sleep(0.15)
        raise TimeoutError(expr)

    async def shot(self, path: Path):
        r = await self.call("Page.captureScreenshot", format="png")
        path.write_bytes(base64.b64decode(r["data"]))
        print("  saved", path.name)

    async def click(self, selector):
        await self.js(f"document.querySelector({json.dumps(selector)}).click()")

    async def idle(self):
        """Agent finished replying: not busy, no audio playing."""
        await self.until("document.getElementById('busy').hidden && "
                         "document.getElementById('speaking').hidden", 120)

    async def say(self, text):
        n = await self.js("document.querySelectorAll('#transcript li.agent').length")
        await self.js(f"document.getElementById('typed-text').value = {json.dumps(text)}")
        await self.js("document.getElementById('typed').requestSubmit()")
        await self.until(f"document.querySelectorAll('#transcript li.agent').length > {n}", 120)
        await self.idle()

    async def start_outbound(self, rid):
        await self.js("document.querySelector('input[name=mode][value=outbound]').click()")
        await self.until(f"document.querySelector('#queue li[data-id={json.dumps(rid)}]')", 30)
        await self.click(f'#queue li[data-id="{rid}"]')
        await self.click("#start")
        await self.until("document.querySelectorAll('#transcript li.agent').length >= 1", 60)
        await self.idle()

    async def hangup_if_needed(self):
        if not await self.js("document.getElementById('hangup').disabled"):
            await self.click("#hangup")
            await self.until("document.getElementById('hangup').disabled", 30)


async def flow(page: Page, server: Server, out: Path):
    async def fresh():
        server.reset()
        await page.call("Page.navigate", url=server.url + "/")
        await page.until("document.querySelectorAll('#queue li[data-id]').length > 0", 60)

    await fresh()
    await page.shot(out / "01_scheduler_queue.png")

    await page.start_outbound("R063")
    for t in ("haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do", "nahi 15 kar do", "bas"):
        await page.say(t)
    await page.say("nahi")                                   # declines the one cross-sell
    await page.shot(out / "02_full_summary_read_back.png")
    await page.say("haan")
    await page.until("document.getElementById('outcome').textContent.includes('order')", 30)
    await page.shot(out / "03_order_captured.png")
    await page.click('.tab[data-view="operator"]')
    await page.until("document.querySelector('#op-orders table')", 30)
    await page.shot(out / "04_operator_view.png")
    await page.click('.tab[data-view="call"]')

    await fresh()
    await page.start_outbound("R063")
    for t in ("haan ji", "haan", "Parachute 500 ml ke 10 piece bhej do",
              "can we speak in English please", "make it 12"):
        await page.say(t)
    await page.shot(out / "05_language_switch.png")
    await page.say("Balaji Provisions ne pichhle mahine kitna maal liya tha?")
    await page.shot(out / "06_other_retailer_data_refused.png")
    await page.hangup_if_needed()

    await fresh()
    await page.start_outbound("R059")
    for t in ("haan ji", "haan", "Parachute 500 ml 10 piece bhejo"):
        await page.say(t)
    await page.shot(out / "07_out_of_stock_alternative.png")
    await page.hangup_if_needed()

    await fresh()
    await page.js("document.querySelector('input[name=mode][value=inbound]').click()")
    await page.until("document.getElementById('account').options.length > 1", 30)
    await page.js("(() => { const s = document.getElementById('account');"
                  " s.value = [...s.options].find(o => o.textContent.includes('R001')).value; })()")
    await page.click("#start")
    await page.until("document.querySelectorAll('#transcript li.agent').length >= 1", 60)
    await page.idle()
    await page.say("Parachute 500 ml kitne ka hai?")
    await page.shot(out / "08_inbound_price.png")
    await page.hangup_if_needed()
    server.reset()


async def drive(browser_port: int, server: Server, out: Path):
    import websockets

    targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{browser_port}/json"))
    target = next(t for t in targets if t["type"] == "page")
    async with websockets.connect(target["webSocketDebuggerUrl"], max_size=64_000_000) as ws:
        page = Page(ws)
        reader = asyncio.create_task(page.reader())
        for domain in ("Runtime.enable", "Page.enable"):
            await page.call(domain)
        await page.call("Emulation.setDeviceMetricsOverride", width=1440, height=960,
                        deviceScaleFactor=1, mobile=False)
        await flow(page, server, out)
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        if page.errors:
            print("page errors:", page.errors)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "ollama.toml")
    ap.add_argument("--browser", default="")
    ap.add_argument("--out", type=Path, default=ROOT / "demo" / "screens")
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    scratch = ROOT / "demo" / ".scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    browser = find_browser(args.browser)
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
        asyncio.run(drive(port, Server(url), args.out))
    finally:
        chrome.terminate()
        proc.terminate()
        chrome.wait(10)
        proc.wait(15)
        shutil.rmtree(profile, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
