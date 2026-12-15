# =====================================================================================
#  Helix built-in Python modules on Windows: FinExtract (:8091), AI CAM (:8092, its ten
#  services on :8101-8110) and Auto-scoring (:8093). The Windows counterpart of
#  modules\<m>\cps-run.sh, called by run-all.ps1 / stop-all.ps1.
#
#     powershell -ExecutionPolicy Bypass -File scripts\modules-windows.ps1 [-Action start|stop|status]
#
#  Best effort, as in run-all.sh: a module that cannot start (no Python 3.11+, a failed
#  install, a busy port) is reported and skipped, and the Java service that calls it stays on
#  its labelled built-in fallback, so Helix still comes up. Each module gets its own venv in
#  modules\<m>\.venv-win, installed on first start and again only when its dependency files
#  change. Every module runs on loopback only, offline (stub model / fixture client), with
#  CPS_EMBEDDED=1: the gateway is the way in.
#  Logs: %TEMP%\cps-<module>.log (+ .err) · install logs: %TEMP%\cps-<module>-install.log
#  PIDs: %TEMP%\cps-<module>.pid · skip them all with HELIX_SKIP_MODULES=1
# =====================================================================================
param([ValidateSet("start", "stop", "status")][string]$Action = "start")
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..").Path
if (-not $env:HELIX_DATA_DIR) { $env:HELIX_DATA_DIR = "$root\data" }
$dataRoot = $env:HELIX_DATA_DIR
$tmp = $env:TEMP

$modules = @(
  @{ Name = "finextract"; Dir = "$root\modules\finextract"; Port = 8091; Timeout = 120;
     Health = "http://127.0.0.1:8091/health"; Deps = @("pyproject.toml"); ExtraPorts = @() },
  @{ Name = "aicam"; Dir = "$root\modules\ai-cam"; Port = 8092; Timeout = 240;
     Health = "http://127.0.0.1:8092/health"; Deps = @("pyproject.toml", "deploy\requirements.lock.txt");
     ExtraPorts = @(8101..8110) },
  @{ Name = "autoscoring"; Dir = "$root\modules\autoscoring"; Port = 8093; Timeout = 90;
     Health = "http://127.0.0.1:8093/api/health"; Deps = @("requirements.txt"); ExtraPorts = @() }
)

function Say($m)  { Write-Host "  $m" }
function Warn($m) { Write-Host "  $m" -ForegroundColor Yellow }
function Set-Default($name, $value) { if (-not (Test-Path "env:$name")) { Set-Item -Path "env:$name" -Value $value } }

function Test-Healthy($m) {
  try { return ((Invoke-WebRequest -UseBasicParsing $m.Health -TimeoutSec 3).StatusCode -eq 200) } catch { return $false }
}

function Test-PortBusy([int]$port) {
  $c = New-Object System.Net.Sockets.TcpClient
  try { return ($c.ConnectAsync("127.0.0.1", $port).Wait(400) -and $c.Connected) } catch { return $false } finally { $c.Close() }
}

# A Python 3.11+ to build the venvs from: the py launcher first (explicit versions), then python on PATH.
function Find-Python {
  $cands = @()
  if (Get-Command py -ErrorAction SilentlyContinue) { foreach ($v in "-3.12", "-3.11", "-3.13") { $cands += ,@("py", $v) } }
  if (Get-Command python -ErrorAction SilentlyContinue) { $cands += ,@("python", "") }
  foreach ($c in $cands) {
    try {
      if ($c[1]) { $v = & $c[0] $c[1] -c "import sys; print('%d.%d' % sys.version_info[:2])" }
      else       { $v = & $c[0] -c "import sys; print('%d.%d' % sys.version_info[:2])" }
      if ($LASTEXITCODE -eq 0 -and "$v" -match '^3\.(\d+)$' -and [int]$Matches[1] -ge 11) {
        return @{ Exe = (Get-Command $c[0]).Source; Pre = $c[1]; Version = "$v" }
      }
    } catch { }
  }
  return $null
}

# Run a native command to completion with its output in a log; return its exit code. Start-Process
# (not &) so stderr never becomes a PowerShell error, and paths with spaces stay quoted.
function Invoke-Logged($exe, [string]$argLine, $workDir, $log) {
  $p = Start-Process -FilePath $exe -ArgumentList $argLine -WorkingDirectory $workDir -NoNewWindow -PassThru `
        -RedirectStandardOutput $log -RedirectStandardError "$log.err"
  $null = $p.Handle
  $p.WaitForExit()
  return $p.ExitCode
}

function Get-DepsStamp($m) {
  $parts = foreach ($f in $m.Deps) { (Get-FileHash -Algorithm SHA256 (Join-Path $m.Dir $f)).Hash }
  return ($parts -join "+")
}

function Initialize-Venv($m, $base) {
  $venv = Join-Path $m.Dir ".venv-win"
  $py = Join-Path $venv "Scripts\python.exe"
  $stampFile = Join-Path $venv ".cps-deps"
  $stamp = Get-DepsStamp $m
  if ((Test-Path $py) -and (Test-Path $stampFile) -and ((Get-Content $stampFile -Raw).Trim() -eq $stamp)) { return $py }
  $log = Join-Path $tmp "cps-$($m.Name)-install.log"
  if (-not (Test-Path $py)) {
    Say "$($m.Name): creating its Python $($base.Version) environment (first run only)..."
    $argLine = ("$($base.Pre) -m venv `"$venv`"").Trim()
    if ((Invoke-Logged $base.Exe $argLine $m.Dir $log) -ne 0 -or -not (Test-Path $py)) { throw "could not create $venv (see $log.err)" }
  }
  Say "$($m.Name): installing its dependencies (first run only, a few minutes)..."
  switch ($m.Name) {
    "finextract"  { $argLine = "-m pip install --disable-pip-version-check -q -e ." }
    # The core dependencies, each pinned by the deployment lock (as cps-run.sh), not the whole lock.
    "aicam"       { $argLine = "-m pip install --disable-pip-version-check -q -c `"deploy\requirements.lock.txt`" -e ." }
    "autoscoring" { $argLine = "-m pip install --disable-pip-version-check -q -r requirements.txt" }
  }
  if ((Invoke-Logged $py $argLine $m.Dir $log) -ne 0) { throw "pip install failed (see $log.err)" }
  if ($m.Name -eq "finextract") {
    $check = "-c `"import app, fastapi, uvicorn, fitz, sqlalchemy`""
    if ((Invoke-Logged $py $check $m.Dir "$log.check") -ne 0) { throw "its dependencies do not import (see $log.check.err)" }
  }
  Set-Content -Path $stampFile -Value $stamp -Encoding ASCII
  return $py
}

# The module's environment (set on this process, inherited by the child) and its arguments.
function Get-ModuleLaunch($m, $py) {
  $env:CPS_EMBEDDED = "1"
  $env:PYTHONUNBUFFERED = "1"
  switch ($m.Name) {
    "finextract" {
      $d = Join-Path $dataRoot "finextract"
      New-Item -ItemType Directory -Force -Path (Join-Path $d "object_store") | Out-Null
      $env:FINEX_DATABASE_URL = "sqlite:///" + ((Join-Path $d "finextract.db") -replace '\\', '/')
      $env:FINEX_OBJECT_STORE_ROOT = Join-Path $d "object_store"
      $env:HF_HUB_OFFLINE = "1"; $env:TRANSFORMERS_OFFLINE = "1"   # nothing may download a model at run time
      return "-m uvicorn app.main:app --host 127.0.0.1 --port $($m.Port)"
    }
    "aicam" {
      # Operator overrides as cps-run.sh: modules\ai-cam\.env.cps KEY=VALUE lines; the environment wins.
      $envFile = Join-Path $m.Dir ".env.cps"
      if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile) {
          $l = $line.Trim()
          if (-not $l -or $l.StartsWith("#") -or $l -notmatch '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') { continue }
          Set-Default $Matches[1] ($Matches[2].Trim().Trim('"').Trim("'"))
        }
      }
      $d = Join-Path $dataRoot "aicam"
      New-Item -ItemType Directory -Force -Path $d | Out-Null
      Set-Default "CAM_BIND_HOST" "127.0.0.1"
      Set-Default "CAM_GATEWAY_PORT" "8092"
      $names = "CAM_AUTH_PORT", "CAM_MASTER_CONFIG_PORT", "CAM_DOCUMENT_PORT", "CAM_TAGGING_PORT", "CAM_ORCHESTRATION_PORT",
               "CAM_GENAI_PORT", "CAM_OUTPUT_PORT", "CAM_AUDIT_PORT", "CAM_RULES_PORT", "CAM_RETRIEVAL_PORT"
      for ($i = 0; $i -lt $names.Count; $i++) { Set-Default $names[$i] ("{0}" -f (8101 + $i)) }
      $env:CAM_DEV_MODE = "false"          # never developer mode as a CPS module
      Set-Default "CAM_LLM_PROVIDER" "mock"
      Set-Default "CAM_GENAI_EMBED_PROVIDER" "mock"
      Set-Default "CAM_RETRIEVAL_DEMO_CLEAR_ALL" "false"
      Set-Default "CAM_OCR_ENABLED" "false"
      Set-Default "CAM_AV_ICAP_ENABLED" "false"
      Set-Default "CAM_BLOB_BACKEND" "local"
      Set-Default "CAM_RETRIEVAL_BACKEND" "local"
      Set-Default "CAM_LOG_LEVEL" "info"
      if ($env:CAM_JWT_SECRET) {
        if ($env:CAM_JWT_SECRET.Length -lt 32) { throw "CAM_JWT_SECRET must be at least 32 characters" }
      } else {
        $sf = Join-Path $d ".jwt-secret"
        if (-not (Test-Path $sf) -or (Get-Item $sf).Length -eq 0) {
          $s = & $py -c "import secrets; print(secrets.token_urlsafe(48))"
          Set-Content -Path $sf -Value "$s".Trim() -Encoding ASCII -NoNewline
        }
        $env:CAM_JWT_SECRET = (Get-Content $sf -Raw).Trim()
      }
      return "scripts\run_stack.py --data-dir `"$d`" --log-dir `"$tmp`" --log-prefix cps-aicam-"
    }
    "autoscoring" {
      $d = Join-Path $dataRoot "autoscoring"
      New-Item -ItemType Directory -Force -Path $d | Out-Null
      $db = Join-Path $d "workbench.db"
      $argLine = "-u -m api --host 127.0.0.1 --port $($m.Port) --db `"$db`" --cps-embedded"
      if (-not (Test-Path $db)) { $argLine += " --seed" }   # first start: the fixture case
      if ($env:AUTOSCORING_LLM -ne "none") { $argLine += " --fixture-llm" }
      return $argLine
    }
  }
}

function Stop-Module($m) {
  $pidFile = Join-Path $tmp "cps-$($m.Name).pid"
  if (Test-Path $pidFile) {
    $procId = (Get-Content $pidFile -Raw).Trim()
    if ($procId -match '^\d+$' -and (Get-Process -Id $procId -ErrorAction SilentlyContinue)) {
      # /T: the whole tree (a venv's python.exe runs the base interpreter as a child; AI CAM's
      # supervisor runs ten services).
      try { & taskkill.exe /PID $procId /T /F | Out-Null } catch { }
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
  }
  $patterns = switch ($m.Name) {
    "finextract"  { @("*app.main:app*--port 8091*") }
    "aicam"       { @("*run_stack.py*cps-aicam-*", "*uvicorn cam.*") }
    "autoscoring" { @("*-m api *--port 8093*") }
  }
  Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $cl = $_.CommandLine; $cl -and ($patterns | Where-Object { $cl -like $_ }) } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

switch ($Action) {
  "start" {
    $base = Find-Python
    if (-not $base) {
      Warn "Python 3.11+ not found, so the built-in modules are skipped (install: winget install Python.Python.3.12)."
      Warn "FinExtract, AI CAM and Auto-scoring then use their labelled offline fallbacks inside Helix."
      return
    }
    Say "built-in modules: Python $($base.Version)"
    $launched = @()
    foreach ($m in $modules) {
      if (Test-Healthy $m) { Say "module $($m.Name) already running"; continue }
      $busy = @(@($m.Port) + $m.ExtraPorts | Where-Object { Test-PortBusy $_ })
      if ($busy.Count -gt 0) { Warn "module $($m.Name) NOT started: port(s) $($busy -join ', ') already in use"; continue }
      try {
        $py = Initialize-Venv $m $base
        $argLine = Get-ModuleLaunch $m $py
      } catch {
        Warn "module $($m.Name) NOT started: $($_.Exception.Message). Its built-in fallback is in use."
        continue
      }
      $log = Join-Path $tmp "cps-$($m.Name).log"
      $p = Start-Process -FilePath $py -ArgumentList $argLine -WorkingDirectory $m.Dir -NoNewWindow -PassThru `
            -RedirectStandardOutput $log -RedirectStandardError "$log.err"
      $p.Id | Set-Content (Join-Path $tmp "cps-$($m.Name).pid")
      $launched += ,@{ M = $m; P = $p; Since = Get-Date }
    }
    foreach ($l in $launched) {
      # Always probe at least once: a later module's first-run install can outlast this one's timeout.
      $m = $l.M
      $up = Test-Healthy $m
      while (-not $up -and -not $l.P.HasExited -and ((Get-Date) - $l.Since).TotalSeconds -lt $m.Timeout) {
        Start-Sleep -Seconds 1
        $up = Test-Healthy $m
      }
      if ($up) { Say "module $($m.Name) UP" }
      else {
        Warn "module $($m.Name) NOT running; its built-in offline fallback is in use (see $tmp\cps-$($m.Name).log.err)"
        Stop-Module $m
      }
    }
  }
  "stop" {
    foreach ($m in $modules) { Stop-Module $m }
    Say "built-in modules stopped"
  }
  "status" {
    foreach ($m in $modules) {
      if (Test-Healthy $m) { Say "module $($m.Name) UP ($($m.Health))" } else { Warn "module $($m.Name) not running" }
    }
  }
}
