# =====================================================================================
#  Helix - one-click local setup for Windows (no Docker, no bash).
#  Double-click  start-helix.cmd  in the repo root, or run:
#     powershell -ExecutionPolicy Bypass -File scripts\setup-local.ps1
#
#  Flags:  -Rebuild    force a fresh Maven build even if jars exist
#          -Seed       also load demo obligors (needs Python 3)
#          -NoModules  skip the built-in Python modules (FinExtract, AI CAM, Auto-scoring)
#          -NoBrowser / -NoFrontend  skip those steps
#
#  What it does: if Helix is already running, just opens it. Otherwise: preflight
#  JDK(21+)+Node -> build jars (matches your JDK major) -> npm install -> start all 10
#  services (health-gated) -> start the built-in modules if Python 3.11+ is installed ->
#  start the Vite UI in its own window -> open the browser. Leaves one window open; press
#  Enter there (or run stop-helix.cmd) to stop everything. Handles paths with spaces
#  (OneDrive) and corporate execution policy. create-shortcuts.cmd puts Start / Stop
#  buttons for this on the Desktop and in the Start menu.
# =====================================================================================
param(
  [switch]$Rebuild,
  [switch]$Seed,
  [switch]$NoBrowser,
  [switch]$NoFrontend,
  [switch]$NoModules
)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..").Path
Set-Location $root

function Say($m)  { Write-Host $m -ForegroundColor Cyan }
function Ok($m)   { Write-Host "  [OK] $m" -ForegroundColor Green }
function Die($m)  { Write-Host "`n  [X] $m`n" -ForegroundColor Red; Read-Host "Press Enter to close"; exit 1 }

Say "`n=== Helix local setup ===`n"
if ($NoModules) { $env:HELIX_SKIP_MODULES = "1" }

# ---- 0. Already running? One click then just opens it, never a second copy ---------------
function Test-Up($url) { try { Invoke-WebRequest -UseBasicParsing $url -TimeoutSec 2 | Out-Null; return $true } catch { return $false } }
$backendUp = Test-Up "http://localhost:8080/actuator/health"
if ($backendUp -and ($NoFrontend -or (Test-Up "http://localhost:5173"))) {
  Ok "Helix is already running"
  if (-not $NoBrowser -and -not $NoFrontend) { Start-Process "http://localhost:5173" }
  Write-Host "  (to stop it, use stop-helix.cmd or the Stop Helix shortcut)"
  Start-Sleep -Seconds 4
  exit 0
}

# ---- 1. Preflight: Java 21+ -----------------------------------------------------------
$javaCmd = Get-Command java -ErrorAction SilentlyContinue
if (-not $javaCmd) {
  Die "Java not found on PATH. Install a JDK 21 or 25 (e.g. 'winget install EclipseAdoptium.Temurin.25.JDK'), reopen the terminal, and retry."
}
# `java -version` prints on stderr. Under Windows PowerShell 5.1 with ErrorActionPreference=Stop,
# a redirected native stderr line becomes a terminating error, so read it through cmd instead.
$verLine = (cmd /c "java -version 2>&1" | Select-Object -First 1) -join ""
$javaMajor = 0
if ($verLine -match 'version "(\d+)(\.(\d+))?') {
  $javaMajor = [int]$Matches[1]
  if ($javaMajor -eq 1 -and $Matches[3]) { $javaMajor = [int]$Matches[3] }  # 1.8 -> 8
}
if ($javaMajor -lt 21) { Die "Found Java major '$javaMajor' ($verLine). Helix needs JDK 21 or newer (25 preferred)." }
Ok "Java $javaMajor detected"

# Align JAVA_HOME with the java on PATH so the Maven wrapper can't pick a stale/older JDK.
$env:JAVA_HOME = Split-Path -Parent (Split-Path -Parent $javaCmd.Source)

# ---- 2. Preflight: Node (only if we'll run the UI) ------------------------------------
$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $NoFrontend -and -not $node) {
  Die "Node.js not found on PATH. Install Node 20 LTS (e.g. 'winget install OpenJS.NodeJS.LTS'), reopen the terminal, and retry. Or re-run with -NoFrontend to start only the backend."
}
if ($node) { Ok "Node $((& node -v))" }

# ---- 2b. Python (optional: the built-in modules) --------------------------------------
if (-not $NoModules -and -not (Get-Command py -ErrorAction SilentlyContinue) -and -not (Get-Command python -ErrorAction SilentlyContinue)) {
  Write-Host "  (Python 3.11+ not found: FinExtract, AI CAM and Auto-scoring will use their offline fallbacks." -ForegroundColor Yellow
  Write-Host "   Install it with 'winget install Python.Python.3.12' to run them.)" -ForegroundColor Yellow
}

# ---- 3. Build the service jars --------------------------------------------------------
$services = "config","counterparty","origination","risk","decision","portfolio","copilot","limit","workflow","gateway"
$missing  = $services | Where-Object { -not (Test-Path "$root\$_-service\target\$_-service.jar") }
if ($Rebuild -or $missing) {
  Say "Building service jars (JDK $javaMajor, ~2-3 min on first run)..."
  # Target the JDK you actually have: 25 matches the pom; 21 is a supported fallback.
  & "$root\mvnw.cmd" "-Dmaven.compiler.release=$javaMajor" "-DskipTests" "package"
  if ($LASTEXITCODE -ne 0) {
    Die "Maven build failed. If this is a JDK issue you can skip the build with prebuilt jars: run '.\scripts\fetch-prebuilt.ps1' then '.\scripts\run-all.ps1'."
  }
  Ok "Build complete"
} else {
  Ok "Service jars already built (use -Rebuild to force)"
}

# ---- 4. Frontend deps -----------------------------------------------------------------
$fe = "$root\frontend"
if (-not $NoFrontend -and -not (Test-Path "$fe\node_modules")) {
  Say "Installing frontend dependencies (npm install)..."
  Push-Location $fe
  cmd /c "npm install"
  $rc = $LASTEXITCODE
  Pop-Location
  if ($rc -ne 0) { Die "npm install failed in .\frontend" }
  Ok "Frontend dependencies installed"
}

# ---- 5. Start the backend (health-gated) ----------------------------------------------
if ($backendUp) {
  Ok "Backend already running"
} else {
  Say "`nStarting backend services..."
  & "$root\scripts\run-all.ps1"
}

# ---- 6. Optional demo data ------------------------------------------------------------
if ($Seed) {
  $py = Get-Command py -ErrorAction SilentlyContinue
  if (-not $py) { $py = Get-Command python -ErrorAction SilentlyContinue }
  if ($py) { Say "Seeding demo data..."; & $py.Source "$root\scripts\seed_demo_data.py"; Ok "Demo data seeded" }
  else     { Write-Host "  (skipping -Seed: Python not found)" -ForegroundColor Yellow }
}

# ---- 7. Start the UI in its own window ------------------------------------------------
$feProc = $null
if (-not $NoFrontend) {
  Say "Starting the UI (Vite) in a new window..."
  $feProc = Start-Process -FilePath "cmd.exe" -ArgumentList "/k","npm run dev" -WorkingDirectory $fe -PassThru
  $feProc.Id | Set-Content "$env:TEMP\helix-ui.pid"   # stop-all.ps1 closes this window's whole tree
  # wait until Vite answers before opening the browser
  for ($i = 0; $i -lt 40; $i++) {
    try { Invoke-WebRequest -UseBasicParsing "http://localhost:5173" -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep -Seconds 1 }
  }
  if (-not $NoBrowser) { Start-Process "http://localhost:5173" }
}

# ---- 8. Done --------------------------------------------------------------------------
Write-Host "`n============================================================" -ForegroundColor Green
Write-Host "  Helix is running." -ForegroundColor Green
Write-Host "    UI       : http://localhost:5173"
Write-Host "    Gateway  : http://localhost:8080"
Write-Host "    Login    : demo.user  /  Helix@2026"
Write-Host "    Logs     : $env:TEMP\helix-*.log, $env:TEMP\cps-*.log"
Write-Host "    Stop     : press Enter here, or run stop-helix.cmd"
Write-Host "============================================================`n" -ForegroundColor Green

Read-Host "Press Enter to STOP Helix (backend + UI)"
Say "Stopping..."
& "$root\scripts\stop-all.ps1"
Ok "Stopped."
