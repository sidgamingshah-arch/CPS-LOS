@echo off
REM Helix one-click local setup for Windows. Double-click this file, or run it from a
REM terminal. It bootstraps PowerShell past the execution-policy block and hands off to
REM scripts\setup-local.ps1 (build -> install -> start -> open browser). Pass-through
REM flags e.g.:  start-helix.cmd -Rebuild -Seed
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup-local.ps1" %*
