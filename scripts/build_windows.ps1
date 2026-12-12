# Builds dist\PDFArticleRAG-Setup-<version>.exe on Windows 10/11.
# Needs: Python 3.12+ , Node.js 20+ , Inno Setup 6 (iscc on PATH or in Program Files).
# Run from the repository root:   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 [-SkipTests]
param([switch]$SkipTests)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "== 1/5 Python environment" -ForegroundColor Yellow
if (-not (Test-Path .venv)) { python -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
& .\.venv\Scripts\pip.exe install -r backend\requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

Write-Host "== 2/5 Tests" -ForegroundColor Yellow
if ($SkipTests) { Write-Host "   skipped (-SkipTests)" } else {
  Push-Location backend
  & ..\.venv\Scripts\python.exe -m pytest -q
  if ($LASTEXITCODE -ne 0) { throw "backend tests failed" }
  Pop-Location
}

Write-Host "== 3/5 User interface" -ForegroundColor Yellow
Push-Location frontend
npm ci
if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
if (-not $SkipTests) {
  npm run test
  if ($LASTEXITCODE -ne 0) { throw "frontend tests failed" }
}
npm run build
if ($LASTEXITCODE -ne 0) { throw "frontend build failed" }
Pop-Location

Write-Host "== 4/5 llama.cpp (CPU build for Windows)" -ForegroundColor Yellow
$llamaDir = Join-Path $Root "packaging\llama"
if (-not (Test-Path (Join-Path $llamaDir "llama-server.exe"))) {
  $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest" -Headers @{ "User-Agent" = "pdf-article-rag-build" }
  $asset = $rel.assets | Where-Object { $_.name -like "*bin-win-cpu-x64.zip" } | Select-Object -First 1
  if (-not $asset) { throw "no Windows CPU build in llama.cpp release $($rel.tag_name)" }
  Write-Host "   $($rel.tag_name): $($asset.name)"
  $zip = Join-Path $env:TEMP $asset.name
  Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zip
  New-Item -ItemType Directory -Force -Path $llamaDir | Out-Null
  Expand-Archive -Path $zip -DestinationPath $llamaDir -Force
  # some releases nest the files one folder down
  $exe = Get-ChildItem -Path $llamaDir -Recurse -Filter "llama-server.exe" | Select-Object -First 1
  if ($exe.DirectoryName -ne $llamaDir) { Get-ChildItem $exe.DirectoryName | Move-Item -Destination $llamaDir -Force }
  Set-Content -Path (Join-Path $llamaDir "VERSION.txt") -Value $rel.tag_name
}

Write-Host "== 5/5 Bundle and installer" -ForegroundColor Yellow
& .\.venv\Scripts\pyinstaller.exe packaging\app.spec --noconfirm
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$version = (& .\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0,'backend'); import pdfrag; print(pdfrag.__version__)").Trim()
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
if (-not (Test-Path $iscc)) { throw "Inno Setup 6 not found: install it from https://jrsoftware.org/isdl.php" }
& $iscc "/DAppVersion=$version" packaging\installer.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Write-Host "Done: dist\PDFArticleRAG-Setup-$version.exe" -ForegroundColor Green
