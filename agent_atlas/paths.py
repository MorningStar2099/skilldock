"""Path safety primitives shared by the read-only index and the write channels."""
from __future__ import annotations

import os
from pathlib import Path

SKIP_DIRS = {'.git', 'node_modules', '.venv', 'venv', '__pycache__', '.runtime', 'vendor',
             '.next', '.cache', 'Cache', 'Code Cache', '.sessions', '.idea', '.pytest_cache',
             'site-packages', '.mypy_cache', 'blob_storage', '.tox', '.DS_Store'}

# Anything matching this never leaves the machine, and never gets deleted on request.
SECRET_NAMES = ('auth.json', 'credentials.json', 'credentials.yaml', 'keyblob',
                '.credentials.yaml', 'cookies', 'login data', 'server.json')
SECRET_PARTS = ('.ssh', '.aws', '.sandbox-secrets')
SECRET_EXTS = ('.pem', '.key', '.pfx', '.p12')


def sensitive(path):
    p = Path(path)
    return (p.name.startswith('.env') or p.suffix.lower() in SECRET_EXTS or
            p.name.lower() in SECRET_NAMES or
            any(x.lower() in SECRET_PARTS for x in p.parts))


def normalized(path):
    r"""Absolute, case-folded, extension-free path with the Windows \\?\ prefix removed."""
    if not path: return ''
    absolute = os.path.abspath(str(path))
    if os.name == 'nt':
        if absolute.startswith('\\\\?\\UNC\\'): absolute = '\\\\' + absolute[8:]
        elif absolute.startswith('\\\\?\\'): absolute = absolute[4:]
    return os.path.normcase(os.path.normpath(absolute))


def real(path):
    """Resolve symlinks/junctions, then normalise: the only form used for write decisions."""
    return normalized(os.path.realpath(str(path)))


def within(child, parent):
    child, parent = real(child), real(parent)
    return child == parent or child.startswith(parent + os.sep)


def is_link(path):
    p = Path(path)
    try:
        if p.is_symlink() or os.path.islink(p):
            return True
        return bool(os.name == 'nt' and hasattr(p, 'is_junction') and p.is_junction())
    except OSError:
        return False
