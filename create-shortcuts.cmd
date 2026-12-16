@echo off
REM Puts "Start Helix" and "Stop Helix" buttons, with the Helix icon, on your Desktop and in the
REM Start menu (folder "Helix"). Run it once; run it again if you move this folder.
REM Remove them with:  create-shortcuts.cmd -Remove
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install-shortcuts.ps1" %*
pause
