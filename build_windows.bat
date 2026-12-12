@echo off
rem Double-click to build the Windows installer (see README).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\build_windows.ps1"
pause
