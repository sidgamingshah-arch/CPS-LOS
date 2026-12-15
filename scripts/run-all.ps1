# Launch all Helix services locally against SQLite (Windows / PowerShell port of
# run-all.sh). Logs to %TEMP%\helix-*.log; PIDs to %TEMP%\helix-<svc>.pid so
# stop-all.ps1 can clean up. Build the jars first: mvn -DskipTests package
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..").Path
# Where the per-service SQLite files live. An explicit HELIX_DATA_DIR always wins. Otherwise
# default to <repo>\data - UNLESS the repo sits under a cloud-synced folder (OneDrive / Dropbox /
# Google Drive), where the sync client continuously locks the .db files (slow boots, "database is
# locked"). In that case fall back to a non-synced local path so startup is fast and reliable.
if (-not $env:HELIX_DATA_DIR) {
  if ($root -match 'OneDrive|Dropbox|Google Drive') {
    $env:HELIX_DATA_DIR = Join-Path $env:LOCALAPPDATA "Helix\data"
    Write-Host "  data dir -> $env:HELIX_DATA_DIR  (repo is under a cloud-synced folder; using a local, non-synced path to avoid SQLite locks)" -ForegroundColor Yellow
  } else {
    $env:HELIX_DATA_DIR = "$root\data"
  }
}
New-Item -ItemType Directory -Force -Path $env:HELIX_DATA_DIR | Out-Null

# The same settings scripts/run-all.sh gives the local stack, so Windows behaves like it.
# The externalised LLM endpoint config (provider `none`, offline, unless config\llm.yml says otherwise).
if (-not $env:HELIX_LLM_CONFIG) { $env:HELIX_LLM_CONFIG = "$root\config\llm.yml" }
# Local-stack switches run-all.sh sets (test-only hooks; the workflow catch-up records the acts
# already taken when a stage is reached).
if (-not $env:HELIX_RBAC_SIMULATE_OUTAGE_ENABLED) { $env:HELIX_RBAC_SIMULATE_OUTAGE_ENABLED = "true" }
if (-not $env:HELIX_NOTIFY_TEST_ENQUEUE_ENABLED)  { $env:HELIX_NOTIFY_TEST_ENQUEUE_ENABLED = "true" }
if (-not $env:HELIX_WORKFLOW_EVIDENCE_CATCH_UP)    { $env:HELIX_WORKFLOW_EVIDENCE_CATCH_UP = "NOT_RECORDED" }

# config first; the others fall back gracefully if it lags
$order = "config-service","counterparty-service","origination-service","risk-service",
         "decision-service","portfolio-service","copilot-service","limit-service",
         "workflow-service","gateway-service"
$ports = @{ "config-service"=8081; "counterparty-service"=8082; "origination-service"=8083;
            "risk-service"=8084; "decision-service"=8085; "portfolio-service"=8086;
            "copilot-service"=8087; "limit-service"=8088; "workflow-service"=8089;
            "gateway-service"=8080 }

foreach ($svc in $order) {
  $port = $ports[$svc]
  $jar  = "$root\$svc\target\$svc.jar"
  if (-not (Test-Path $jar)) {
    Write-Host "  !! $jar not found - run 'mvn -DskipTests package' first" -ForegroundColor Yellow
    continue
  }
  Write-Host "starting $svc on $port"
  # Pass the port as a Spring arg (race-free vs. mutating an env var in a loop).
  # QUOTE the jar path: Start-Process does NOT auto-quote -ArgumentList elements, so a repo
  # checked out under a path with spaces (e.g. C:\Users\Sid Shah\... or a OneDrive folder)
  # otherwise reaches java as `-jar C:\Users\Sid` and fails ("Unable to access jarfile ...").
  # A single argument STRING with the jar explicitly double-quoted works on PowerShell 5.1 + 7.
  $p = Start-Process -PassThru -NoNewWindow -FilePath "java" `
        -ArgumentList "-jar `"$jar`" --server.port=$port" `
        -RedirectStandardOutput "$env:TEMP\helix-$svc.log" `
        -RedirectStandardError  "$env:TEMP\helix-$svc.err.log"
  $p.Id | Set-Content "$env:TEMP\helix-$svc.pid"
}

Write-Host "All services launching. Waiting for health (up to 180s each - cold JVM + slow disks are normal)..."
foreach ($port in 8081,8082,8083,8084,8085,8086,8087,8088,8089,8080) {
  $up = $false
  for ($i = 0; $i -lt 180; $i++) {
    try {
      Invoke-WebRequest -UseBasicParsing "http://localhost:$port/actuator/health" -TimeoutSec 2 | Out-Null
      $up = $true; break
    } catch { Start-Sleep -Seconds 1 }
  }
  if ($up) { Write-Host "  :$port UP" }
  else     { Write-Host "  :$port DID NOT COME UP - see $env:TEMP\helix-*.log" -ForegroundColor Red }
}
# Built-in Python modules (FinExtract :8091, AI CAM :8092, Auto-scoring :8093). Optional: a module
# that cannot start leaves its owning service on the labelled offline fallback. HELIX_SKIP_MODULES=1 skips them.
if ($env:HELIX_SKIP_MODULES -ne "1") {
  try { & "$PSScriptRoot\modules-windows.ps1" -Action start }
  catch { Write-Host "  built-in modules not started: $($_.Exception.Message)" -ForegroundColor Yellow }
}
Write-Host "Helix is up. Gateway at http://localhost:8080"
