@echo off
rem Run from source without building an installer (needs Python and a built UI: cd frontend && npm ci && npm run build).
cd /d "%~dp0"
if not exist .venv python -m venv .venv
.venv\Scripts\pip install -q -r backend\requirements.txt
set PYTHONPATH=%~dp0backend
.venv\Scripts\python -m pdfrag
