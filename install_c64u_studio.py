#!/usr/bin/env python3
"""
C64U Studio — Standalone Cross-Platform Installer (Windows, Linux & macOS)

Zero third-party dependencies (100% Python standard library) — runs directly via
``python3 install_c64u_studio.py`` or compiled into a single-file native installer
binary (``C64U-Studio-Installer`` / ``C64U-Studio-Installer.exe``).

What this installer does:
  1. Detects OS, Linux distribution / package manager, and CPU architecture.
  2. Installs all platform prerequisites (Python/Tkinter, Git, Java JRE/OpenJDK,
     Wayland/X11 clipboard tools, fontconfig + DejaVu fonts, C++ build tools).
  3. Queries GitHub Releases for the latest C64U Studio release, verifies HTTPS
     and SHA-256, and installs either the prebuilt platform bundle OR a clean
     virtual-environment installation from the latest tagged release.
  4. Installs KickAssembler (KickAss.jar), Oscar64 (prebuilt or built natively
     from source on Linux/macOS), and registers the bundled PetMe64 C64 font.
  5. Creates native OS launchers (.desktop + ~/.local/bin on Linux, Start Menu /
     Desktop shortcuts on Windows, ~/Applications launcher on macOS).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

GITHUB_REPO = os.getenv("C64_STUDIO_GITHUB_REPO", "asteng88/c64u-studio")
GITHUB_LATEST_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_REPO_GIT_URL = f"https://github.com/{GITHUB_REPO}.git"
GITHUB_MAIN_ZIP_URL = f"https://github.com/{GITHUB_REPO}/archive/refs/heads/main.zip"
MODERNTTK_GITHUB_ZIP_URL = "https://github.com/asteng88/ModernTtk/archive/refs/heads/main.zip"
KICKASS_DOWNLOAD_URL = "http://theweb.dk/KickAssembler/KickAssembler.zip"
OSCAR64_RELEASES_API = "https://api.github.com/repos/drmortalwombat/oscar64/releases/latest"
OSCAR64_GIT_URL = "https://github.com/drmortalwombat/oscar64.git"


@dataclass(frozen=True)
class PlatformInfo:
    os_name: str  # "windows", "linux", "macos"
    arch: str  # "x64", "arm64"
    distro_id: str  # e.g. "fedora", "ubuntu", "debian", "arch", "opensuse", ""
    pkg_manager: str  # "dnf", "apt", "pacman", "zypper", "brew", "winget", ""


def detect_platform() -> PlatformInfo:
    """Detect host OS, CPU architecture, Linux distro ID, and system package manager."""
    sys_name = platform.system().lower()
    mach = platform.machine().lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else "x64"

    if sys_name == "windows":
        pkg = "winget" if shutil.which("winget") else ""
        return PlatformInfo(os_name="windows", arch=arch, distro_id="windows", pkg_manager=pkg)

    if sys_name == "darwin":
        pkg = "brew" if shutil.which("brew") else ""
        return PlatformInfo(os_name="macos", arch=arch, distro_id="macos", pkg_manager=pkg)

    # Linux
    distro_id = ""
    os_release = Path("/etc/os-release")
    if os_release.is_file():
        try:
            for line in os_release.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("ID="):
                    distro_id = line.split("=", 1)[1].strip().strip('"').lower()
                    break
        except OSError:
            pass

    pkg = ""
    for candidate, name in (
        ("dnf", "dnf"),
        ("apt-get", "apt"),
        ("pacman", "pacman"),
        ("zypper", "zypper"),
    ):
        if shutil.which(candidate):
            pkg = name
            break
    return PlatformInfo(os_name="linux", arch=arch, distro_id=distro_id, pkg_manager=pkg)


def default_install_dir(plat: PlatformInfo) -> Path:
    """Return the clean user-writable default installation folder for the host OS."""
    if plat.os_name == "windows":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "C64U-Studio"
    return Path.home() / "C64U-Studio"


def prerequisite_commands(plat: PlatformInfo) -> List[List[str]]:
    """
    Return the ordered OS package-manager command(s) needed to install all C64U Studio
    prerequisites on ``plat``.
    """
    if plat.os_name == "linux":
        if plat.pkg_manager == "dnf":
            return [
                [
                    "sudo",
                    "dnf",
                    "install",
                    "-y",
                    "--skip-unavailable",
                    "python3",
                    "python3-tkinter",
                    "python3-devel",
                    "python3-pip",
                    "git",
                    "java-latest-openjdk-headless",
                    "java-21-openjdk-headless",
                    "wl-clipboard",
                    "xclip",
                    "fontconfig",
                    "dejavu-sans-fonts",
                    "dejavu-sans-mono-fonts",
                    "gcc-c++",
                    "make",
                    "binutils",
                ]
            ]
        if plat.pkg_manager == "apt":
            return [
                ["sudo", "apt-get", "update"],
                [
                    "sudo",
                    "apt-get",
                    "install",
                    "-y",
                    "python3",
                    "python3-tk",
                    "python3-venv",
                    "python3-pip",
                    "git",
                    "default-jre-headless",
                    "wl-clipboard",
                    "xclip",
                    "fontconfig",
                    "fonts-dejavu-core",
                    "g++",
                    "make",
                    "binutils",
                ],
            ]
        if plat.pkg_manager == "pacman":
            return [
                [
                    "sudo",
                    "pacman",
                    "-S",
                    "--needed",
                    "--noconfirm",
                    "python",
                    "tk",
                    "git",
                    "jre-openjdk-headless",
                    "wl-clipboard",
                    "xclip",
                    "fontconfig",
                    "ttf-dejavu",
                    "gcc",
                    "make",
                    "binutils",
                ]
            ]
        if plat.pkg_manager == "zypper":
            return [
                [
                    "sudo",
                    "zypper",
                    "install",
                    "-y",
                    "python3",
                    "python3-tk",
                    "git",
                    "java-21-openjdk-headless",
                    "wl-clipboard",
                    "xclip",
                    "fontconfig",
                    "dejavu-fonts",
                    "gcc-c++",
                    "make",
                    "binutils",
                ]
            ]
        return []

    if plat.os_name == "macos":
        if plat.pkg_manager == "brew":
            return [["brew", "install", "python@3.13", "python-tk@3.13", "git", "openjdk"]]
        return []

    if plat.os_name == "windows":
        cmds: List[List[str]] = []
        if plat.pkg_manager == "winget":
            if not shutil.which("git"):
                cmds.append(
                    [
                        "winget",
                        "install",
                        "--id",
                        "Git.Git",
                        "-e",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                    ]
                )
            if not shutil.which("java"):
                cmds.append(
                    [
                        "winget",
                        "install",
                        "--id",
                        "EclipseAdoptium.Temurin.17.JRE",
                        "-e",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                    ]
                )
            if not shutil.which("python"):
                cmds.append(
                    [
                        "winget",
                        "install",
                        "--id",
                        "Python.Python.3.13",
                        "-e",
                        "--accept-package-agreements",
                        "--accept-source-agreements",
                    ]
                )
        return cmds

    return []


def _is_https_url(url: str) -> bool:
    u = (url or "").strip()
    if not u.startswith("https://"):
        return False
    host = u[len("https://") :].split("/", 1)[0]
    return bool(host) and not any(ch.isspace() for ch in host)


def select_release_asset(
    assets: Sequence[Dict[str, Any]],
    plat: PlatformInfo,
) -> Tuple[Optional[str], Optional[str], int, Optional[str]]:
    """Select the best GitHub release asset ``(name, url, size, sha256)`` for ``plat``."""

    def _extract(a: Dict[str, Any]) -> Tuple[str, Optional[str], int, Optional[str]]:
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "") or None
        size = int(a.get("size") or 0)
        sha: Optional[str] = None
        digest = str(a.get("digest") or "").strip()
        if digest.lower().startswith("sha256:"):
            hx = digest[7:].strip().lower()
            if len(hx) == 64 and all(c in "0123456789abcdef" for c in hx):
                sha = hx
        return (name, url, size, sha)

    def _not_installer(low: str) -> bool:
        return "setup" not in low and "installer" not in low

    def _is_studio(low: str) -> bool:
        return "c64u" in low or "c64-studio" in low or "c64_studio" in low

    if plat.os_name == "windows":
        preds = (
            lambda l: _is_studio(l) and _not_installer(l) and "win" in l and l.endswith(".zip"),
            lambda l: _is_studio(l) and _not_installer(l) and l.endswith(".exe"),
            lambda l: _is_studio(l) and _not_installer(l) and l.endswith(".zip") and not any(k in l for k in ("linux", "mac", "darwin", "osx")),
        )
    elif plat.os_name == "linux":
        preds = (
            lambda l: _is_studio(l) and _not_installer(l) and ("linux" in l or "fedora" in l) and l.endswith((".tar.gz", ".tgz", ".zip")),
            lambda l: _is_studio(l) and _not_installer(l) and l.endswith(".appimage"),
            lambda l: _not_installer(l) and "linux" in l and l.endswith((".tar.gz", ".tgz", ".zip")),
        )
    else:  # macos
        preds = (
            lambda l: _is_studio(l) and _not_installer(l) and any(k in l for k in ("mac", "darwin", "osx")) and l.endswith((".zip", ".tar.gz", ".tgz", ".dmg")),
            lambda l: _not_installer(l) and any(k in l for k in ("mac", "darwin", "osx")) and l.endswith((".zip", ".tar.gz", ".tgz", ".dmg")),
        )

    for pred in preds:
        for asset in assets:
            low = str(asset.get("name") or "").lower()
            if pred(low):
                return _extract(asset)
    return (None, None, 0, None)


def fetch_latest_release(repo: str = GITHUB_REPO, timeout: float = 15.0) -> Optional[Dict[str, Any]]:
    """Fetch latest GitHub release metadata JSON, returning None if no releases exist."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "C64U-Studio-Installer/1.0",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def download_verified(
    url: str,
    dest: Path,
    *,
    expected_sha256: Optional[str] = None,
    allow_http: bool = False,
    timeout: float = 120.0,
) -> Path:
    """Download ``url`` to ``dest`` with live terminal progress and optional SHA-256 verification."""
    if not allow_http and not _is_https_url(url):
        raise ValueError(f"Refusing non-HTTPS download URL: {url}")

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp_download")
    req = urllib.request.Request(url, headers={"User-Agent": "C64U-Studio-Installer/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            cl = resp.headers.get("Content-Length")
            total = int(cl) if (cl and cl.isdigit()) else 0
            hasher = hashlib.sha256()
            done = 0
            with tmp.open("wb") as fh:
                while True:
                    chunk = resp.read(65_536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    hasher.update(chunk)
                    done += len(chunk)
                    if total > 0:
                        pct = int(done * 100 / total)
                        sys.stdout.write(f"\r  Downloading {dest.name}: {pct:3d}% ({done // 1024} / {total // 1024} KB)")
                    else:
                        sys.stdout.write(f"\r  Downloading {dest.name}: {done // 1024} KB")
                    sys.stdout.flush()
            sys.stdout.write("\n")

        if done == 0:
            raise RuntimeError("Downloaded file was empty.")
        if expected_sha256:
            actual = hasher.hexdigest().lower()
            if actual != expected_sha256.strip().lower():
                raise RuntimeError(f"SHA-256 verification failed for {dest.name}.")

        os.replace(tmp, dest)
        return dest
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def extract_archive_flattened(archive_path: Path, target_dir: Path) -> None:
    """Safely extract ``.zip`` or ``.tar.gz``/``.tgz`` into ``target_dir`` (flattening 1 top folder)."""
    target_dir.mkdir(parents=True, exist_ok=True)
    low = archive_path.name.lower()

    if low.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            names = [n for n in zf.namelist() if n and not n.startswith("__MACOSX")]
            top_dirs = {n.split("/", 1)[0] for n in names if "/" in n}
            strip = f"{next(iter(top_dirs))}/" if len(top_dirs) == 1 else ""
            for info in zf.infolist():
                rel = info.filename
                if rel.startswith("__MACOSX"):
                    continue
                if strip and rel.startswith(strip):
                    rel = rel[len(strip) :]
                if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                    continue
                dest = target_dir / rel
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(zf.read(info.filename))
                    mode = (info.external_attr >> 16) & 0o777
                    if mode and os.name != "nt":
                        try:
                            dest.chmod(mode)
                        except OSError:
                            pass
    elif low.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive_path, "r:*") as tf:
            members = tf.getmembers()
            top_dirs = {m.name.split("/", 1)[0] for m in members if m.name and not m.name.startswith(".")}
            strip = f"{next(iter(top_dirs))}/" if len(top_dirs) == 1 else ""
            for m in members:
                rel = m.name
                if strip and rel.startswith(strip):
                    rel = rel[len(strip) :]
                if not rel or rel in (".", "..") or rel.startswith("/") or ".." in Path(rel).parts:
                    continue
                dest = target_dir / rel
                if m.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                elif m.isfile():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    fobj = tf.extractfile(m)
                    if fobj is not None:
                        dest.write_bytes(fobj.read())
                        if m.mode and os.name != "nt":
                            try:
                                dest.chmod(m.mode & 0o777)
                            except OSError:
                                pass
    else:
        raise ValueError(f"Unsupported archive format: {archive_path.name}")


def _confirm(prompt: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    try:
        ans = input(f"{prompt} [Y/n]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return ans in ("", "y", "yes")


def install_prerequisites(plat: PlatformInfo, *, assume_yes: bool = False, dry_run: bool = False) -> None:
    print(f"\n[1/4] Checking & installing prerequisites for {plat.os_name} ({plat.distro_id or plat.arch})...")
    cmds = prerequisite_commands(plat)
    if not cmds:
        print("  All system prerequisites already look available (or no supported package manager found).")
        return

    for cmd in cmds:
        print(f"  Command: {' '.join(cmd)}")
    if dry_run:
        print("  (dry-run: skipped executing package manager)")
        return
    if not _confirm("  Install/verify these system prerequisites now?", assume_yes):
        print("  Skipped system prerequisite installation.")
        return

    for cmd in cmds:
        # Drop sudo if already root on POSIX
        run_cmd = cmd[1:] if (cmd and cmd[0] == "sudo" and hasattr(os, "geteuid") and os.geteuid() == 0) else cmd
        res = subprocess.run(run_cmd, check=False)
        if res.returncode != 0:
            print(f"  Warning: command returned exit code {res.returncode}; continuing...")


def install_c64u_studio(
    install_dir: Path,
    plat: PlatformInfo,
    *,
    from_source: bool = False,
    modernttk_source: Optional[str] = None,
    dry_run: bool = False,
) -> Path:
    """Download and install the latest C64U Studio release into ``install_dir``."""
    print(f"\n[2/4] Downloading & installing latest C64U Studio into {install_dir}...")
    if dry_run:
        print("  (dry-run: skipped download & extraction)")
        return install_dir

    release = None
    try:
        release = fetch_latest_release()
    except Exception as exc:
        print(f"  Note: Could not query GitHub Releases API ({exc}); falling back to source archive.")

    tag_ver = str(release.get("tag_name") or "main").lstrip("vV") if release else "main"
    assets = release.get("assets", []) if (release and isinstance(release.get("assets"), list)) else []
    asset_name, asset_url, _asset_size, asset_sha = (
        (None, None, 0, None) if from_source else select_release_asset(assets, plat)
    )

    with tempfile.TemporaryDirectory(prefix="c64u_installer_") as tmp_s:
        tmp = Path(tmp_s)

        if asset_url and asset_name:
            print(f"  Found prebuilt {plat.os_name} release v{tag_ver}: {asset_name}")
            dl_file = download_verified(asset_url, tmp / asset_name, expected_sha256=asset_sha)
            install_dir.mkdir(parents=True, exist_ok=True)
            low = asset_name.lower()
            if low.endswith((".zip", ".tar.gz", ".tgz")):
                extract_archive_flattened(dl_file, install_dir)
            else:
                target_bin = install_dir / asset_name
                shutil.copy2(dl_file, target_bin)
                if plat.os_name != "windows":
                    target_bin.chmod(target_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            (install_dir / "VERSION").write_text(f"{tag_ver}\n", encoding="utf-8")
            print(f"  Installed prebuilt C64U Studio v{tag_ver} to {install_dir}")
            return install_dir

        # Source release install (works across Windows, Linux, and macOS immediately!)
        src_url = (
            str(release.get("zipball_url") or "")
            if release and release.get("zipball_url")
            else GITHUB_MAIN_ZIP_URL
        )
        print(f"  Installing C64U Studio ({tag_ver}) from official GitHub source package...")
        zip_path = download_verified(src_url, tmp / f"c64u-studio-{tag_ver}.zip")
        extract_archive_flattened(zip_path, install_dir)

        # Create isolated virtual environment & install dependencies
        py_cmd = shutil.which("python3") or shutil.which("python") or sys.executable
        venv_dir = install_dir / ".venv"
        print(f"  Creating Python virtual environment at {venv_dir}...")
        subprocess.run([py_cmd, "-m", "venv", str(venv_dir)], check=True)
        venv_py = venv_dir / ("Scripts" if plat.os_name == "windows" else "bin") / ("python.exe" if plat.os_name == "windows" else "python")
        subprocess.run([str(venv_py), "-m", "pip", "install", "--upgrade", "pip", "hatchling"], check=True)
        subprocess.run(
            [str(venv_py), "-m", "pip", "install", "httpx>=0.24.0", "pillow>=10.0.0", "pydantic>=2.0.0", "pyftpdlib>=2.2.0"],
            check=True,
        )
        bundled_modernttk = install_dir / "src" / "c64u_studio" / "_vendor" / "modernttk" / "__init__.py"
        if modernttk_source:
            print(f"  Installing ModernTtk from custom source: {modernttk_source}...")
            subprocess.run([str(venv_py), "-m", "pip", "install", modernttk_source], check=False)
        elif bundled_modernttk.is_file():
            print("  Using bundled ModernTtk UI library (included with C64U Studio).")
        else:
            print("  Installing ModernTtk UI library from GitHub...")
            mtk_res = subprocess.run(
                [str(venv_py), "-m", "pip", "install", MODERNTTK_GITHUB_ZIP_URL],
                check=False,
            )
            if mtk_res.returncode != 0:
                print("  Note: ModernTtk GitHub install did not complete; C64U Studio will fall back to Retro Mode.")
        subprocess.run([str(venv_py), "-m", "pip", "install", "--no-deps", "--no-build-isolation", str(install_dir)], check=True)

        launcher_sh = install_dir / "c64u-studio.sh"
        if launcher_sh.is_file() and plat.os_name != "windows":
            launcher_sh.chmod(launcher_sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        print(f"  Installed C64U Studio ({tag_ver}) into {install_dir}")
        return install_dir


def install_toolchains(install_dir: Path, plat: PlatformInfo, *, dry_run: bool = False) -> None:
    """Install KickAssembler, native Oscar64, and register bundled PetMe64.ttf font."""
    print("\n[3/4] Installing C64 toolchains (KickAssembler, Oscar64) & C64 font...")
    if dry_run:
        print("  (dry-run: skipped toolchain downloads)")
        return

    # 1. KickAssembler (cross-platform Java JAR)
    ka_dir = install_dir / "tools" / "kickassembler"
    ka_jar = ka_dir / "KickAss.jar"
    if ka_jar.is_file():
        print(f"  KickAssembler already present: {ka_jar}")
    else:
        try:
            with tempfile.TemporaryDirectory(prefix="c64u_ka_") as tmp_s:
                ka_zip = download_verified(KICKASS_DOWNLOAD_URL, Path(tmp_s) / "KickAssembler.zip", allow_http=True)
                extract_archive_flattened(ka_zip, ka_dir)
            if ka_jar.is_file():
                print(f"  Installed KickAssembler: {ka_jar}")
        except Exception as exc:
            print(f"  Warning: Could not download KickAssembler automatically ({exc}).")

    # 2. Oscar64 C Compiler (native per platform)
    osc_dir = install_dir / "tools" / "oscar64"
    osc_exe_name = "oscar64.exe" if plat.os_name == "windows" else "oscar64"
    osc_bin = osc_dir / "bin" / osc_exe_name
    if osc_bin.is_file():
        print(f"  Oscar64 already present: {osc_bin}")
    elif plat.os_name in ("linux", "macos") and shutil.which("git") and shutil.which("make") and (shutil.which("g++") or shutil.which("clang++")):
        try:
            with tempfile.TemporaryDirectory(prefix="c64u_oscar64_", ignore_cleanup_errors=True) as tmp_osc:
                build_src = Path(tmp_osc) / "oscar64"
                print(f"  Building native Oscar64 for {plat.os_name}...")
                subprocess.run(["git", "clone", "--depth", "1", OSCAR64_GIT_URL, str(build_src)], check=True)
                subprocess.run(["make", "-C", str(build_src / "make"), "-j"], check=True)
                built = next((p for p in build_src.rglob("oscar64") if p.is_file() and os.access(p, os.X_OK)), None)
                if built is None:
                    built = next((p for p in build_src.rglob("oscar64") if p.is_file()), None)
                if built is not None:
                    osc_bin.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(built, osc_bin)
                    osc_bin.chmod(osc_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                    if (build_src / "include").is_dir() and not (osc_dir / "include").is_dir():
                        shutil.copytree(build_src / "include", osc_dir / "include")
                    print(f"  Built native Oscar64: {osc_bin}")
        except Exception as exc:
            print(f"  Note: Native Oscar64 build skipped ({exc}). You can install it later via C64U-Studio-Setup.")

    # 3. Register bundled PetMe64.ttf font on Linux / macOS
    font_candidates = [
        install_dir / "src" / "c64u_studio" / "assets" / "fonts" / "PetMe64.ttf",
        install_dir / "_internal" / "c64u_studio" / "assets" / "fonts" / "PetMe64.ttf",
    ]
    font_src = next((p for p in font_candidates if p.is_file()), None)
    if font_src is not None:
        if plat.os_name == "linux":
            dst_dir = Path.home() / ".local" / "share" / "fonts" / "c64u-studio"
            dst_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(font_src, dst_dir / "PetMe64.ttf")
            if shutil.which("fc-cache"):
                subprocess.run(["fc-cache", "-f", str(dst_dir)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            print(f"  Installed PetMe64 font to {dst_dir}")
        elif plat.os_name == "macos":
            dst_dir = Path.home() / "Library" / "Fonts"
            dst_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(font_src, dst_dir / "PetMe64.ttf")
            print(f"  Installed PetMe64 font to {dst_dir}")


def create_os_shortcuts(install_dir: Path, plat: PlatformInfo, *, dry_run: bool = False) -> None:
    """Create native desktop menu entries and CLI launchers."""
    print("\n[4/4] Creating native OS launchers & shortcuts...")
    if dry_run:
        print("  (dry-run: skipped shortcut creation)")
        return

    if plat.os_name == "linux":
        exec_target = install_dir / "C64U-Studio"
        if not exec_target.is_file():
            exec_target = install_dir / "c64u-studio.sh"
        icon_path = install_dir / "icons" / "app_icon_master.png"
        if not icon_path.is_file():
            icon_path = install_dir / "src" / "c64u_studio" / "assets" / "app_icon_master.png"

        apps_dir = Path.home() / ".local" / "share" / "applications"
        apps_dir.mkdir(parents=True, exist_ok=True)
        desktop = apps_dir / "c64u-studio.desktop"
        desktop.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=C64U Studio\n"
            "Comment=Commodore 64 Ultimate Multi-Language IDE, Sprite Studio & AI Bridge\n"
            f"Exec=\"{exec_target}\"\n"
            f"Icon={icon_path}\n"
            "Terminal=false\n"
            "Categories=Development;IDE;\n"
            "StartupWMClass=C64U-Studio\n",
            encoding="utf-8",
            newline="\n",
        )
        desktop.chmod(0o755)

        local_bin = Path.home() / ".local" / "bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        link = local_bin / "c64u-studio"
        try:
            if link.exists() or link.is_symlink():
                link.unlink()
            link.symlink_to(exec_target)
        except OSError:
            pass
        print(f"  Created application menu shortcut: {desktop}")
        print(f"  Created terminal launcher:         {link}")
        return

    if plat.os_name == "macos":
        exec_target = install_dir / "C64U-Studio.app"
        if not exec_target.exists():
            exec_target = install_dir / "c64u-studio.sh"
        local_bin = Path.home() / ".local" / "bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        cmd_launcher = Path.home() / "Applications" / "C64U-Studio.command"
        cmd_launcher.parent.mkdir(parents=True, exist_ok=True)
        cmd_launcher.write_text(f"#!/usr/bin/env bash\nexec \"{exec_target}\" \"$@\"\n", encoding="utf-8", newline="\n")
        cmd_launcher.chmod(0o755)
        print(f"  Created macOS launcher: {cmd_launcher}")
        return

    if plat.os_name == "windows":
        target = install_dir / "C64U-Studio.exe"
        if not target.is_file():
            target = install_dir / "C64U-Studio.bat"
        ico = install_dir / "icons" / "c64_studio.ico"
        start_menu = Path(os.environ.get("APPDATA") or Path.home()) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "C64U Studio.lnk"
        try:
            ps = (
                f"$ws = New-Object -ComObject WScript.Shell; "
                f"$s = $ws.CreateShortcut('{start_menu}'); "
                f"$s.TargetPath = '{target}'; "
                f"$s.WorkingDirectory = '{install_dir}'; "
                + (f"$s.IconLocation = '{ico}'; " if ico.is_file() else "")
                + "$s.Save()"
            )
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
            print(f"  Created Windows Start Menu shortcut: {start_menu}")
        except Exception as exc:
            print(f"  Note: Could not create Start Menu shortcut ({exc}). Launch via {target}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="c64u-studio-installer",
        description="Standalone cross-platform installer for C64U Studio (Windows, Linux, macOS).",
    )
    ap.add_argument("--install-dir", type=Path, default=None, help="Destination installation folder")
    ap.add_argument("--yes", "-y", action="store_true", help="Non-interactive mode (accept all prompts)")
    ap.add_argument("--from-source", action="store_true", help="Install from latest GitHub source archive instead of prebuilt binary")
    ap.add_argument("--modernttk-source", default=None, help="Optional pip URL/path for ModernTtk wheel or git repo")
    ap.add_argument("--skip-prereqs", action="store_true", help="Skip OS package manager prerequisite checks")
    ap.add_argument("--skip-toolchains", action="store_true", help="Skip KickAssembler / Oscar64 installation")
    ap.add_argument("--skip-shortcuts", action="store_true", help="Skip desktop/Start Menu shortcut creation")
    ap.add_argument("--dry-run", action="store_true", help="Print planned actions without making changes")
    args = ap.parse_args(argv)

    plat = detect_platform()
    install_dir = (args.install_dir or default_install_dir(plat)).expanduser().resolve()

    print("========================================================================")
    print("  C64U STUDIO — STANDALONE CROSS-PLATFORM INSTALLER")
    print(f"  Platform: {plat.os_name} ({plat.arch})  |  Package Manager: {plat.pkg_manager or 'manual'}")
    print(f"  Install Folder: {install_dir}")
    print("========================================================================")

    if not args.skip_prereqs:
        install_prerequisites(plat, assume_yes=args.yes, dry_run=args.dry_run)

    install_c64u_studio(
        install_dir,
        plat,
        from_source=args.from_source,
        modernttk_source=args.modernttk_source,
        dry_run=args.dry_run,
    )

    if not args.skip_toolchains:
        install_toolchains(install_dir, plat, dry_run=args.dry_run)

    if not args.skip_shortcuts:
        create_os_shortcuts(install_dir, plat, dry_run=args.dry_run)

    print("\n========================================================================")
    print("  C64U Studio installation complete!")
    if plat.os_name == "windows":
        print(f"  Launch from Start Menu or: {install_dir / 'C64U-Studio.exe'} (or C64U-Studio.bat)")
    elif plat.os_name == "linux":
        print("  Launch from Applications Menu -> C64U Studio")
        print(f"  Or run from any terminal: c64u-studio  (installed in {install_dir})")
    else:
        print(f"  Launch from ~/Applications/C64U-Studio.command or: {install_dir / 'c64u-studio.sh'}")
    print("========================================================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
