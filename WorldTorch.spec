# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build for WorldTorch.exe: one windowed exe with the game
# profiles and the app icon bundled, and the icon embedded in the exe.
#
# From the repo root, with PyInstaller and requirements.txt installed:
#     python -m PyInstaller --noconfirm --clean WorldTorch.spec
# The exe goes to dist\WorldTorch.exe (build\ holds PyInstaller's working
# files); both folders are in .gitignore.

import os

REPO = SPECPATH  # the folder this spec is in: the repo root
ICON = os.path.join(REPO, "assets", "WorldTorch.ico")

a = Analysis(
    [os.path.join(REPO, "src", "worldtorch", "gui", "__main__.py")],
    pathex=[os.path.join(REPO, "src")],
    binaries=[],
    datas=[
        (os.path.join(REPO, "profiles"), "profiles"),  # read by profiles.profiles_folder()
        (ICON, "assets"),  # the window and taskbar icon, read by gui.theme.app_icon_path()
        (os.path.join(REPO, "assets", "checkmark.svg"), "assets"),  # a checked checkbox's tick (gui.theme)
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="WorldTorch",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
)
