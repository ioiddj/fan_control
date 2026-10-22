# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Fan Control TUI.

Build with:
    pyinstaller fan-control.spec --clean --noconfirm

Or use the build script:
    ./scripts/build-pyinstaller.sh
"""

import os
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

block_cipher = None

# ── Collect all submodules from dependencies ──
# Textual lazy-loads widgets via __getattr__, so static analysis misses them.
hiddenimports = collect_submodules('textual')
hiddenimports += collect_submodules('rich')
hiddenimports += collect_submodules('pyfiglet')
hiddenimports += collect_submodules('plotext')

# Explicitly include known problematic modules
hiddenimports += [
    'textual.widgets._tab_pane',
    'textual.widgets._data_table',
    'textual.widgets._text_area',
    'textual.widgets._directory_tree',
    'textual.widgets._markdown',
    'textual.widgets._pretty',
    'textual.widgets._rich_log',
    'textual.widgets._selection_list',
    'textual.widgets._sparkline',
    'textual.widgets._sparkline_render',
    'textual._xterm_parser',
    'textual._css_parser',
    'textual._context',
    'textual._types',
    'textual._ansi_sequences',
    'textual._terminal_supports',
    'textual._filter_decorator',
    'textual._easing',
    'textual._on',
    'textual._types',
    'textual.css._default_css',
    'textual.css._styles_builder',
    'textual.css._styles_css',
    'textual.css._match',
    'textual.css._parsers',
    'textual.css._tokens',
    'textual.css._tree',
    'textual.message._message_base',
    'textual.message._message_pump',
    'textual.message._message_queue',
    'textual._cell_size',
    'textual._files',
    'textual._profile',
    'textual._queue',
    'textual._timer',
    'textual._width_string',
]

# ── Collect data files ──
datas = []
datas += collect_data_files('textual')
datas += collect_data_files('pyfiglet')
datas += collect_data_files('plotext')
# App stylesheet (Path(__file__).parent / "ui" / "styles.tcss")
datas += [('packages/fan-control/fan_control/ui/styles.tcss', 'fan_control/ui')]

# ── Analysis ──
a = Analysis(
    ['run_build.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'matplotlib',
        'numpy',
        'PIL',
        'pandas',
        'scipy',
        'pytest',
        'unittest',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='fan-control',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,          # CRITICAL: TUI apps need a console
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
