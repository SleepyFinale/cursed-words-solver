# -*- mode: python ; coding: utf-8 -*-
"""Windowed onedir build. data/ is packed for the frozen path helper."""

import importlib.util
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).resolve().parent
datas = []
for folder, dest in (
    (root / "data" / "wiki", "data/wiki"),
    (root / "data" / "game", "data/game"),
):
    for path in sorted(folder.glob("*.json")):
        if path.name.startswith("_"):
            continue
        datas.append((str(path), dest))

# Optional native exact scorer (native/, cws_native.*.pyd): bundled when the build Python has
# it installed (pip install --no-build-isolation ./native), else the app runs on Python
# (engine/native.py sets LOAD_ERROR and falls back; no native/src in the bundle, so no stale check).
hiddenimports = collect_submodules("cursed_words_solver")
if importlib.util.find_spec("cws_native") is not None:
    hiddenimports.append("cws_native")
    print("CursedWordsSolver.spec: bundling cws_native")
else:
    print("CursedWordsSolver.spec: cws_native not installed, bundle runs on the Python scorer")

a = Analysis(
    [str(root / "cursed_words_solver" / "app.py")],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[str(root / "thunderstore" / "pyi_rth_stdio.py")],
    excludes=["pytest", "lightgbm"],  # only the simulator's AI uses it; the app never loads that
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CursedWordsSolver",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="CursedWordsSolver",
)
