#!/usr/bin/env bash
# One-click setup + measurement run (macOS or Linux). Run from anywhere:
#   bash scripts/one_click.sh                     # set up, offer to record, measure
#   bash scripts/one_click.sh --no-record         # skip recording (synthetic audio only)
#   bash scripts/one_click.sh --speaker NAME      # recordings in results/voice_fixtures/NAME
#   bash scripts/one_click.sh -- --skip tests     # anything after -- goes to laptop_run.py
#
# Safe to re-run: every step skips what is already done. It installs nothing system-wide;
# it tells you if uv or Ollama is missing. Output: results/laptop/summary.md on a machine
# with an NVIDIA GPU, otherwise results/dev_machine/summary.md (labelled NOT the target laptop).
set -euo pipefail

cd "$(dirname "$0")/.."
SPEAKER="tester1"
RECORD="ask"
CONFIG="config/ollama.toml"
MODEL="qwen3:4b-instruct-2507-q4_K_M"
OLLAMA_URL="http://127.0.0.1:11434"
EXTRA=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --speaker) SPEAKER="$2"; shift 2 ;;
    --no-record) RECORD="no"; shift ;;
    --config) CONFIG="$2"; shift 2 ;;
    --) shift; EXTRA=("$@"); break ;;
    *) echo "unknown option: $1"; exit 2 ;;
  esac
done
PY=".venv/bin/python"
step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }
fail() { printf '\n\033[31mSTOPPED: %s\033[0m\n' "$1"; exit 1; }

step "1/7 Tools"
command -v uv >/dev/null || fail "uv is not installed. Install it: https://docs.astral.sh/uv/getting-started/installation/ then re-run."
command -v ollama >/dev/null || fail "Ollama is not installed. Install it: https://ollama.com/download then re-run."
echo "uv and ollama found"

step "2/7 Python environment (first time: several minutes of downloads)"
[[ -x "$PY" ]] || uv venv --python 3.11 .venv
uv pip install -q -p .venv -e ".[dev,voice]"
if ! "$PY" -c "import en_core_web_sm" 2>/dev/null; then
  uv pip install -q -p .venv "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
fi
echo "environment ready"

step "3/7 Database"
if [[ ! -f data/marico.db ]]; then
  "$PY" scripts/profile_workbook.py >/dev/null
  "$PY" scripts/import_workbook.py --db data/marico.db
else
  echo "data/marico.db exists (delete it to rebuild from the workbook)"
fi

step "4/7 Local LLM (Ollama)"
if ! curl -fs "$OLLAMA_URL/api/tags" >/dev/null; then
  echo "starting ollama serve in the background (log: results/ollama.log)"
  mkdir -p results
  nohup ollama serve > results/ollama.log 2>&1 &
  for _ in $(seq 1 30); do curl -fs "$OLLAMA_URL/api/tags" >/dev/null && break; sleep 1; done
  curl -fs "$OLLAMA_URL/api/tags" >/dev/null || fail "Ollama did not start; see results/ollama.log"
fi
if ! curl -fs "$OLLAMA_URL/api/tags" | grep -q "\"$MODEL\""; then
  echo "downloading $MODEL (about 2.5 GB, once)"
  ollama pull "$MODEL"
fi
echo "Ollama running with $MODEL"

step "5/7 Voice models + environment check (first time downloads Whisper and Kokoro)"
"$PY" scripts/voice_check.py --config "$CONFIG" || fail "voice check failed: copy the error above to Claude"

step "6/7 Your recordings (real speech; needed for accuracy numbers)"
AUDIO_DIR="results/voice_fixtures/$SPEAKER"
MISSING=$("$PY" - "$AUDIO_DIR" <<'PYEOF'
import json, sys
from pathlib import Path
d = json.load(open("eval/voice_fixtures.json", encoding="utf-8"))
ids = [f["id"] for g in ("fixtures", "call", "heldout", "fresh") for f in d.get(g, [])]
print(",".join(i for i in ids if not (Path(sys.argv[1]) / f"{i}.wav").is_file()))
PYEOF
)
if [[ -n "$MISSING" && "$RECORD" != "no" ]]; then
  COUNT=$(tr ',' '\n' <<<"$MISSING" | wc -l | tr -d ' ')
  echo "$COUNT sentences still to record in $AUDIO_DIR (about 15 minutes for all of them)."
  echo "Each one: press Enter, say it naturally, press Enter again. Use a headset in a quiet room."
  read -r -p "Record now? [y/N] " answer
  if [[ "$answer" =~ ^[Yy] ]]; then
    "$PY" scripts/record_fixtures.py --speaker "$SPEAKER" --only "$MISSING"
    MISSING=""
  fi
fi
ARGS=(--config "$CONFIG")
if [[ -z "$MISSING" && -d "$AUDIO_DIR" ]]; then
  ARGS+=(--audio-dir "$AUDIO_DIR")
  echo "using your recordings in $AUDIO_DIR"
else
  echo "no complete recordings: the run will measure latency/memory with synthetic audio only"
fi

step "7/7 Measurement run (about 30-45 minutes; keep the charger in, close other apps)"
if command -v nvidia-smi >/dev/null; then OUT="results/laptop"; else OUT="results/dev_machine"; fi
ARGS+=(--out "$OUT")
"$PY" scripts/laptop_run.py "${ARGS[@]}" ${EXTRA[@]+"${EXTRA[@]}"} || true

printf '\n\033[1mDone.\033[0m Summary: %s/summary.md\n' "$OUT"
echo "Now: 1) listen to the WAVs in results/voice_check/ (LISTEN_CHECKLIST.md),"
echo "     2) send Claude $OUT/summary.md and a line on how the Hindi voice sounded."
