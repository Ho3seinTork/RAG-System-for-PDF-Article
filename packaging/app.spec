# PyInstaller spec: builds dist/PDFArticleRAG/ (one folder, fast start-up).
# Run from the repository root:  pyinstaller packaging/app.spec --noconfirm
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
datas, binaries, hiddenimports = [], [], []
for pkg in ("pymupdf4llm", "pymupdf", "onnxruntime", "webview", "uvicorn", "keyring"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

datas.append((str(ROOT / "frontend" / "dist"), "ui"))
llama = ROOT / "packaging" / "llama"
if llama.is_dir():  # llama.cpp Windows binaries, fetched by scripts/build_windows.ps1
    datas.append((str(llama), "llama"))

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT / "backend")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports + ["pdfrag.server", "keyring.backends.Windows", "clr"],
    excludes=["tkinter", "matplotlib", "pytest", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = ROOT / "packaging" / "icon.ico"
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="PDFArticleRAG",
    console=os.environ.get("PDFRAG_CONSOLE") == "1",
    icon=str(icon) if icon.exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="PDFArticleRAG")
