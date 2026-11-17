# Сборка одного исполняемого файла: pyinstaller deploy/aieval.spec
# На Windows получится dist/aieval.exe, на Linux и macOS — dist/aieval.
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent

a = Analysis(
    [str(root / "deploy" / "aieval_entry.py")],
    pathex=[str(root)],
    datas=[(str(root / "packs"), "packs"), (str(root / "web"), "web")],
    hiddenimports=collect_submodules("uvicorn") + collect_submodules("app") + ["anthropic", "pypdf"],
    excludes=["pytest", "tkinter", "psycopg", "psycopg_pool", "psycopg_binary"],   # exe работает на SQLite
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="aieval", console=True, upx=False)
