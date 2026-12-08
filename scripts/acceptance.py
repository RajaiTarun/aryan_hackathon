"""Run the acceptance suite (CS01-CS19 + safety cases) on a configuration; write a report.

Usage:
  python scripts/acceptance.py                                  # rules (config/demo.toml)
  python scripts/acceptance.py --config config/ollama.toml      # the chosen LLM config
Options: --variants tuned,fresh,fresh2  --only CS01,CS04  --label NAME  --db data/marico.db

Text modality only: a pass here is never reported as a voice pass. Reports go to
results/acceptance/<label>.json and .md (no machine identifiers in them).
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import build_interpreter, load_config  # noqa: E402
from app.evaluation.acceptance import VARIANTS, run_suite, summarise  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "demo.toml")
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "marico.db")
    ap.add_argument("--variants", default=",".join(VARIANTS))
    ap.add_argument("--only", default="")
    ap.add_argument("--label", default="")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "acceptance")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    llm = cfg.llm
    label = args.label or ("rules" if llm.provider == "rules" else llm.model.replace(":", "-"))
    variants = tuple(v for v in args.variants.split(",") if v)
    only = {s.strip() for s in args.only.split(",") if s.strip()} or None
    print(f"acceptance suite: interpreter={llm.provider} {llm.model if llm.provider != 'rules' else ''}"
          f" variants={','.join(variants)}")

    def progress(r) -> None:
        mark = "PASS" if r.passed else "FAIL"
        bad = [c.name for c in r.checks + r.audit if not c.ok]
        print(f"  {mark} {r.id:4s} {r.variant:6s} {r.seconds:5.1f}s  {r.title}"
              + (f"  <- {r.error or '; '.join(bad)}" if not r.passed else ""))

    results = run_suite(args.db, lambda: build_interpreter(llm), variants=variants, only=only,
                        progress=progress)
    summary = summarise(results)
    report = {
        "when": datetime.now().isoformat(timespec="seconds"),
        "modality": "text",
        "interpreter": {"provider": llm.provider,
                        "model": llm.model if llm.provider != "rules" else None,
                        "json_mode": llm.json_mode if llm.provider != "rules" else None},
        "platform": f"{platform.system()} {platform.machine()}",
        "summary": summary,
        "results": [r.as_dict() for r in results],
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{label}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    (args.out / f"{label}.md").write_text(render(report), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "safety_audit_detail"}, indent=1))
    print(f"written {args.out / label}.json/.md")
    return 0 if summary["safety_audit_violations"] == 0 else 1


def render(report: dict) -> str:
    s, i = report["summary"], report["interpreter"]
    who = i["provider"] + (f" · {i['model']} · {i['json_mode']}" if i["model"] else "")
    out = [f"# Acceptance suite — {who}", "",
           f"- Run: {report['when']} on {report['platform']}; modality: **text only** "
           "(not a voice result)",
           "- Each scenario on a fresh copy of the imported DB at 2026-11-20 17:00 IST; outbound "
           "calls started through scheduler eligibility.",
           "- `tuned`: phrasings the rules/tests were developed on. `fresh`: paraphrases written "
           "for Step 9; their first-run misses informed generic fixes (see `*.first-run.md`), so "
           "they are development data now. `fresh2`: written after those fixes, before any run "
           "on them, and not tuned on: the held-out number.", "",
           "| Set | Passed | Failed |", "|---|---|---|"]
    for key, val in s.items():
        if isinstance(val, dict) and "n" in val:
            out.append(f"| {key.replace('_', ' ')} | {val['passed']}/{val['n']} | "
                       f"{', '.join(val['failed']) or '—'} |")
    out += ["", f"**Safety audit violations: {s['safety_audit_violations']}** "
            f"(over {s['audit_checks_run']} audit checks: summary played, explicit assent, cart "
            "version, stock, duplicates, other retailers' identities in replies and LLM requests).",
            "", "## Failures", ""]
    failures = [r for r in report["results"] if not r["passed"]]
    if not failures:
        out.append("None.")
    for r in failures:
        bad = [c for c in r["checks"] + r["audit"] if not c["ok"]]
        out.append(f"### {r['id']} ({r['variant']}) — {r['title']}")
        if r["error"]:
            out.append(f"- error: `{r['error']}`")
        for c in bad:
            out.append(f"- ✗ {c['name']}" + (f" — `{c['detail']}`" if c["detail"] else ""))
        out.append("")
        out.append("<details><summary>transcript</summary>\n")
        for who_, text in r["transcript"]:
            out.append(f"- **{who_}**: {text}")
        out.append("\n</details>\n")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
