# One-click setup + measurement run for Windows (PowerShell 5.1 or 7). From the repo folder:
#   powershell -ExecutionPolicy Bypass -File scripts\one_click.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\one_click.ps1 -NoRecord
#   powershell -ExecutionPolicy Bypass -File scripts\one_click.ps1 -Speaker tester2
#   powershell -ExecutionPolicy Bypass -File scripts\one_click.ps1 -Extra "--skip","tests"
#
# Same steps as scripts/one_click.sh. Safe to re-run: every step skips what is already done.
# Installs nothing system-wide; tells you if uv or Ollama is missing. Output:
# results\laptop\summary.md with an NVIDIA GPU, otherwise results\dev_machine\summary.md.
param(
    [string]$Speaker = "tester1",
    [switch]$NoRecord,
    [string]$Config = "config/ollama.toml",
    [string[]]$Extra = @()
)
# "Continue": in Windows PowerShell 5.1, "Stop" aborts on any stderr line a native program
# writes (Python warnings, uv progress). Native steps are checked by exit code instead.
$ErrorActionPreference = "Continue"
Set-Location (Split-Path -Parent $PSScriptRoot)

# Devanagari in console output and files: UTF-8 everywhere (Windows defaults to a code page).
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$Model = "qwen3:4b-instruct-2507-q4_K_M"
$OllamaUrl = "http://127.0.0.1:11434"
$Py = ".venv\Scripts\python.exe"

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host ""; Write-Host "STOPPED: $text" -ForegroundColor Red; exit 1 }
function Check($what) { if ($LASTEXITCODE -ne 0) { Fail "$what failed (exit $LASTEXITCODE): copy the error above to Claude" } }
function OllamaTags {
    try { return Invoke-RestMethod -Uri "$OllamaUrl/api/tags" -TimeoutSec 3 } catch { return $null }
}

Step "1/7 Tools"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Fail "uv is not installed. Install it: https://docs.astral.sh/uv/getting-started/installation/ then open a NEW PowerShell window and re-run."
}
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Fail "Ollama is not installed. Install it: https://ollama.com/download then open a NEW PowerShell window and re-run."
}
Write-Host "uv and ollama found"

Step "2/7 Python environment (first time: several minutes of downloads)"
if (-not (Test-Path $Py)) { uv venv --python 3.11 .venv; Check "creating the environment" }
uv pip install -q -p .venv -e ".[dev,voice]"; Check "installing packages"
& $Py -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('en_core_web_sm') else 1)"
if ($LASTEXITCODE -ne 0) {
    uv pip install -q -p .venv "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
    Check "installing the English language model"
}
Write-Host "environment ready"

Step "3/7 Database"
if (-not (Test-Path "data\marico.db")) {
    & $Py scripts\profile_workbook.py | Out-Null; Check "workbook profile"
    & $Py scripts\import_workbook.py --db data\marico.db; Check "database import"
} else {
    Write-Host "data\marico.db exists (delete it to rebuild from the workbook)"
}

Step "4/7 Local LLM (Ollama)"
$tags = OllamaTags
if ($null -eq $tags) {
    Write-Host "starting ollama serve in the background (log: results\ollama.log)"
    New-Item -ItemType Directory -Force -Path results | Out-Null
    Start-Process -FilePath "ollama" -ArgumentList "serve" -WindowStyle Hidden `
        -RedirectStandardOutput "results\ollama.log" -RedirectStandardError "results\ollama.err.log"
    for ($i = 0; $i -lt 30 -and $null -eq $tags; $i++) { Start-Sleep -Seconds 1; $tags = OllamaTags }
    if ($null -eq $tags) { Fail "Ollama did not start; see results\ollama.err.log" }
}
if (-not ($tags.models | Where-Object { $_.name -eq $Model })) {
    Write-Host "downloading $Model (about 2.5 GB, once)"
    ollama pull $Model; Check "ollama pull"
}
Write-Host "Ollama running with $Model"

Step "5/7 Voice models + environment check (first time downloads Whisper and Kokoro)"
& $Py scripts\voice_check.py --config $Config; Check "voice check"

Step "6/7 Your recordings (real speech; needed for accuracy numbers)"
$AudioDir = "results\voice_fixtures\$Speaker"
# Python snippet in a single-quoted here-string (no PowerShell expansion; no double quotes,
# which Windows PowerShell 5.1 mangles when passing arguments to native programs).
$ListMissing = @'
import json, sys
from pathlib import Path
d = json.load(open('eval/voice_fixtures.json', encoding='utf-8'))
ids = [f['id'] for g in ('fixtures', 'call', 'heldout', 'fresh') for f in d.get(g, [])]
print(','.join(i for i in ids if not (Path(sys.argv[1]) / (i + '.wav')).is_file()))
'@
$Missing = "$(& $Py -c $ListMissing $AudioDir)".Trim()
Check "listing recordings"
if ($Missing -and -not $NoRecord) {
    $count = ($Missing -split ",").Count
    Write-Host "$count sentences still to record in $AudioDir (about 15 minutes for all of them)."
    Write-Host "Each one: press Enter, say it naturally, press Enter again. Use a headset in a quiet room."
    $answer = Read-Host "Record now? [y/N]"
    if ($answer -match "^[Yy]") {
        & $Py scripts\record_fixtures.py --speaker $Speaker --only $Missing; Check "recording"
        $Missing = ""
    }
}
$RunArgs = @("--config", $Config)
if (-not $Missing -and (Test-Path $AudioDir)) {
    $RunArgs += @("--audio-dir", $AudioDir)
    Write-Host "using your recordings in $AudioDir"
} else {
    Write-Host "no complete recordings: the run will measure latency/memory with synthetic audio only"
}

Step "7/7 Measurement run (about 30-45 minutes; keep the charger in, close other apps)"
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { $Out = "results\laptop" } else { $Out = "results\dev_machine" }
$RunArgs += @("--out", $Out)
& $Py scripts\laptop_run.py @RunArgs @Extra

Write-Host ""
Write-Host "Done. Summary: $Out\summary.md" -ForegroundColor Green
Write-Host "Now: 1) listen to the WAVs in results\voice_check\ (LISTEN_CHECKLIST.md),"
Write-Host "     2) python scripts\fill_brief.py --dry-run   (laptop only), then send Claude $Out\summary.md"
