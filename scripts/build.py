"""Build a portable Windows folder, using dependencies installed in .runtime."""
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / '.runtime'))
os.chdir(root)
import subprocess
os.environ.setdefault('RUSTFLAGS', f'--remap-path-prefix={Path.home()}=/home/build --remap-path-prefix={root}=/work')
subprocess.run(['cargo','build','--locked','--release','--manifest-path','mcp_bridge/Cargo.toml'],check=True)
# Keep local build paths out of the Rust helper (set flags before cargo runs).
from PyInstaller.__main__ import run

run(['--noconfirm', '--clean', '--distpath', str(root / 'build' / 'release'),
     '--icon', str(root / 'web' / 'app.ico'), '--windowed', '--onedir', '--name', 'SkillDock',
     '--paths', str(root / '.runtime'), '--add-data', str(root / 'web') + os.pathsep + 'web',
     '--add-data',str(root/'mcp_bridge/target/release/skilldock-mcp.exe')+os.pathsep+'.',
     '--collect-all', 'webview', '--collect-all', 'clr_loader', '--collect-all', 'pythonnet',
     '--hidden-import', 'zstandard', '--hidden-import', '_cffi_backend',
     '--exclude-module', 'PyQt5', '--exclude-module', 'PyQt6', '--exclude-module', 'PySide6',
     '--exclude-module', 'matplotlib', '--exclude-module', 'pandas', '--exclude-module', 'numpy',
     str(root / 'app.py')])

import shutil
out = root / 'build/release/SkillDock'
shutil.copy2(root / 'LICENSE-lucide', out)
for symbols in out.rglob('*.pdb'):
    symbols.unlink()
