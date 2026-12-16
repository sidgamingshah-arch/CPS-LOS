@echo off
REM Helix one-click STOP for Windows: every service, the built-in modules and the UI window that
REM start-helix.cmd opened. Double-click it, or use the "Stop Helix" shortcut (create-shortcuts.cmd).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop-all.ps1"
echo.
echo Helix stopped. This window closes in 5 seconds.
timeout /t 5 >nul
