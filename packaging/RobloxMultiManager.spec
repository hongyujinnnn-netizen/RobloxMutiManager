# -*- mode: python ; coding: utf-8 -*-
"""Thin-runtime PyInstaller spec: bundles Python + heavy 3rd-party libraries once,
while shipping app .py files & assets in app_builtin/ so in-app hot-patches override them cleanly.
"""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parent

# Plain-file fallback snapshot of app code bundled inside _MEIPASS/app_builtin/
APP_TOP_FILES = [
    'main.py',
    'ui.py',
    'theme.py',
    'theme_xmas.py',
    'farm_controller.py',
    'farm_view.py',
]

app_builtin_datas = [
    (str(ROOT / f), 'app_builtin')
    for f in APP_TOP_FILES
    if (ROOT / f).is_file()
]
for core_py in sorted((ROOT / 'core').glob('*.py')):
    app_builtin_datas.append((str(core_py), 'app_builtin/core'))
src_root = ROOT / 'src'
for pkg_py in sorted((src_root / 'rbx_manager').rglob('*.py')):
    if '__pycache__' in pkg_py.parts:
        continue
    app_builtin_datas.append((str(pkg_py), f'app_builtin/{pkg_py.parent.relative_to(src_root).as_posix()}'))

datas = (
    [(str(ROOT / 'assets'), 'assets'), (str(ROOT / 'assets'), 'app_builtin/assets')]
    + app_builtin_datas
    + collect_data_files('customtkinter')
)

# Exclude our own app modules from PYZ so hot-patched .py files on sys.path always win
APP_EXCLUDES = [
    'main',
    'ui',
    'theme',
    'theme_xmas',
    'storage',
    'launcher',
    'roblox_api',
    'mutex',
    'farm_controller',
    'farm_view',
    'version',
    'core',
    'core.capture',
    'core.engine',
    'core.farm_stats',
    'core.fishing',
    'core.hotbar',
    'core.hotkey_registry',
    'core.hotkeys',
    'core.hunt',
    'core.input_controller',
    'core.keybinds',
    'core.matcher',
    'core.mining',
    'core.models',
    'core.navigation',
    'core.paths',
    'core.respawn',
    'core.storage',
    'core.updater',
    'core.window_manager',
    'rbx_manager',
]

a = Analysis(
    [str(ROOT / 'src' / 'rbx_manager' / 'app' / 'bootstrap.py')],
    pathex=[str(ROOT), str(ROOT / 'src')],
    binaries=[],
    datas=datas,
    hiddenimports=[
        # Win32 / DPAPI / Credential Manager
        'win32cred',
        'win32crypt',
        'win32timezone',
        'pywintypes',
        # UI / Imaging
        'customtkinter',
        'PIL',
        'PIL.Image',
        'PIL.ImageChops',
        'PIL.ImageDraw',
        'PIL.ImageFilter',
        'PIL.ImageFont',
        'PIL.ImageGrab',
        'PIL.ImageOps',
        'PIL.ImageTk',
        'PIL._tkinter_finder',
        # Networking
        'requests',
        'requests.adapters',
        # Vision / Automation / Hotkeys
        'cv2',
        'numpy',
        'mss',
        'mss.windows',
        'pynput',
        'pynput.keyboard',
        'pynput.keyboard._win32',
        'pynput.mouse',
        'pynput.mouse._win32',
        # Stdlib modules used by dynamically loaded app code
        'webbrowser',
        'zipfile',
        'hashlib',
        'shutil',
        'uuid',
        'queue',
        'concurrent.futures',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=APP_EXCLUDES,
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
    name='RobloxMultiManager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(ROOT / 'assets' / 'icon.ico')],
)
