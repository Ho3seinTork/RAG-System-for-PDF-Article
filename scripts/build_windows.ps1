# Builds dist\PDFArticleRAG-Setup-<version>.exe on Windows 10/11.
# Needs: Python 3.12+ , Node.js 20+ , Inno Setup 6 (iscc on PATH or in Program Files).
# Run from the repository root:   powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 [-SkipTests]
param([switch]$SkipTests)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # the progress bar makes downloads many times slower in Windows PowerShell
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
  $headers = @{ "User-Agent" = "pdf-article-rag-build" }
  if ($env:GITHUB_TOKEN) { $headers["Authorization"] = "Bearer $($env:GITHUB_TOKEN)" }
  $tag = $null; $url = $null; $name = $null
  try {
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest" -Headers $headers
    $asset = $rel.assets | Where-Object { $_.name -like "*bin-win-cpu-x64.zip" } | Select-Object -First 1
    if ($asset) { $tag = $rel.tag_name; $url = $asset.browser_download_url; $name = $asset.name }
  } catch {
    Write-Host "   GitHub API not available ($($_.Exception.Message)); using the releases page instead"
  }
  if (-not $url) {
    # Without the API (rate limit): follow the 'latest' redirect to learn the tag; assets use a fixed name.
    $resp = Invoke-WebRequest -Uri "https://github.com/ggml-org/llama.cpp/releases/latest" -UseBasicParsing -Headers @{ "User-Agent" = "pdf-article-rag-build" }
    $final = if ($resp.BaseResponse.ResponseUri) { $resp.BaseResponse.ResponseUri.AbsoluteUri } else { $resp.BaseResponse.RequestMessage.RequestUri.AbsoluteUri }
    $tag = ($final.TrimEnd("/") -split "/")[-1]
    $name = "llama-$tag-bin-win-cpu-x64.zip"
    $url = "https://github.com/ggml-org/llama.cpp/releases/download/$tag/$name"
  }
  Write-Host "   $tag : $name"
  $zip = Join-Path $env:TEMP $name
  Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
  New-Item -ItemType Directory -Force -Path $llamaDir | Out-Null
  Expand-Archive -Path $zip -DestinationPath $llamaDir -Force
  # some releases nest the files one folder down
  $exe = Get-ChildItem -Path $llamaDir -Recurse -Filter "llama-server.exe" | Select-Object -First 1
  if ($exe.DirectoryName -ne $llamaDir) { Get-ChildItem $exe.DirectoryName | Move-Item -Destination $llamaDir -Force }
  Set-Content -Path (Join-Path $llamaDir "VERSION.txt") -Value $tag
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
