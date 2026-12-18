"""Single-source application version loaded from the repository and packaged VERSION file."""
from __future__ import annotations

import sys
from pathlib import Path


def version_file() -> Path:
    """Locate VERSION in PyInstaller bundles, source checkouts, and installed wheels."""
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        p = Path(bundle_root) / "VERSION"
        if p.is_file():
            return p
    if getattr(sys, "frozen", False):
        exe_ver = Path(sys.executable).resolve().parent / "VERSION"
        if exe_ver.is_file():
            return exe_ver
    # Source checkout root: <repo>/VERSION
    repo_root = Path(__file__).resolve().parents[2] / "VERSION"
    if repo_root.is_file():
        return repo_root
    # Installed wheel fallback: c64u_studio/VERSION
    pkg_local = Path(__file__).resolve().parent / "VERSION"
    if pkg_local.is_file():
        return pkg_local
    return repo_root


def read_version(path: Path | None = None) -> str:
    """Read the semantic version string from the VERSION file."""
    target = path if path is not None else version_file()
    try:
        version = target.read_text(encoding="utf-8").strip()
        if version:
            return version
    except OSError:
        pass
    try:
        import importlib.metadata as _meta

        return _meta.version("c64u-studio")
    except Exception:
        return "0.0.0+unknown"


APP_VERSION: str = read_version()
