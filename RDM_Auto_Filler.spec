# -*- mode: python ; coding: utf-8 -*-

import sys
from pathlib import Path

# Version info
VERSION = "1.0.1"
AUTHOR = "Lutfi Fuadi Majid"
ORG = "Hamiqeis Edukasi Digital"

block_cipher = None

a = Analysis(
    ['gui.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('forms', 'forms'),
        ('data', 'data'),
        ('.env', '.'),
    ],
    hiddenimports=[
        'customtkinter',
        'playwright',
        'playwright.async_api',
        'pandas',
        'openpyxl',
        'dotenv',
        'tkinter',
        'tkinter.filedialog',
        'tkinter.messagebox',
        'tkinter.font',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'matplotlib',
        'numpy',
        'scipy',
        'PIL',
        'cv2',
        'IPython',
        'jupyter',
        'notebook',
        'pytest',
        'unittest',
    ],
    noarchive=False,
    optimize=1,
    cipher=block_cipher,
)
pyz = PYZ(a.pure, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='RDM_Auto_Filler',
    debug=False,
    bootloader_ignore_signals=False,
    strip=True,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # Version info for Windows
    # version='file_version_info.txt',
    # icon='app_icon.ico' if Path('app_icon.ico').exists() else None,
)