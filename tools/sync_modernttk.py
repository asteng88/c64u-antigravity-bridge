#!/usr/bin/env python3
"""Sync the vendored copy of ModernTtk into ``src/c64u_studio/_vendor/modernttk``.

Run this script whenever ``../ModernTtk`` is updated so every C64U Studio
distribution (GitHub source archive, wheel, sdist, standalone installer, and
Windows/Linux/macOS PyInstaller bundles) ships the latest ModernTtk library
with zero external PyPI dependency.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC = REPO_ROOT.parent / "ModernTtk"
VENDOR_ROOT = REPO_ROOT / "src" / "c64u_studio" / "_vendor"
VENDOR_DST = VENDOR_ROOT / "modernttk"


def sync_modernttk(source_repo: Path) -> None:
    pkg_src = source_repo / "modernttk"
    if not (pkg_src / "__init__.py").is_file():
        raise FileNotFoundError(f"ModernTtk package not found at: {pkg_src}")

    VENDOR_ROOT.mkdir(parents=True, exist_ok=True)
    init_file = VENDOR_ROOT / "__init__.py"
    if not init_file.exists():
        init_file.write_text(
            '"""Vendored third-party libraries bundled with C64U Studio distributions."""\n',
            encoding="utf-8",
            newline="\n",
        )

    if VENDOR_DST.exists():
        shutil.rmtree(VENDOR_DST)

    shutil.copytree(
        pkg_src,
        VENDOR_DST,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache"),
    )

    license_src = source_repo / "LICENSE"
    if license_src.is_file():
        shutil.copy2(license_src, VENDOR_DST / "LICENSE")

    atlas = VENDOR_DST / "_icon_atlas.bin"
    if not atlas.is_file():
        raise RuntimeError(f"Expected ModernTtk icon atlas missing at {atlas}")

    py_count = sum(1 for _ in VENDOR_DST.rglob("*.py"))
    print(f"Synced ModernTtk ({py_count} Python files + {atlas.stat().st_size // 1024} KB icon atlas) -> {VENDOR_DST}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Sync ModernTtk into src/c64u_studio/_vendor/modernttk")
    ap.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SRC,
        help=f"Path to ModernTtk repository checkout (default: {DEFAULT_SRC})",
    )
    args = ap.parse_args()
    sync_modernttk(args.source.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
