#!/usr/bin/env python3
"""
Build standalone native executables for C64U Studio across Windows, Linux, and macOS:
  - Windows: dist/C64U-Studio/C64U-Studio.exe       (+ C64U-Studio-Setup.exe)
  - Linux:   dist/linux/C64U-Studio/C64U-Studio     (+ C64U-Studio-Setup & .desktop)
  - macOS:   dist/macos/C64U-Studio.app             (+ C64U-Studio-Setup)

Bundles ModernTtk, bundled PetMe64.ttf & icons, USER_MANUAL.md + screenshots/manual/,
tools/, and examples/ so the built app runs standalone on the target OS.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
ASSETS_DIR = REPO_ROOT / "src" / "c64u_studio" / "assets"
ICONS_DIR = REPO_ROOT / "icons"
SCREENSHOTS_MANUAL_DIR = REPO_ROOT / "screenshots" / "manual"
USER_MANUAL_FILE = REPO_ROOT / "USER_MANUAL.md"
VERSION_FILE = REPO_ROOT / "VERSION"
VENDOR_MODERNTTK_DIR = REPO_ROOT / "src" / "c64u_studio" / "_vendor" / "modernttk"
VENDOR_MODERNTTK_ATLAS = VENDOR_MODERNTTK_DIR / "_icon_atlas.bin"
VENDOR_MODERNTTK_LICENSE = VENDOR_MODERNTTK_DIR / "LICENSE"
SIBLING_MODERNTTK = REPO_ROOT.parent / "ModernTtk"

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")

PLATFORM_TAG = "windows" if IS_WIN else ("macos" if IS_MAC else "linux")
DEFAULT_DIST_ROOT = REPO_ROOT / "dist" if IS_WIN else REPO_ROOT / "dist" / PLATFORM_TAG
WORK_ROOT = REPO_ROOT / "build" / f"pyinstaller_{PLATFORM_TAG}"

STUDIO_ICO = (
    ICONS_DIR / "C64U Studio.ico"
    if (ICONS_DIR / "C64U Studio.ico").is_file()
    else (ICONS_DIR / "c64_studio.ico" if (ICONS_DIR / "c64_studio.ico").is_file() else ASSETS_DIR / "app_icon.ico")
)
SETUP_ICO = (
    ICONS_DIR / "C64U_Studio_Setup.ico"
    if (ICONS_DIR / "C64U_Studio_Setup.ico").is_file()
    else (
        ICONS_DIR / "c64_studio_setup.ico"
        if (ICONS_DIR / "c64_studio_setup.ico").is_file()
        else (ASSETS_DIR / "setup_icon.ico" if (ASSETS_DIR / "setup_icon.ico").is_file() else STUDIO_ICO)
    )
)
STUDIO_ICNS = (
    ICONS_DIR / "C64U Studio.icns"
    if (ICONS_DIR / "C64U Studio.icns").is_file()
    else ICONS_DIR / "c64u_studio.icns"
)
SETUP_ICNS = (
    ICONS_DIR / "C64U_Studio_Setup.icns"
    if (ICONS_DIR / "C64U_Studio_Setup.icns").is_file()
    else STUDIO_ICNS
)

HIDDEN_IMPORTS = [
    "PIL.Image",
    "PIL.ImageTk",
    "PIL._tkinter_finder",
    "PIL._imagingtk",
    "PIL.ImageDraw",
    "PIL.ImageEnhance",
    "PIL.ImageFont",
    "PIL.ImageFilter",
    "PIL.ImageGrab",
    "PIL.ImageOps",
    "PIL.ImageChops",
    "httpx",
    "pydantic",
    "c64u_studio._vendor.modernttk",
    "runpy",
    "http.server",
    "socketserver",
    "webbrowser",
    "wave",
    "xml.etree.ElementTree",
    "urllib.request",
    "urllib.error",
    "zipfile",
    "tarfile",
    "ftplib",
]


def _copy_tree_filtered(src: Path, dst: Path, extra_ignore: tuple[str, ...] = ()) -> None:
    if not src.is_dir():
        return
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache", *extra_ignore),
    )


def _run(cmd: list[str]) -> None:
    print(f"> {' '.join(cmd)}")
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)


def build_studio(py_exe: str, dist_root: Path) -> None:
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    dist_root.mkdir(parents=True, exist_ok=True)
    entry = WORK_ROOT / "c64_studio_entry.py"
    entry.write_text(
        "import sys\n"
        "# Intercept Python 3.14+/3.15 multiprocessing helper subprocesses (e.g. '-B -S -I -c ...')\n"
        "# BEFORE importing c64u_studio/Tk to prevent recursive fork-bomb / OOM on Linux.\n"
        "if '-c' in sys.argv[1:]:\n"
        "    _ci = sys.argv.index('-c', 1)\n"
        "    if _ci + 1 < len(sys.argv):\n"
        "        _cmd = sys.argv[_ci + 1]\n"
        "        if _cmd.startswith((\n"
        "            'from multiprocessing.resource_tracker import main',\n"
        "            'from multiprocessing.forkserver import main',\n"
        "            'import sys; from multiprocessing.forkserver import main',\n"
        "        )):\n"
        "            exec(_cmd)\n"
        "            raise SystemExit(0)\n"
        "import multiprocessing\n"
        "multiprocessing.freeze_support()\n"
        "from c64u_studio.c64_studio import main\n"
        "if __name__ == '__main__':\n"
        "    main()\n",
        encoding="utf-8",
    )

    sep = ";" if os.name == "nt" else ":"
    cmd = [
        py_exe,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        "C64U-Studio",
        "--contents-directory",
        "_internal",
        "--distpath",
        str(dist_root),
        "--workpath",
        str(WORK_ROOT / "studio_work"),
        "--specpath",
        str(WORK_ROOT),
        "--paths",
        str(REPO_ROOT / "src"),
        "--collect-submodules",
        "c64u_studio",
        "--collect-submodules",
        "c64u_studio._vendor.modernttk",
        "--collect-submodules",
        "pyftpdlib",
        "--add-data",
        f"{ASSETS_DIR}{sep}c64u_studio/assets",
    ]
    if VENDOR_MODERNTTK_ATLAS.is_file():
        cmd.extend(["--add-data", f"{VENDOR_MODERNTTK_ATLAS}{sep}c64u_studio/_vendor/modernttk"])
    if VENDOR_MODERNTTK_LICENSE.is_file():
        cmd.extend(["--add-data", f"{VENDOR_MODERNTTK_LICENSE}{sep}c64u_studio/_vendor/modernttk"])
    if SIBLING_MODERNTTK.is_dir():
        cmd.extend(["--paths", str(SIBLING_MODERNTTK), "--collect-all", "modernttk"])
    if USER_MANUAL_FILE.is_file():
        cmd.extend(["--add-data", f"{USER_MANUAL_FILE}{sep}."])
    if VERSION_FILE.is_file():
        cmd.extend(["--add-data", f"{VERSION_FILE}{sep}."])
    if SCREENSHOTS_MANUAL_DIR.is_dir():
        cmd.extend(["--add-data", f"{SCREENSHOTS_MANUAL_DIR}{sep}screenshots/manual"])

    if IS_WIN and STUDIO_ICO.is_file():
        cmd.extend(["--icon", str(STUDIO_ICO)])
    elif IS_MAC and STUDIO_ICNS.is_file():
        cmd.extend(["--icon", str(STUDIO_ICNS)])

    for mod in HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", mod])
    cmd.append(str(entry))

    _run(cmd)

    # Sanity-verify that the vendored ModernTtk icon atlas was bundled into the output
    if IS_MAC:
        atlas_out = dist_root / "C64U-Studio.app" / "Contents" / "Frameworks" / "c64u_studio" / "_vendor" / "modernttk" / "_icon_atlas.bin"
    else:
        atlas_out = dist_root / "C64U-Studio" / "_internal" / "c64u_studio" / "_vendor" / "modernttk" / "_icon_atlas.bin"
    if not atlas_out.is_file():
        raise RuntimeError(f"Post-build check failed: bundled ModernTtk icon atlas missing at {atlas_out}")


def build_setup(py_exe: str, app_dist_dir: Path) -> None:
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    app_dist_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        py_exe,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name",
        "C64U-Studio-Setup",
        "--distpath",
        str(app_dist_dir),
        "--workpath",
        str(WORK_ROOT / "setup_work"),
        "--specpath",
        str(WORK_ROOT),
    ]
    if IS_WIN and SETUP_ICO.is_file():
        cmd.extend(["--icon", str(SETUP_ICO)])
    elif IS_MAC and SETUP_ICNS.is_file():
        cmd.extend(["--icon", str(SETUP_ICNS)])
    cmd.append(str(REPO_ROOT / "setup_studio.py"))

    _run(cmd)


def build_installer(py_exe: str, dist_root: Path) -> None:
    """Compile the zero-dependency standalone C64U-Studio-Installer single-file GUI+CLI binary."""
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    dist_root.mkdir(parents=True, exist_ok=True)
    sep = ";" if os.name == "nt" else ":"
    cmd = [
        py_exe,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "C64U-Studio-Installer",
        "--distpath",
        str(dist_root),
        "--workpath",
        str(WORK_ROOT / "installer_work"),
        "--specpath",
        str(WORK_ROOT),
        "--hidden-import",
        "tkinter",
        "--hidden-import",
        "tkinter.ttk",
        "--hidden-import",
        "tkinter.filedialog",
        "--hidden-import",
        "tkinter.messagebox",
    ]
    for icon_asset in ("setup_icon.ico", "setup_icon.png", "setup_icon_48.png", "app_icon_master.png"):
        p = ASSETS_DIR / icon_asset
        if p.is_file():
            cmd.extend(["--add-data", f"{p}{sep}assets"])
    if IS_WIN and SETUP_ICO.is_file():
        cmd.extend(["--icon", str(SETUP_ICO)])
    elif IS_MAC and SETUP_ICNS.is_file():
        cmd.extend(["--icon", str(SETUP_ICNS)])
    cmd.append(str(REPO_ROOT / "install_c64u_studio.py"))

    _run(cmd)


def _write_linux_desktop_entry(app_dist_dir: Path) -> None:
    desktop_file = app_dist_dir / "C64U-Studio.desktop"
    desktop_text = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=C64U Studio\n"
        "Comment=Commodore 64 Ultimate Multi-Language IDE, Sprite Studio & AI Bridge\n"
        f"Exec={app_dist_dir / 'C64U-Studio'}\n"
        f"Icon={app_dist_dir / 'icons' / 'app_icon_master.png'}\n"
        "Terminal=false\n"
        "Categories=Development;IDE;\n"
        "StartupWMClass=C64U-Studio\n"
    )
    desktop_file.write_text(desktop_text, encoding="utf-8", newline="\n")
    try:
        desktop_file.chmod(desktop_file.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def copy_runtime_folders(app_dist_dir: Path) -> None:
    print(f"> Copying tools/, examples/, icons/, and USER_MANUAL.md into {app_dist_dir}...")
    _copy_tree_filtered(REPO_ROOT / "tools", app_dist_dir / "tools")
    _copy_tree_filtered(REPO_ROOT / "examples", app_dist_dir / "examples")
    _copy_tree_filtered(ICONS_DIR, app_dist_dir / "icons", extra_ignore=("*.svg",))
    for asset_name in ("app_icon_master.png", "setup_icon.png"):
        src_asset = ASSETS_DIR / asset_name
        if src_asset.is_file():
            (app_dist_dir / "icons").mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_asset, app_dist_dir / "icons" / asset_name)
    if USER_MANUAL_FILE.is_file():
        shutil.copy2(USER_MANUAL_FILE, app_dist_dir / "USER_MANUAL.md")
    if VERSION_FILE.is_file():
        shutil.copy2(VERSION_FILE, app_dist_dir / "VERSION")
    if SCREENSHOTS_MANUAL_DIR.is_dir():
        _copy_tree_filtered(SCREENSHOTS_MANUAL_DIR, app_dist_dir / "screenshots" / "manual")
    if IS_LINUX:
        _write_linux_desktop_entry(app_dist_dir)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build C64U Studio and Setup executables for Windows, Linux, or macOS")
    ap.add_argument("--skip-studio", action="store_true", help="Skip building C64U-Studio executable")
    ap.add_argument("--skip-setup", action="store_true", help="Skip building C64U-Studio-Setup executable")
    ap.add_argument("--skip-installer", action="store_true", help="Skip building standalone C64U-Studio-Installer executable")
    ap.add_argument(
        "--dist-dir",
        type=Path,
        default=DEFAULT_DIST_ROOT,
        help=f"Output distribution root directory (default: {DEFAULT_DIST_ROOT})",
    )
    args = ap.parse_args()

    dist_root = args.dist_dir.resolve()
    app_dist_dir = dist_root / "C64U-Studio"

    py_exe = sys.executable
    if not args.skip_studio:
        build_studio(py_exe, dist_root)
    if not args.skip_setup:
        build_setup(py_exe, app_dist_dir)
    if not args.skip_installer:
        build_installer(py_exe, dist_root)
    copy_runtime_folders(app_dist_dir)

    exe_suffix = ".exe" if IS_WIN else ""
    print(f"\nBuild complete ({PLATFORM_TAG}):")
    if IS_MAC:
        print(f"  IDE:       {dist_root / 'C64U-Studio.app'}")
    else:
        print(f"  IDE:       {app_dist_dir / ('C64U-Studio' + exe_suffix)}")
    print(f"  Setup:     {app_dist_dir / ('C64U-Studio-Setup' + exe_suffix)}")
    if not args.skip_installer:
        print(f"  Installer: {dist_root / ('C64U-Studio-Installer' + exe_suffix)}")


if __name__ == "__main__":
    main()
