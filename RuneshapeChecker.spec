# -*- mode: python ; coding: utf-8 -*-

# The current OCR backend uses Windows.Media.Ocr / WinRT, so tesserocr is
# no longer a runtime dependency and must not be collected here.

datas = [
    ('icons', 'icons'),
    ('Runeshape_Combinations.json', '.'),
    ('tessdata', 'tessdata'),
]
binaries = []
hiddenimports = [
    'settings_window',
    'overlay',
    'scan_engine',
    'ocr_scanner',
    'ru_translator',
    'price_repository',
    'screen_capture',
    'calibration',
    'config',
    'runeshape_database',
    'pynput.keyboard._win32',
    'pynput.mouse._win32',
    'mss.windows',
    'rapidfuzz.distance.Levenshtein',
    'winrt.windows.media.ocr',
    'winrt.windows.globalization',
    'winrt.windows.graphics.imaging',
    'winrt.windows.storage.streams',
]


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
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
    [],
    exclude_binaries=True,
    name='RuneshapeChecker',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icons\\logo.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='RuneshapeChecker',
)
