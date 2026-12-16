# =====================================================================================
#  Helix - "Start Helix" / "Stop Helix" buttons for Windows.
#  Run create-shortcuts.cmd in the repo root (or this file with -ExecutionPolicy Bypass).
#  Creates both shortcuts, with the Helix icon, on the Desktop and in Start > Helix.
#  -Remove deletes them again. Re-run after moving the repo: a shortcut holds the full path.
#
#  The shortcuts run cmd.exe with the .cmd file rather than pointing at the .cmd itself, so
#  Windows lets you pin them to the taskbar (it refuses to pin a batch file directly).
# =====================================================================================
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..").Path
$desktop = [Environment]::GetFolderPath("Desktop")            # follows a OneDrive-redirected Desktop
$startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Helix"
$cmdExe = Join-Path $env:SystemRoot "System32\cmd.exe"

$items = @(
  @{ Name = "Start Helix"; Script = "start-helix.cmd"; Icon = "scripts\windows\helix.ico";
     Description = "Start Helix (builds on the first run) and open it in the browser" },
  @{ Name = "Stop Helix"; Script = "stop-helix.cmd"; Icon = "scripts\windows\helix-stop.ico";
     Description = "Stop every Helix service, the built-in modules and the UI" }
)

if ($Remove) {
  foreach ($i in $items) { Remove-Item (Join-Path $desktop "$($i.Name).lnk") -ErrorAction SilentlyContinue }
  Remove-Item $startMenu -Recurse -ErrorAction SilentlyContinue
  Write-Host "`n  Helix shortcuts removed.`n" -ForegroundColor Green
  return
}

foreach ($i in $items) {
  if (-not (Test-Path (Join-Path $root $i.Script))) { throw "$($i.Script) is missing from $root" }
}
New-Item -ItemType Directory -Force -Path $startMenu | Out-Null
$shell = New-Object -ComObject WScript.Shell
foreach ($place in @($desktop, $startMenu)) {
  foreach ($i in $items) {
    $lnk = $shell.CreateShortcut((Join-Path $place "$($i.Name).lnk"))
    $lnk.TargetPath = $cmdExe
    # /c ""<path>"": cmd strips the outer pair, so a path with spaces (a OneDrive folder) stays whole.
    $lnk.Arguments = "/c `"`"$(Join-Path $root $i.Script)`"`""
    $lnk.WorkingDirectory = $root
    $lnk.IconLocation = "$(Join-Path $root $i.Icon),0"
    $lnk.Description = $i.Description
    $lnk.WindowStyle = 1
    $lnk.Save()
  }
}

Write-Host ""
Write-Host "  Created on your Desktop and in Start > Helix:" -ForegroundColor Green
Write-Host "    Start Helix   starts everything and opens http://localhost:5173 (just opens it if already running)"
Write-Host "    Stop Helix    stops everything"
Write-Host "  For a taskbar button: Start > Helix > right-click Start Helix > Pin to taskbar."
Write-Host "  If you move this folder, run create-shortcuts.cmd again."
Write-Host ""
