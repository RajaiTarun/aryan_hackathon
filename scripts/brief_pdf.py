"""Render the evaluator brief to PDF (markdown-it-py -> HTML -> headless Chrome/Brave/Edge).

Usage: python scripts/brief_pdf.py [--browser PATH]  ->  MARICO_EVALUATOR_BRIEF_V2.pdf
Re-run after scripts/fill_brief.py so the PDF carries the laptop results.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.capture_screens import Page, find_browser  # noqa: E402

CSS = """
@page { size: A4; margin: 16mm 15mm; }
body { font-family: -apple-system, 'Segoe UI', 'Noto Sans', 'Noto Sans Devanagari', sans-serif;
       font-size: 10pt; line-height: 1.42; color: #1d2330; }
h1 { font-size: 18pt; margin: 0 0 2pt; } h2 { font-size: 12.5pt; color: #444; margin: 0 0 10pt; }
h3 { font-size: 12pt; margin: 14pt 0 5pt; border-bottom: 1px solid #ddd; padding-bottom: 2pt; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0; font-size: 8.8pt; page-break-inside: auto; }
th, td { border: 1px solid #d0d4dc; padding: 3pt 5pt; vertical-align: top; text-align: left; }
th { background: #f0f2f6; } tr { page-break-inside: avoid; }
code { font-size: 8.6pt; background: #f3f4f6; padding: 0 2pt; border-radius: 2pt; }
pre { background: #f6f7f9; padding: 6pt; font-size: 8.5pt; line-height: 1.25; }
pre code { background: none; padding: 0; }
p, li { margin: 3pt 0; }
"""


def main(argv: list[str] | None = None) -> int:
    from markdown_it import MarkdownIt

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", type=Path, default=ROOT / "MARICO_EVALUATOR_BRIEF_V2.md")
    ap.add_argument("--out", type=Path, default=ROOT / "MARICO_EVALUATOR_BRIEF_V2.pdf")
    ap.add_argument("--browser", default="")
    args = ap.parse_args(argv)
    body = MarkdownIt("commonmark").enable("table").render(args.source.read_text(encoding="utf-8"))
    page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Evaluator brief</title>"
            f"<style>{CSS}</style></head><body>{body}</body></html>")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "brief.html"
        src.write_text(page, encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        # Printing via the DevTools protocol: the --print-to-pdf command-line path hangs in
        # some Chromium builds (measured with Brave on macOS).
        browser = subprocess.Popen([find_browser(args.browser), "--headless=new",
                                    f"--remote-debugging-port={port}", f"--user-data-dir={tmp}/profile",
                                    "--no-first-run", "about:blank"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=1)
                    break
                except OSError:
                    time.sleep(0.2)
            pdf = asyncio.run(_print(port, src.as_uri()))
        finally:
            browser.terminate()
            browser.wait(10)
    args.out.write_bytes(pdf)
    pages = len(re.findall(rb"/Type\s*/Page[^s]", pdf))
    print(f"written {args.out} ({len(pdf) / 1e3:.0f} kB, {pages} pages)")
    return 0


async def _print(port: int, url: str) -> bytes:
    import websockets

    target = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                  if t["type"] == "page")
    async with websockets.connect(target["webSocketDebuggerUrl"], max_size=64_000_000) as ws:
        page = Page(ws)
        reader = asyncio.create_task(page.reader())
        await page.call("Page.enable")
        await page.call("Page.navigate", url=url)
        await page.until("document.readyState === 'complete'", 30)
        result = await page.call("Page.printToPDF", printBackground=True, preferCSSPageSize=True,
                                 displayHeaderFooter=False)
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        return base64.b64decode(result["data"])


if __name__ == "__main__":
    raise SystemExit(main())
