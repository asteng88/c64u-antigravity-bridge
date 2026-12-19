#!/usr/bin/env python3
"""
C64U Studio — Standalone Cross-Platform Installer (Windows, Linux & macOS)

Zero third-party dependencies (100% Python standard library + built-in Tkinter GUI) —
runs directly via ``python3 install_c64u_studio.py`` or compiled into a single-file
native installer binary (``C64U-Studio-Installer`` / ``C64U-Studio-Installer.exe``).

What this installer does:
  1. Launches a native cross-platform Tkinter GUI automatically on desktop sessions
     (with automatic fallback to interactive CLI on headless/SSH or ``--cli`` runs).
  2. Detects OS, Linux distribution / package manager, and CPU architecture.
  3. Safely handles existing installation directories and asks before overwriting
     existing files (with Overwrite / Overwrite All / Skip / Skip All / Cancel).
  4. Installs platform prerequisites (Python/Tkinter, Git, Java JRE/OpenJDK,
     Wayland/X11 clipboard tools, fontconfig + DejaVu fonts, C++ build tools).
  5. Queries GitHub Releases for the latest C64U Studio release, verifies HTTPS
     and SHA-256, and installs either the prebuilt platform bundle OR a clean
     virtual-environment installation from the latest tagged release.
  6. Installs KickAssembler (KickAss.jar), Oscar64 (prebuilt or built natively
     from source on Linux/macOS), and registers the bundled PetMe64 C64 font.
  7. Creates native OS launchers (.desktop + ~/.local/bin on Linux, Start Menu /
     Desktop shortcuts on Windows, ~/Applications launcher on macOS).
"""
from __future__ import annotations

import sys as _sys

# Intercept Python 3.14+/3.15 multiprocessing helper subprocesses BEFORE other imports
if "-c" in _sys.argv[1:]:
    _ci = _sys.argv.index("-c", 1)
    if _ci + 1 < len(_sys.argv) and _sys.argv[_ci + 1].startswith(
        (
            "from multiprocessing.resource_tracker import main",
            "from multiprocessing.forkserver import main",
            "import sys; from multiprocessing.forkserver import main",
        )
    ):
        exec(_sys.argv[_ci + 1])
        raise SystemExit(0)

import argparse
import hashlib
import json
import os
import platform

# In --windowed PyInstaller builds on Windows, sys.stdout/sys.stderr can be None;
# route them safely to os.devnull so logging/CLI helpers never raise AttributeError.
if _sys.stdout is None:
    _sys.stdout = open(os.devnull, "w", encoding="utf-8")
if _sys.stderr is None:
    _sys.stderr = open(os.devnull, "w", encoding="utf-8")
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

GITHUB_REPO = os.getenv("C64_STUDIO_GITHUB_REPO", "asteng88/c64u-studio")
GITHUB_LATEST_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_REPO_GIT_URL = f"https://github.com/{GITHUB_REPO}.git"
GITHUB_MAIN_ZIP_URL = f"https://github.com/{GITHUB_REPO}/archive/refs/heads/main.zip"
MODERNTTK_GITHUB_ZIP_URL = "https://github.com/asteng88/ModernTtk/archive/refs/heads/main.zip"
KICKASS_DOWNLOAD_URL = "http://theweb.dk/KickAssembler/KickAssembler.zip"
OSCAR64_RELEASES_API = "https://api.github.com/repos/drmortalwombat/oscar64/releases/latest"
OSCAR64_GIT_URL = "https://github.com/drmortalwombat/oscar64.git"


class InstallCancelled(Exception):
    """Raised when the user cancels installation or declines a required overwrite."""


@dataclass(frozen=True)
class PlatformInfo:
    os_name: str  # "windows", "linux", "macos"
    arch: str  # "x64", "arm64"
    distro_id: str  # e.g. "fedora", "ubuntu", "debian", "arch", "opensuse", ""
    pkg_manager: str  # "dnf", "apt", "pacman", "zypper", "brew", "winget", ""


@dataclass
class InstallContext:
    """Shared callbacks, overwrite policy, and cancellation state for CLI & GUI runs."""

    overwrite_mode: str = "ask"  # "ask", "overwrite_all", "skip_all"
    assume_yes: bool = False
    gui_mode: bool = False
    on_log: Callable[[str], None] = field(default=lambda msg: print(msg, flush=True))
    on_progress: Callable[[Optional[float], str], None] = field(default=lambda _pct, _msg: None)
    ask_confirm: Optional[Callable[[str, str], bool]] = None
    ask_overwrite_file: Optional[Callable[[Path, bool, str], str]] = None
    ask_existing_dir: Optional[Callable[[Path], str]] = None
    cancel_event: threading.Event = field(default_factory=threading.Event)

    def log(self, msg: str) -> None:
        self.on_log(msg)

    def progress(self, pct: Optional[float], msg: str) -> None:
        self.on_progress(pct, msg)

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise InstallCancelled("Installation cancelled by user.")

    def confirm(self, title: str, prompt: str) -> bool:
        self.check_cancelled()
        if self.assume_yes:
            return True
        if self.ask_confirm is not None:
            return bool(self.ask_confirm(title, prompt))
        return _confirm(prompt, self.assume_yes)

    def decide_existing_dir(self, target_dir: Path) -> None:
        """Ask how to handle a non-empty existing install folder before modifying files."""
        self.check_cancelled()
        if self.overwrite_mode in ("overwrite_all", "skip_all"):
            return
        if self.assume_yes:
            self.overwrite_mode = "overwrite_all"
            return

        if self.ask_existing_dir is not None:
            choice = self.ask_existing_dir(target_dir)
        else:
            choice = _cli_prompt_existing_dir(target_dir)

        if choice == "overwrite_all":
            self.overwrite_mode = "overwrite_all"
        elif choice == "skip_all":
            self.overwrite_mode = "skip_all"
        elif choice == "ask":
            self.overwrite_mode = "ask"
        else:
            raise InstallCancelled(f"Installation cancelled because directory already exists: {target_dir}")

    def decide_overwrite(self, path: Path, *, is_dir: bool = False, reason: str = "") -> bool:
        """Return True to overwrite ``path``, False to skip, or raise InstallCancelled."""
        self.check_cancelled()
        if self.overwrite_mode == "overwrite_all":
            return True
        if self.overwrite_mode == "skip_all":
            return False
        if self.assume_yes:
            return True

        if self.ask_overwrite_file is not None:
            choice = self.ask_overwrite_file(path, is_dir, reason)
        else:
            choice = _cli_prompt_overwrite(path, is_dir=is_dir, reason=reason)

        if choice == "overwrite":
            return True
        if choice == "overwrite_all":
            self.overwrite_mode = "overwrite_all"
            return True
        if choice == "skip":
            return False
        if choice == "skip_all":
            self.overwrite_mode = "skip_all"
            return False
        raise InstallCancelled(f"Installation cancelled by user at existing path: {path}")


def _cli_prompt_existing_dir(target_dir: Path) -> str:
    print(f"\n  Directory already exists and is not empty: {target_dir}")
    while True:
        try:
            ans = input("  Existing files: [O]verwrite all / [A]sk per file / [S]kip existing / [C]ancel [A]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "cancel"
        if ans in ("", "a", "ask"):
            return "ask"
        if ans in ("o", "overwrite", "all", "y", "yes"):
            return "overwrite_all"
        if ans in ("s", "skip", "n", "no"):
            return "skip_all"
        if ans in ("c", "cancel", "q", "quit"):
            return "cancel"


def _cli_prompt_overwrite(path: Path, *, is_dir: bool = False, reason: str = "") -> str:
    kind = "directory" if is_dir else "file"
    extra = f" ({reason})" if reason else ""
    while True:
        try:
            ans = input(
                f"  Overwrite existing {kind} '{path}'{extra}? [y]es / [a]ll / [n]o / [s]kip all / [c]ancel [n]: "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "cancel"
        if ans in ("y", "yes"):
            return "overwrite"
        if ans in ("a", "all"):
            return "overwrite_all"
        if ans in ("", "n", "no"):
            return "skip"
        if ans in ("s", "skip", "skip all"):
            return "skip_all"
        if ans in ("c", "cancel", "q", "quit"):
            return "cancel"


def _rmtree_onerror(func: Any, path: str, _exc_info: Any) -> None:
    """Clear read-only bits and retry removal so git/Windows read-only files never break cleanup."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass
    try:
        func(path)
    except OSError:
        pass


def _force_remove_path(path: Path) -> None:
    """Remove an existing file, symlink, or directory cleanly (even if read-only)."""
    if path.is_symlink() or path.is_file():
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path, onerror=_rmtree_onerror)
    elif path.exists():
        path.unlink(missing_ok=True)


def _dir_has_entries(path: Path) -> bool:
    if not path.is_dir():
        return False
    try:
        return next(path.iterdir(), None) is not None
    except OSError:
        return False


def ensure_directory(path: Path, ctx: Optional[InstallContext] = None) -> bool:
    """Create ``path`` safely, handling existing directories and file/directory collisions."""
    if path.is_dir() and not path.is_symlink():
        return True

    # Check if any ancestor or path itself is an existing non-directory file/symlink
    check_chain: List[Path] = []
    cur = path
    while cur != cur.parent:
        if cur.exists() or cur.is_symlink():
            if not (cur.is_dir() and not cur.is_symlink()):
                check_chain.append(cur)
            break
        cur = cur.parent

    for blocker in check_chain:
        if ctx is not None:
            if not ctx.decide_overwrite(
                blocker,
                is_dir=False,
                reason="a file exists where a directory must be created",
            ):
                return False
        _force_remove_path(blocker)

    try:
        path.mkdir(parents=True, exist_ok=True)
        return True
    except FileExistsError:
        if path.is_dir() and not path.is_symlink():
            return True
        if ctx is not None:
            if not ctx.decide_overwrite(
                path,
                is_dir=False,
                reason="a file exists where a directory must be created",
            ):
                return False
        _force_remove_path(path)
        path.mkdir(parents=True, exist_ok=True)
        return True


def safe_write_bytes(
    dest: Path,
    data: bytes,
    *,
    mode: int = 0,
    ctx: Optional[InstallContext] = None,
) -> bool:
    """Atomically write ``data`` to ``dest``, asking before overwriting existing files/dirs."""
    if not ensure_directory(dest.parent, ctx):
        return False

    exists = dest.exists() or dest.is_symlink()
    if exists:
        is_dir = dest.is_dir() and not dest.is_symlink()
        if ctx is not None:
            reason = "a directory exists at this file path" if is_dir else ""
            if not ctx.decide_overwrite(dest, is_dir=is_dir, reason=reason):
                return False
        if is_dir:
            _force_remove_path(dest)
        elif dest.is_symlink():
            dest.unlink(missing_ok=True)
        else:
            try:
                os.chmod(dest, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass

    tmp = dest.with_name(f".{dest.name}.c64u_tmp")
    try:
        tmp.write_bytes(data)
        if mode and os.name != "nt":
            try:
                tmp.chmod(mode)
            except OSError:
                pass
        os.replace(tmp, dest)
        return True
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def safe_copy_file(
    src: Path,
    dest: Path,
    *,
    executable: bool = False,
    ctx: Optional[InstallContext] = None,
) -> bool:
    """Copy ``src`` to ``dest`` safely, asking before overwriting existing files."""
    mode = 0
    if os.name != "nt":
        try:
            mode = src.stat().st_mode & 0o777
        except OSError:
            mode = 0o644
        if executable:
            mode |= stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    return safe_write_bytes(dest, src.read_bytes(), mode=mode, ctx=ctx)


def safe_copy_tree(src: Path, dest: Path, *, ctx: Optional[InstallContext] = None) -> None:
    """Copy directory tree ``src`` -> ``dest`` safely without FileExistsError on existing dirs."""
    if not src.is_dir():
        return
    if not ensure_directory(dest, ctx):
        return
    for item in sorted(src.rglob("*")):
        rel = item.relative_to(src)
        target = dest / rel
        if item.is_dir():
            ensure_directory(target, ctx)
        elif item.is_file():
            safe_copy_file(item, target, ctx=ctx)


def prepare_install_directory(install_dir: Path, ctx: InstallContext) -> Path:
    """Validate and prepare ``install_dir``, asking before overwriting existing contents."""
    ctx.check_cancelled()
    if install_dir.is_symlink() or (install_dir.exists() and not install_dir.is_dir()):
        if not ctx.decide_overwrite(
            install_dir,
            is_dir=False,
            reason="a file exists at the selected installation path",
        ):
            raise InstallCancelled(f"Cannot install into non-directory path: {install_dir}")
        _force_remove_path(install_dir)
    elif _dir_has_entries(install_dir):
        ctx.decide_existing_dir(install_dir)

    ensure_directory(install_dir, ctx)
    return install_dir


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
    ctx: Optional[InstallContext] = None,
) -> Path:
    """Download ``url`` to ``dest`` with live progress and optional SHA-256 verification."""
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
            last_pct = -1
            with tmp.open("wb") as fh:
                while True:
                    if ctx is not None:
                        ctx.check_cancelled()
                    chunk = resp.read(65_536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    hasher.update(chunk)
                    done += len(chunk)
                    if ctx is not None and ctx.gui_mode:
                        if total > 0:
                            pct = int(done * 100 / total)
                            if pct != last_pct:
                                last_pct = pct
                                ctx.progress(done / total, f"Downloading {dest.name}: {pct}% ({done // 1024} / {total // 1024} KB)")
                        else:
                            ctx.progress(None, f"Downloading {dest.name}: {done // 1024} KB")
                    else:
                        if total > 0:
                            pct = int(done * 100 / total)
                            sys.stdout.write(f"\r  Downloading {dest.name}: {pct:3d}% ({done // 1024} / {total // 1024} KB)")
                        else:
                            sys.stdout.write(f"\r  Downloading {dest.name}: {done // 1024} KB")
                        sys.stdout.flush()
            if ctx is not None and ctx.gui_mode:
                ctx.log(f"  Downloaded {dest.name} ({done // 1024} KB)")
            else:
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


def extract_archive_flattened(
    archive_path: Path,
    target_dir: Path,
    *,
    ctx: Optional[InstallContext] = None,
) -> None:
    """Safely extract ``.zip`` or ``.tar.gz``/``.tgz`` into ``target_dir`` (flattening 1 top folder).

    Handles existing directories gracefully without raising FileExistsError and consults
    ``ctx`` before overwriting any existing files or replacing conflicting file/directory entries.
    """
    if not ensure_directory(target_dir, ctx):
        return
    low = archive_path.name.lower()

    if low.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            names = [n for n in zf.namelist() if n and not n.startswith("__MACOSX")]
            top_dirs = {n.split("/", 1)[0] for n in names if "/" in n}
            top_dir = next(iter(top_dirs)) if len(top_dirs) == 1 else ""
            strip = f"{top_dir}/" if top_dir else ""
            infos = zf.infolist()
            total = max(len(infos), 1)
            for idx, info in enumerate(infos):
                if ctx is not None:
                    ctx.check_cancelled()
                    if ctx.gui_mode and idx % 25 == 0:
                        ctx.progress(idx / total, f"Extracting {archive_path.name} ({idx}/{total})...")
                rel = info.filename
                if rel.startswith("__MACOSX"):
                    continue
                if top_dir and rel.rstrip("/") == top_dir:
                    continue
                if strip and rel.startswith(strip):
                    rel = rel[len(strip) :]
                if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                    continue
                dest = target_dir / rel
                if info.is_dir():
                    ensure_directory(dest, ctx)
                else:
                    mode = (info.external_attr >> 16) & 0o777
                    safe_write_bytes(dest, zf.read(info.filename), mode=mode, ctx=ctx)
    elif low.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive_path, "r:*") as tf:
            members = tf.getmembers()
            top_dirs = {m.name.split("/", 1)[0] for m in members if m.name and not m.name.startswith(".")}
            top_dir = next(iter(top_dirs)) if len(top_dirs) == 1 else ""
            strip = f"{top_dir}/" if top_dir else ""
            total = max(len(members), 1)
            for idx, m in enumerate(members):
                if ctx is not None:
                    ctx.check_cancelled()
                    if ctx.gui_mode and idx % 25 == 0:
                        ctx.progress(idx / total, f"Extracting {archive_path.name} ({idx}/{total})...")
                rel = m.name
                if top_dir and rel.rstrip("/") == top_dir:
                    continue
                if strip and rel.startswith(strip):
                    rel = rel[len(strip) :]
                if not rel or rel in (".", "..") or rel.startswith("/") or ".." in Path(rel).parts:
                    continue
                dest = target_dir / rel
                if m.isdir():
                    ensure_directory(dest, ctx)
                elif m.isfile():
                    fobj = tf.extractfile(m)
                    if fobj is not None:
                        safe_write_bytes(dest, fobj.read(), mode=(m.mode & 0o777) if m.mode else 0, ctx=ctx)
                elif m.issym():
                    link_target = m.linkname
                    if not link_target or link_target.startswith("/"):
                        continue
                    try:
                        resolved_target = (dest.parent / link_target).resolve()
                        resolved_root = target_dir.resolve()
                        if resolved_root not in resolved_target.parents and resolved_target != resolved_root:
                            continue
                    except OSError:
                        continue
                    if not ensure_directory(dest.parent, ctx):
                        continue
                    if dest.exists() or dest.is_symlink():
                        if ctx is not None and not ctx.decide_overwrite(
                            dest, is_dir=dest.is_dir() and not dest.is_symlink()
                        ):
                            continue
                        _force_remove_path(dest)
                    try:
                        dest.symlink_to(link_target)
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


def _run_command_logged(
    cmd: Sequence[str],
    ctx: Optional[InstallContext],
    *,
    check: bool = False,
    elevate_gui: bool = False,
) -> int:
    """Execute ``cmd`` cleanly, streaming output to the GUI log when in GUI mode."""
    run_cmd = [str(c) for c in cmd]
    if run_cmd and run_cmd[0] == "sudo":
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            run_cmd = run_cmd[1:]
        elif elevate_gui and ctx is not None and ctx.gui_mode and shutil.which("pkexec"):
            # Use Polkit graphical auth dialog on Linux desktops so sudo never hangs without a TTY
            run_cmd = ["pkexec"] + run_cmd[1:]

    if ctx is None or not ctx.gui_mode:
        res = subprocess.run(run_cmd, check=check)
        return int(res.returncode)

    ctx.check_cancelled()
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(
        run_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            if ctx.cancel_event.is_set():
                proc.terminate()
                raise InstallCancelled("Installation cancelled by user.")
            stripped = line.rstrip("\r\n")
            if stripped:
                ctx.log(f"    {stripped}")
    finally:
        proc.wait()

    if check and proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, run_cmd)
    return int(proc.returncode)


def install_prerequisites(
    plat: PlatformInfo,
    *,
    assume_yes: bool = False,
    dry_run: bool = False,
    ctx: Optional[InstallContext] = None,
) -> None:
    log = ctx.log if ctx is not None else print
    log(f"\n[1/4] Checking & installing prerequisites for {plat.os_name} ({plat.distro_id or plat.arch})...")
    if ctx is not None:
        ctx.progress(None, "Step 1/4: Checking system prerequisites...")
    cmds = prerequisite_commands(plat)
    if not cmds:
        log("  All system prerequisites already look available (or no supported package manager found).")
        return

    for cmd in cmds:
        log(f"  Command: {' '.join(cmd)}")
    if dry_run:
        log("  (dry-run: skipped executing package manager)")
        return
    confirmed = (
        ctx.confirm("Install System Prerequisites", "Install/verify the required system prerequisites now?")
        if ctx is not None
        else _confirm("  Install/verify these system prerequisites now?", assume_yes)
    )
    if not confirmed:
        log("  Skipped system prerequisite installation.")
        return

    for cmd in cmds:
        if ctx is not None:
            ctx.progress(None, f"Step 1/4: Running {cmd[0]}...")
        rc = _run_command_logged(cmd, ctx, check=False, elevate_gui=True)
        if rc != 0:
            log(f"  Warning: command returned exit code {rc}; continuing...")


def install_c64u_studio(
    install_dir: Path,
    plat: PlatformInfo,
    *,
    from_source: bool = False,
    modernttk_source: Optional[str] = None,
    dry_run: bool = False,
    ctx: Optional[InstallContext] = None,
) -> Path:
    """Download and install the latest C64U Studio release into ``install_dir``."""
    log = ctx.log if ctx is not None else print
    log(f"\n[2/4] Downloading & installing latest C64U Studio into {install_dir}...")
    if dry_run:
        log("  (dry-run: skipped download & extraction)")
        return install_dir

    if ctx is not None:
        prepare_install_directory(install_dir, ctx)
        ctx.progress(None, "Step 2/4: Checking latest GitHub release...")
    else:
        ensure_directory(install_dir)

    release = None
    try:
        release = fetch_latest_release()
    except Exception as exc:
        log(f"  Note: Could not query GitHub Releases API ({exc}); falling back to source archive.")

    tag_ver = str(release.get("tag_name") or "main").lstrip("vV") if release else "main"
    assets = release.get("assets", []) if (release and isinstance(release.get("assets"), list)) else []
    asset_name, asset_url, _asset_size, asset_sha = (
        (None, None, 0, None) if from_source else select_release_asset(assets, plat)
    )

    with tempfile.TemporaryDirectory(prefix="c64u_installer_", ignore_cleanup_errors=True) as tmp_s:
        tmp = Path(tmp_s)

        if asset_url and asset_name:
            log(f"  Found prebuilt {plat.os_name} release v{tag_ver}: {asset_name}")
            dl_file = download_verified(asset_url, tmp / asset_name, expected_sha256=asset_sha, ctx=ctx)
            ensure_directory(install_dir, ctx)
            low = asset_name.lower()
            if low.endswith((".zip", ".tar.gz", ".tgz")):
                log(f"  Extracting {asset_name} into {install_dir}...")
                extract_archive_flattened(dl_file, install_dir, ctx=ctx)
            else:
                target_bin = install_dir / asset_name
                safe_copy_file(dl_file, target_bin, executable=(plat.os_name != "windows"), ctx=ctx)
            safe_write_bytes(install_dir / "VERSION", f"{tag_ver}\n".encode("utf-8"), ctx=ctx)
            log(f"  Installed prebuilt C64U Studio v{tag_ver} to {install_dir}")
            return install_dir

        # Source release install (works across Windows, Linux, and macOS immediately!)
        src_url = (
            str(release.get("zipball_url") or "")
            if release and release.get("zipball_url")
            else GITHUB_MAIN_ZIP_URL
        )
        log(f"  Installing C64U Studio ({tag_ver}) from official GitHub source package...")
        zip_path = download_verified(src_url, tmp / f"c64u-studio-{tag_ver}.zip", ctx=ctx)
        extract_archive_flattened(zip_path, install_dir, ctx=ctx)

        # Create isolated virtual environment & install dependencies
        py_cmd = shutil.which("python3") or shutil.which("python") or sys.executable
        venv_dir = install_dir / ".venv"
        log(f"  Creating Python virtual environment at {venv_dir}...")
        if ctx is not None:
            ctx.progress(None, "Step 2/4: Creating Python virtual environment...")
        if venv_dir.exists() and not venv_dir.is_dir():
            if ctx is None or ctx.decide_overwrite(venv_dir, is_dir=False, reason="a file exists at .venv"):
                _force_remove_path(venv_dir)
        _run_command_logged([py_cmd, "-m", "venv", str(venv_dir)], ctx, check=True)
        venv_py = (
            venv_dir
            / ("Scripts" if plat.os_name == "windows" else "bin")
            / ("python.exe" if plat.os_name == "windows" else "python")
        )
        if ctx is not None:
            ctx.progress(None, "Step 2/4: Installing Python dependencies...")
        _run_command_logged([str(venv_py), "-m", "pip", "install", "--upgrade", "pip", "hatchling"], ctx, check=True)
        _run_command_logged(
            [str(venv_py), "-m", "pip", "install", "httpx>=0.24.0", "pillow>=10.0.0", "pydantic>=2.0.0", "pyftpdlib>=2.2.0"],
            ctx,
            check=True,
        )
        bundled_modernttk = install_dir / "src" / "c64u_studio" / "_vendor" / "modernttk" / "__init__.py"
        if modernttk_source:
            log(f"  Installing ModernTtk from custom source: {modernttk_source}...")
            _run_command_logged([str(venv_py), "-m", "pip", "install", modernttk_source], ctx, check=False)
        elif bundled_modernttk.is_file():
            log("  Using bundled ModernTtk UI library (included with C64U Studio).")
        else:
            log("  Installing ModernTtk UI library from GitHub...")
            mtk_rc = _run_command_logged([str(venv_py), "-m", "pip", "install", MODERNTTK_GITHUB_ZIP_URL], ctx, check=False)
            if mtk_rc != 0:
                log("  Note: ModernTtk GitHub install did not complete; C64U Studio will fall back to Retro Mode.")
        _run_command_logged(
            [str(venv_py), "-m", "pip", "install", "--no-deps", "--no-build-isolation", str(install_dir)],
            ctx,
            check=True,
        )

        launcher_sh = install_dir / "c64u-studio.sh"
        if launcher_sh.is_file() and plat.os_name != "windows":
            try:
                launcher_sh.chmod(launcher_sh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass

        log(f"  Installed C64U Studio ({tag_ver}) into {install_dir}")
        return install_dir


def _safe_make_jobs() -> int:
    """Return a bounded ``make -j`` job count so C++ builds never OOM Linux laptops.

    Unbounded ``make -j`` spawns dozens of simultaneous ``g++`` processes and can
    exhaust RAM (triggering the Linux OOM killer). Cap jobs by both CPU count
    and available RAM (~1.5 GiB per concurrent g++ job, capped at 4).
    """
    cpus = os.cpu_count() or 2
    jobs = max(1, min(4, cpus // 2 if cpus >= 4 else 1))
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemAvailable:"):
                    avail_kb = int(line.split()[1])
                    avail_mb = avail_kb // 1024
                    mem_jobs = max(1, avail_mb // 1536)
                    jobs = min(jobs, mem_jobs)
                    break
        except Exception:
            pass
    return max(1, jobs)


def _disk_build_base_dir() -> Optional[Path]:
    """Return a disk-backed temp parent on Linux so builds avoid RAM-backed /tmp tmpfs."""
    if sys.platform.startswith("linux"):
        try:
            cache = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "c64u-studio-build"
            cache.mkdir(parents=True, exist_ok=True)
            return cache
        except OSError:
            return None
    return None


def _bundled_icon_asset(filename: str) -> Optional[Path]:
    """Locate a bundled setup/app icon in PyInstaller ``_MEIPASS`` or source checkout."""
    candidates: List[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / filename)
    here = Path(__file__).resolve().parent
    candidates.extend(
        [
            here / "src" / "c64u_studio" / "assets" / filename,
            here / "icons" / filename,
        ]
    )
    return next((p for p in candidates if p.is_file()), None)


def install_toolchains(
    install_dir: Path,
    plat: PlatformInfo,
    *,
    dry_run: bool = False,
    ctx: Optional[InstallContext] = None,
) -> None:
    """Install KickAssembler, native Oscar64, and register bundled PetMe64.ttf font."""
    log = ctx.log if ctx is not None else print
    log("\n[3/4] Installing C64 toolchains (KickAssembler, Oscar64) & C64 font...")
    if dry_run:
        log("  (dry-run: skipped toolchain downloads)")
        return
    if ctx is not None:
        ctx.progress(None, "Step 3/4: Installing C64 toolchains & fonts...")

    # 1. KickAssembler (cross-platform Java JAR)
    ka_dir = install_dir / "tools" / "kickassembler"
    ka_jar = ka_dir / "KickAss.jar"
    if ka_jar.is_file():
        log(f"  KickAssembler already present: {ka_jar}")
    else:
        try:
            with tempfile.TemporaryDirectory(prefix="c64u_ka_", ignore_cleanup_errors=True) as tmp_s:
                ka_zip = download_verified(
                    KICKASS_DOWNLOAD_URL, Path(tmp_s) / "KickAssembler.zip", allow_http=True, ctx=ctx
                )
                extract_archive_flattened(ka_zip, ka_dir, ctx=ctx)
            if ka_jar.is_file():
                log(f"  Installed KickAssembler: {ka_jar}")
        except InstallCancelled:
            raise
        except Exception as exc:
            log(f"  Warning: Could not download KickAssembler automatically ({exc}).")

    # 2. Oscar64 C Compiler (native per platform)
    osc_dir = install_dir / "tools" / "oscar64"
    osc_exe_name = "oscar64.exe" if plat.os_name == "windows" else "oscar64"
    osc_bin = osc_dir / "bin" / osc_exe_name
    if osc_bin.is_file():
        log(f"  Oscar64 already present: {osc_bin}")
    elif plat.os_name in ("linux", "macos") and shutil.which("git") and shutil.which("make") and (shutil.which("g++") or shutil.which("clang++")):
        try:
            build_base = _disk_build_base_dir()
            with tempfile.TemporaryDirectory(
                prefix="c64u_oscar64_",
                dir=str(build_base) if build_base is not None else None,
                ignore_cleanup_errors=True,
            ) as tmp_osc:
                build_src = Path(tmp_osc) / "oscar64"
                jobs = _safe_make_jobs()
                log(f"  Building native Oscar64 for {plat.os_name} (make -j{jobs})...")
                if ctx is not None:
                    ctx.progress(None, f"Step 3/4: Compiling native Oscar64 for {plat.os_name} (-j{jobs})...")
                _run_command_logged(["git", "clone", "--depth", "1", OSCAR64_GIT_URL, str(build_src)], ctx, check=True)
                _run_command_logged(["make", "-C", str(build_src / "make"), f"-j{jobs}"], ctx, check=True)
                built = next((p for p in build_src.rglob("oscar64") if p.is_file() and os.access(p, os.X_OK)), None)
                if built is None:
                    built = next((p for p in build_src.rglob("oscar64") if p.is_file()), None)
                if built is not None:
                    safe_copy_file(built, osc_bin, executable=True, ctx=ctx)
                    if (build_src / "include").is_dir():
                        safe_copy_tree(build_src / "include", osc_dir / "include", ctx=ctx)
                    log(f"  Built native Oscar64: {osc_bin}")
        except InstallCancelled:
            raise
        except Exception as exc:
            log(f"  Note: Native Oscar64 build skipped ({exc}). You can install it later via C64U-Studio-Setup.")

    # 3. Register bundled PetMe64.ttf font on Linux / macOS
    font_candidates = [
        install_dir / "src" / "c64u_studio" / "assets" / "fonts" / "PetMe64.ttf",
        install_dir / "_internal" / "c64u_studio" / "assets" / "fonts" / "PetMe64.ttf",
    ]
    font_src = next((p for p in font_candidates if p.is_file()), None)
    if font_src is not None:
        try:
            if plat.os_name == "linux":
                dst_dir = Path.home() / ".local" / "share" / "fonts" / "c64u-studio"
                if ensure_directory(dst_dir, ctx):
                    safe_copy_file(font_src, dst_dir / "PetMe64.ttf", ctx=ctx)
                    if shutil.which("fc-cache"):
                        subprocess.run(
                            ["fc-cache", "-f", str(dst_dir)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            check=False,
                        )
                    log(f"  Installed PetMe64 font to {dst_dir}")
            elif plat.os_name == "macos":
                dst_dir = Path.home() / "Library" / "Fonts"
                if ensure_directory(dst_dir, ctx):
                    safe_copy_file(font_src, dst_dir / "PetMe64.ttf", ctx=ctx)
                    log(f"  Installed PetMe64 font to {dst_dir}")
        except InstallCancelled:
            raise
        except Exception as exc:
            log(f"  Note: Could not register PetMe64 font ({exc}).")


def _user_desktop_dir(plat: PlatformInfo) -> Optional[Path]:
    """Resolve the user's Desktop directory cleanly across Windows, Linux (XDG), and macOS."""
    if plat.os_name == "windows":
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                capture_output=True,
                text=True,
                check=False,
                creationflags=creationflags,
            )
            out = (res.stdout or "").strip()
            if out:
                return Path(out)
        except Exception:
            pass
        return Path.home() / "Desktop"
    if plat.os_name == "linux":
        if shutil.which("xdg-user-dir"):
            try:
                res = subprocess.run(
                    ["xdg-user-dir", "DESKTOP"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                out = (res.stdout or "").strip()
                if out:
                    return Path(out)
            except Exception:
                pass
        return Path.home() / "Desktop"
    return Path.home() / "Desktop"


def create_os_shortcuts(
    install_dir: Path,
    plat: PlatformInfo,
    *,
    create_menu: bool = True,
    create_desktop: bool = True,
    dry_run: bool = False,
    ctx: Optional[InstallContext] = None,
) -> None:
    """Create native desktop menu entries, optional Desktop shortcut, and CLI launchers."""
    log = ctx.log if ctx is not None else print
    log("\n[4/4] Creating native OS launchers & shortcuts...")
    if dry_run:
        log("  (dry-run: skipped shortcut creation)")
        return
    if ctx is not None:
        ctx.progress(None, "Step 4/4: Creating OS launchers & shortcuts...")

    if plat.os_name == "linux":
        exec_target = install_dir / "C64U-Studio"
        if not exec_target.is_file():
            exec_target = install_dir / "c64u-studio.sh"
        icon_path = install_dir / "icons" / "app_icon_master.png"
        if not icon_path.is_file():
            icon_path = install_dir / "src" / "c64u_studio" / "assets" / "app_icon_master.png"

        desktop_bytes = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=C64U Studio\n"
            "Comment=Commodore 64 Ultimate Multi-Language IDE, Sprite Studio & AI Bridge\n"
            f'Exec="{exec_target}"\n'
            f"Icon={icon_path}\n"
            "Terminal=false\n"
            "Categories=Development;IDE;\n"
            "StartupWMClass=C64U-Studio\n"
        ).encode("utf-8")
        if create_menu:
            apps_dir = Path.home() / ".local" / "share" / "applications"
            ensure_directory(apps_dir, ctx)
            desktop = apps_dir / "c64u-studio.desktop"
            if safe_write_bytes(desktop, desktop_bytes, mode=0o755, ctx=ctx):
                log(f"  Created application menu shortcut: {desktop}")

        if create_desktop:
            desk_dir = _user_desktop_dir(plat)
            if desk_dir is not None:
                try:
                    ensure_directory(desk_dir, ctx)
                    desk_file = desk_dir / "C64U-Studio.desktop"
                    if safe_write_bytes(desk_file, desktop_bytes, mode=0o755, ctx=ctx):
                        if shutil.which("gio"):
                            subprocess.run(
                                ["gio", "set", str(desk_file), "metadata::trusted", "true"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                check=False,
                            )
                        log(f"  Created Desktop shortcut:          {desk_file}")
                except InstallCancelled:
                    raise
                except OSError as exc:
                    log(f"  Note: Could not create Desktop shortcut ({exc}).")

        if create_menu:
            local_bin = Path.home() / ".local" / "bin"
            ensure_directory(local_bin, ctx)
            link = local_bin / "c64u-studio"
            try:
                should_link = True
                if link.exists() or link.is_symlink():
                    if ctx is not None:
                        should_link = ctx.decide_overwrite(
                            link, is_dir=link.is_dir() and not link.is_symlink(), reason="existing CLI launcher"
                        )
                    if should_link:
                        _force_remove_path(link)
                if should_link:
                    link.symlink_to(exec_target)
                    log(f"  Created terminal launcher:         {link}")
            except InstallCancelled:
                raise
            except OSError as exc:
                log(f"  Note: Could not create terminal symlink ({exc}).")
        return

    if plat.os_name == "macos":
        exec_target = install_dir / "C64U-Studio.app"
        if not exec_target.exists():
            exec_target = install_dir / "c64u-studio.sh"
        cmd_bytes = f'#!/usr/bin/env bash\nexec "{exec_target}" "$@"\n'.encode("utf-8")
        if create_menu:
            local_bin = Path.home() / ".local" / "bin"
            ensure_directory(local_bin, ctx)
            cmd_launcher = Path.home() / "Applications" / "C64U-Studio.command"
            if safe_write_bytes(cmd_launcher, cmd_bytes, mode=0o755, ctx=ctx):
                log(f"  Created macOS launcher: {cmd_launcher}")
        if create_desktop:
            desk_dir = _user_desktop_dir(plat)
            if desk_dir is not None:
                try:
                    ensure_directory(desk_dir, ctx)
                    desk_file = desk_dir / "C64U-Studio.command"
                    if safe_write_bytes(desk_file, cmd_bytes, mode=0o755, ctx=ctx):
                        log(f"  Created Desktop shortcut: {desk_file}")
                except InstallCancelled:
                    raise
                except OSError as exc:
                    log(f"  Note: Could not create Desktop shortcut ({exc}).")
        return

    if plat.os_name == "windows":
        target = install_dir / "C64U-Studio.exe"
        if not target.is_file():
            target = install_dir / "C64U-Studio.bat"
        ico = next(
            (
                p
                for p in (
                    install_dir / "icons" / "C64U Studio.ico",
                    install_dir / "icons" / "c64_studio.ico",
                    install_dir / "src" / "c64u_studio" / "assets" / "app_icon.ico",
                )
                if p.is_file()
            ),
            install_dir / "icons" / "C64U Studio.ico",
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        def _write_win_lnk(lnk_path: Path, label: str) -> None:
            should_write = True
            if lnk_path.exists() and ctx is not None:
                should_write = ctx.decide_overwrite(lnk_path, is_dir=False, reason=f"existing {label}")
            if not should_write:
                return
            ensure_directory(lnk_path.parent, ctx)
            ps = (
                f"$ws = New-Object -ComObject WScript.Shell; "
                f"$s = $ws.CreateShortcut('{lnk_path}'); "
                f"$s.TargetPath = '{target}'; "
                f"$s.WorkingDirectory = '{install_dir}'; "
                + (f"$s.IconLocation = '{ico}'; " if ico.is_file() else "")
                + "$s.Save()"
            )
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False, creationflags=creationflags)
            log(f"  Created {label}: {lnk_path}")

        if create_menu:
            start_menu = (
                Path(os.environ.get("APPDATA") or Path.home())
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs"
                / "C64U Studio.lnk"
            )
            try:
                _write_win_lnk(start_menu, "Windows Start Menu shortcut")
            except InstallCancelled:
                raise
            except Exception as exc:
                log(f"  Note: Could not create Start Menu shortcut ({exc}). Launch via {target}")

        if create_desktop:
            desk_dir = _user_desktop_dir(plat)
            if desk_dir is not None:
                try:
                    _write_win_lnk(desk_dir / "C64U Studio.lnk", "Desktop shortcut")
                except InstallCancelled:
                    raise
                except Exception as exc:
                    log(f"  Note: Could not create Desktop shortcut ({exc}).")


def find_launch_executable(install_dir: Path, plat: PlatformInfo) -> Optional[Path]:
    """Return the primary runnable C64U Studio executable or launcher inside ``install_dir``."""
    if plat.os_name == "windows":
        candidates = (install_dir / "C64U-Studio.exe", install_dir / "C64U-Studio.bat")
    elif plat.os_name == "macos":
        candidates = (install_dir / "C64U-Studio.app", install_dir / "c64u-studio.sh")
    else:
        candidates = (install_dir / "C64U-Studio", install_dir / "c64u-studio.sh")
    return next((p for p in candidates if p.exists()), None)


def _hide_dedicated_windows_console() -> None:
    """If double-clicked from Windows Explorer (dedicated console), hide the empty console window."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return
        buf = (ctypes.c_uint32 * 4)()
        count = kernel32.GetConsoleProcessList(buf, 4)
        if count == 1:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


def can_launch_gui() -> bool:
    """Return True if Tkinter is importable and a graphical display session is available."""
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False


class InstallerGUI:
    """Zero-dependency native Tkinter graphical installer for Windows, Linux, and macOS."""

    BG = "#0F172A"
    CARD = "#1E293B"
    BORDER = "#334155"
    FG = "#F8FAFC"
    MUTED = "#94A3B8"
    ACCENT = "#2563EB"
    ACCENT_HOVER = "#1D4ED8"
    SUCCESS = "#10B981"
    WARN = "#F59E0B"
    ERROR = "#EF4444"
    LOG_BG = "#0B1120"

    def __init__(
        self,
        plat: PlatformInfo,
        initial_dir: Path,
        *,
        skip_prereqs: bool = False,
        skip_toolchains: bool = False,
        skip_shortcuts: bool = False,
        create_desktop_shortcut: bool = True,
        from_source: bool = False,
        modernttk_source: Optional[str] = None,
        overwrite_mode: str = "ask",
    ) -> None:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.plat = plat
        self.modernttk_source = modernttk_source
        self.initial_overwrite_mode = overwrite_mode
        self._installing = False
        self._install_succeeded = False
        self._active_ctx: Optional[InstallContext] = None
        self._launched_target: Optional[Path] = None

        self.root = tk.Tk()
        self.root.title("C64U Studio Installer")
        self.root.geometry("760x660")
        self.root.minsize(640, 560)
        self.root.configure(bg=self.BG)
        self._apply_window_icon()

        self._configure_styles()

        self.var_dir = tk.StringVar(value=str(initial_dir))
        self.var_prereqs = tk.BooleanVar(value=not skip_prereqs)
        self.var_toolchains = tk.BooleanVar(value=not skip_toolchains)
        self.var_shortcuts = tk.BooleanVar(value=not skip_shortcuts)
        self.var_desktop_shortcut = tk.BooleanVar(value=create_desktop_shortcut)
        self.var_from_source = tk.BooleanVar(value=from_source)
        self.var_status = tk.StringVar(value="Ready to install C64U Studio.")
        self.var_dir_hint = tk.StringVar(value="")

        self._build_ui()
        self.var_dir.trace_add("write", lambda *_: self._refresh_dir_hint())
        self._refresh_dir_hint()
        self.root.update_idletasks()
        req_w = max(760, self.root.winfo_reqwidth() + 24)
        req_h = max(620, self.root.winfo_reqheight() + 24)
        max_w = max(680, self.root.winfo_screenwidth() - 80)
        max_h = max(560, self.root.winfo_screenheight() - 100)
        self.root.geometry(f"{min(req_w, max_w)}x{min(req_h, max_h)}")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_window_icon(self) -> None:
        """Apply the high-res C64U Studio Setup icon to the window titlebar and taskbar."""
        self._win_icon_photo = None
        self._header_icon_photo = None
        if os.name == "nt":
            ico = _bundled_icon_asset("setup_icon.ico") or _bundled_icon_asset("C64U_Studio_Setup.ico")
            if ico is not None:
                try:
                    self.root.iconbitmap(default=str(ico))
                except Exception:
                    pass
        png = _bundled_icon_asset("setup_icon.png")
        if png is not None:
            try:
                self._win_icon_photo = self.tk.PhotoImage(file=str(png), master=self.root)
                self.root.iconphoto(True, self._win_icon_photo)
            except Exception:
                pass
        badge = _bundled_icon_asset("setup_icon_48.png")
        if badge is not None:
            try:
                self._header_icon_photo = self.tk.PhotoImage(file=str(badge), master=self.root)
            except Exception:
                pass

    def _configure_styles(self) -> None:
        style = self.ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Installer.Horizontal.TProgressbar",
            troughcolor=self.LOG_BG,
            background=self.ACCENT,
            bordercolor=self.BORDER,
            lightcolor=self.ACCENT,
            darkcolor=self.ACCENT,
            thickness=12,
        )
        style.configure(
            "Installer.Vertical.TScrollbar",
            troughcolor=self.LOG_BG,
            background=self.BORDER,
            bordercolor=self.LOG_BG,
            arrowcolor=self.MUTED,
        )

    def _build_ui(self) -> None:
        tk = self.tk
        ttk = self.ttk

        # Header
        header = tk.Frame(self.root, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1)
        header.pack(fill="x", padx=16, pady=(16, 10))
        hdr_inner = tk.Frame(header, bg=self.CARD)
        hdr_inner.pack(fill="x", padx=18, pady=12)
        if self._header_icon_photo is not None:
            tk.Label(hdr_inner, image=self._header_icon_photo, bg=self.CARD).pack(side="left", padx=(0, 14))
        hdr_text = tk.Frame(hdr_inner, bg=self.CARD)
        hdr_text.pack(side="left", fill="x", expand=True)
        tk.Label(
            hdr_text,
            text="C64U STUDIO INSTALLER",
            bg=self.CARD,
            fg=self.FG,
            font=("Segoe UI", 16, "bold") if os.name == "nt" else ("DejaVu Sans", 15, "bold"),
        ).pack(anchor="w")
        plat_desc = f"Platform: {self.plat.os_name.title()} ({self.plat.distro_id or self.plat.arch}, {self.plat.arch})  •  Package Manager: {self.plat.pkg_manager or 'manual'}"
        tk.Label(
            hdr_text,
            text=plat_desc,
            bg=self.CARD,
            fg="#38BDF8",
            font=("Segoe UI", 9) if os.name == "nt" else ("DejaVu Sans", 9),
        ).pack(anchor="w", pady=(3, 0))

        # Install Directory Card
        dir_card = tk.Frame(self.root, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1)
        dir_card.pack(fill="x", padx=16, pady=(0, 10))
        dir_inner = tk.Frame(dir_card, bg=self.CARD)
        dir_inner.pack(fill="x", padx=16, pady=12)
        tk.Label(
            dir_inner,
            text="Installation Folder",
            bg=self.CARD,
            fg=self.FG,
            font=("Segoe UI", 10, "bold") if os.name == "nt" else ("DejaVu Sans", 10, "bold"),
        ).pack(anchor="w")

        row = tk.Frame(dir_inner, bg=self.CARD)
        row.pack(fill="x", pady=(6, 4))
        self.entry_dir = tk.Entry(
            row,
            textvariable=self.var_dir,
            bg=self.LOG_BG,
            fg=self.FG,
            insertbackground=self.FG,
            relief="flat",
            highlightbackground=self.BORDER,
            highlightcolor=self.ACCENT,
            highlightthickness=1,
            font=("Consolas", 10) if os.name == "nt" else ("DejaVu Sans Mono", 10),
        )
        self.entry_dir.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.btn_browse = tk.Button(
            row,
            text="Browse...",
            command=self._browse_dir,
            bg=self.BORDER,
            fg=self.FG,
            activebackground="#475569",
            activeforeground=self.FG,
            relief="flat",
            padx=14,
            pady=5,
            cursor="hand2",
        )
        self.btn_browse.pack(side="right")

        self.lbl_dir_hint = tk.Label(
            dir_inner,
            textvariable=self.var_dir_hint,
            bg=self.CARD,
            fg=self.MUTED,
            font=("Segoe UI", 9) if os.name == "nt" else ("DejaVu Sans", 9),
        )
        self.lbl_dir_hint.pack(anchor="w")

        # Options Card
        opt_card = tk.Frame(self.root, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1)
        opt_card.pack(fill="x", padx=16, pady=(0, 10))
        opt_inner = tk.Frame(opt_card, bg=self.CARD)
        opt_inner.pack(fill="x", padx=16, pady=10)
        tk.Label(
            opt_inner,
            text="Installation Options",
            bg=self.CARD,
            fg=self.FG,
            font=("Segoe UI", 10, "bold") if os.name == "nt" else ("DejaVu Sans", 10, "bold"),
        ).pack(anchor="w", pady=(0, 4))

        self._option_checks: List[Any] = []
        for var, label in (
            (self.var_prereqs, "Install/verify system prerequisites (Python/Tk, Git, Java, Clipboard, Fonts, C++ tools)"),
            (self.var_toolchains, "Install C64 toolchains (KickAssembler, native Oscar64) & PetMe64 font"),
            (self.var_shortcuts, "Create application menu / Start Menu shortcut & CLI launcher"),
            (self.var_desktop_shortcut, "Create shortcut on Desktop"),
            (self.var_from_source, "Force source install from GitHub archive (instead of prebuilt binary)"),
        ):
            cb = tk.Checkbutton(
                opt_inner,
                text=label,
                variable=var,
                bg=self.CARD,
                fg=self.FG,
                activebackground=self.CARD,
                activeforeground=self.FG,
                selectcolor=self.LOG_BG,
                anchor="w",
            )
            cb.pack(fill="x", pady=1)
            self._option_checks.append(cb)

        # Footer buttons — packed FIRST with side="bottom" so Install / Close are
        # guaranteed visible at every DPI, font size, and window height on Linux/macOS/Windows.
        footer = tk.Frame(self.root, bg=self.BG)
        footer.pack(side="bottom", fill="x", padx=16, pady=(6, 16))

        self.btn_install = tk.Button(
            footer,
            text="Install C64U Studio",
            command=self._start_install,
            bg=self.ACCENT,
            fg="#FFFFFF",
            activebackground=self.ACCENT_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=20,
            pady=9,
            font=("Segoe UI", 10, "bold") if os.name == "nt" else ("DejaVu Sans", 10, "bold"),
            cursor="hand2",
        )
        self.btn_install.pack(side="left")

        self.btn_launch = tk.Button(
            footer,
            text="Launch C64U Studio",
            command=self._launch_installed,
            bg=self.SUCCESS,
            fg="#052E16",
            activebackground="#059669",
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=16,
            pady=9,
            font=("Segoe UI", 10, "bold") if os.name == "nt" else ("DejaVu Sans", 10, "bold"),
            state="disabled",
            cursor="hand2",
        )
        self.btn_launch.pack(side="left", padx=(10, 0))

        self.btn_close = tk.Button(
            footer,
            text="Close",
            command=self._on_close,
            bg=self.BORDER,
            fg=self.FG,
            activebackground="#475569",
            activeforeground=self.FG,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=18,
            pady=9,
            cursor="hand2",
        )
        self.btn_close.pack(side="right")

        # Progress & Log Card (packed AFTER footer so it fills remaining space without pushing buttons off-screen)
        log_card = tk.Frame(self.root, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1)
        log_card.pack(side="top", fill="both", expand=True, padx=16, pady=(0, 6))
        log_inner = tk.Frame(log_card, bg=self.CARD)
        log_inner.pack(fill="both", expand=True, padx=16, pady=12)

        self.lbl_status = tk.Label(
            log_inner,
            textvariable=self.var_status,
            bg=self.CARD,
            fg=self.FG,
            anchor="w",
            font=("Segoe UI", 9, "bold") if os.name == "nt" else ("DejaVu Sans", 9, "bold"),
        )
        self.lbl_status.pack(fill="x", pady=(0, 6))

        self.progress = ttk.Progressbar(
            log_inner,
            style="Installer.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.pack(fill="x", pady=(0, 8))

        log_frame = tk.Frame(log_inner, bg=self.LOG_BG, highlightbackground=self.BORDER, highlightthickness=1)
        log_frame.pack(fill="both", expand=True)
        self.txt_log = tk.Text(
            log_frame,
            height=8,
            bg=self.LOG_BG,
            fg="#E2E8F0",
            relief="flat",
            wrap="word",
            state="disabled",
            font=("Consolas", 9) if os.name == "nt" else ("DejaVu Sans Mono", 9),
            padx=8,
            pady=6,
        )
        sb = ttk.Scrollbar(log_frame, orient="vertical", command=self.txt_log.yview, style="Installer.Vertical.TScrollbar")
        self.txt_log.configure(yscrollcommand=sb.set)
        self.txt_log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.txt_log.tag_configure("warn", foreground=self.WARN)
        self.txt_log.tag_configure("err", foreground=self.ERROR)
        self.txt_log.tag_configure("ok", foreground=self.SUCCESS)

    def _browse_dir(self) -> None:
        if self._installing:
            return
        initial = self.var_dir.get().strip() or str(default_install_dir(self.plat))
        chosen = self.filedialog.askdirectory(parent=self.root, initialdir=initial, title="Select C64U Studio Install Folder")
        if chosen:
            self.var_dir.set(chosen)

    def _refresh_dir_hint(self) -> None:
        raw = self.var_dir.get().strip()
        if not raw:
            self.var_dir_hint.set("Please choose an installation folder.")
            self.lbl_dir_hint.configure(fg=self.ERROR)
            return
        try:
            p = Path(raw).expanduser()
        except Exception:
            self.var_dir_hint.set("Invalid directory path.")
            self.lbl_dir_hint.configure(fg=self.ERROR)
            return
        if p.exists() and not p.is_dir():
            self.var_dir_hint.set("Warning: A file already exists at this path (you will be asked before replacing it).")
            self.lbl_dir_hint.configure(fg=self.WARN)
        elif _dir_has_entries(p):
            self.var_dir_hint.set("Notice: Directory already exists and is not empty (you will be asked before overwriting files).")
            self.lbl_dir_hint.configure(fg=self.WARN)
        elif p.exists():
            self.var_dir_hint.set("Existing empty folder will be used.")
            self.lbl_dir_hint.configure(fg=self.SUCCESS)
        else:
            self.var_dir_hint.set("New folder will be created.")
            self.lbl_dir_hint.configure(fg=self.MUTED)

    def _append_log(self, msg: str) -> None:
        def _do() -> None:
            self.txt_log.configure(state="normal")
            low = msg.lower()
            tag = ()
            if "error" in low or "failed" in low:
                tag = ("err",)
            elif "warning" in low or "note:" in low or "cancelled" in low:
                tag = ("warn",)
            elif "complete" in low or "installed " in low or "built native" in low:
                tag = ("ok",)
            self.txt_log.insert("end", msg + "\n", tag)
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")

        self.root.after(0, _do)

    def _set_progress(self, pct: Optional[float], msg: str) -> None:
        def _do() -> None:
            self.var_status.set(msg)
            if pct is None:
                if str(self.progress.cget("mode")) != "indeterminate":
                    self.progress.configure(mode="indeterminate")
                    self.progress.start(12)
            else:
                if str(self.progress.cget("mode")) != "determinate":
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                self.progress.configure(value=max(0.0, min(100.0, pct * 100.0)))

        self.root.after(0, _do)

    def _call_on_ui_thread(self, fn: Callable[[], Any]) -> Any:
        done = threading.Event()
        box: Dict[str, Any] = {}

        def _runner() -> None:
            try:
                box["value"] = fn()
            except Exception as exc:
                box["error"] = exc
            finally:
                done.set()

        self.root.after(0, _runner)
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _show_choice_dialog(self, title: str, heading: str, body: str, buttons: Sequence[Tuple[str, str, str]]) -> str:
        """Display a clean modal dialog on the Tk thread and return the selected action key."""
        tk = self.tk

        def _build() -> str:
            result = {"choice": "cancel"}
            dlg = tk.Toplevel(self.root)
            dlg.title(title)
            dlg.configure(bg=self.BG)
            dlg.transient(self.root)
            dlg.grab_set()
            dlg.resizable(False, False)

            frame = tk.Frame(dlg, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1)
            frame.pack(fill="both", expand=True, padx=14, pady=14)
            inner = tk.Frame(frame, bg=self.CARD)
            inner.pack(fill="both", expand=True, padx=18, pady=16)

            btn_row = tk.Frame(inner, bg=self.CARD)
            btn_row.pack(side="bottom", fill="x", pady=(10, 0))

            tk.Label(
                inner,
                text=heading,
                bg=self.CARD,
                fg=self.WARN,
                font=("Segoe UI", 11, "bold") if os.name == "nt" else ("DejaVu Sans", 11, "bold"),
                anchor="w",
            ).pack(side="top", fill="x", pady=(0, 8))

            tk.Label(
                inner,
                text=body,
                bg=self.CARD,
                fg=self.FG,
                justify="left",
                wraplength=500,
                anchor="w",
                font=("Segoe UI", 9) if os.name == "nt" else ("DejaVu Sans", 9),
            ).pack(side="top", fill="x", pady=(0, 6))

            def _pick(key: str) -> None:
                result["choice"] = key
                dlg.destroy()

            for key, text, color in buttons:
                tk.Button(
                    btn_row,
                    text=text,
                    command=lambda k=key: _pick(k),
                    bg=color,
                    fg="#FFFFFF",
                    activebackground=color,
                    activeforeground="#FFFFFF",
                    relief="flat",
                    padx=12,
                    pady=6,
                    cursor="hand2",
                ).pack(side="left", padx=(0, 8))

            dlg.protocol("WM_DELETE_WINDOW", lambda: _pick("cancel"))
            dlg.update_idletasks()
            x = self.root.winfo_rootx() + max(20, (self.root.winfo_width() - dlg.winfo_width()) // 2)
            y = self.root.winfo_rooty() + max(20, (self.root.winfo_height() - dlg.winfo_height()) // 2)
            dlg.geometry(f"+{x}+{y}")
            self.root.wait_window(dlg)
            return result["choice"]

        return str(self._call_on_ui_thread(_build))

    def _ask_confirm_gui(self, title: str, prompt: str) -> bool:
        return bool(self._call_on_ui_thread(lambda: self.messagebox.askyesno(title, prompt, parent=self.root)))

    def _ask_existing_dir_gui(self, target_dir: Path) -> str:
        return self._show_choice_dialog(
            title="Installation Directory Already Exists",
            heading="Target Directory Already Exists",
            body=(
                f"The folder:\n  {target_dir}\n\n"
                "already exists and contains files. How would you like to handle existing files?"
            ),
            buttons=(
                ("overwrite_all", "Overwrite All", self.ACCENT),
                ("ask", "Ask Per File", "#475569"),
                ("skip_all", "Skip Existing", "#0F766E"),
                ("cancel", "Cancel", "#991B1B"),
            ),
        )

    def _ask_overwrite_file_gui(self, path: Path, is_dir: bool, reason: str) -> str:
        kind = "directory" if is_dir else "file"
        extra = f"\nReason: {reason}" if reason else ""
        return self._show_choice_dialog(
            title=f"Overwrite Existing {kind.title()}?",
            heading=f"Existing {kind.title()} Found",
            body=f"Path:\n  {path}{extra}\n\nDo you want to overwrite it?",
            buttons=(
                ("overwrite", "Overwrite", self.ACCENT),
                ("overwrite_all", "Overwrite All", "#1D4ED8"),
                ("skip", "Skip", "#475569"),
                ("skip_all", "Skip All", "#0F766E"),
                ("cancel", "Cancel", "#991B1B"),
            ),
        )

    def _set_controls_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.entry_dir.configure(state=state)
        self.btn_browse.configure(state=state)
        for cb in self._option_checks:
            cb.configure(state=state)
        self.btn_install.configure(state=state)
        self.btn_close.configure(text="Close" if enabled else "Cancel")

    def _start_install(self) -> None:
        if self._installing:
            return
        raw_dir = self.var_dir.get().strip()
        if not raw_dir:
            self.messagebox.showerror("Invalid Folder", "Please select a destination installation folder.", parent=self.root)
            return

        install_dir = Path(raw_dir).expanduser().resolve()
        self._installing = True
        self._install_succeeded = False
        self._launched_target = None
        self.btn_launch.configure(state="disabled")
        self._set_controls_enabled(False)

        ctx = InstallContext(
            overwrite_mode=self.initial_overwrite_mode,
            assume_yes=False,
            gui_mode=True,
            on_log=self._append_log,
            on_progress=self._set_progress,
            ask_confirm=self._ask_confirm_gui,
            ask_overwrite_file=self._ask_overwrite_file_gui,
            ask_existing_dir=self._ask_existing_dir_gui,
        )
        self._active_ctx = ctx

        run_prereqs = bool(self.var_prereqs.get())
        run_toolchains = bool(self.var_toolchains.get())
        run_shortcuts = bool(self.var_shortcuts.get())
        run_desktop_shortcut = bool(self.var_desktop_shortcut.get())
        from_source = bool(self.var_from_source.get())

        def _worker() -> None:
            try:
                ctx.log("========================================================================")
                ctx.log("  C64U STUDIO — STANDALONE CROSS-PLATFORM INSTALLER")
                ctx.log(f"  Platform: {self.plat.os_name} ({self.plat.arch})  |  Package Manager: {self.plat.pkg_manager or 'manual'}")
                ctx.log(f"  Install Folder: {install_dir}")
                ctx.log("========================================================================")

                if run_prereqs:
                    install_prerequisites(self.plat, ctx=ctx)

                install_c64u_studio(
                    install_dir,
                    self.plat,
                    from_source=from_source,
                    modernttk_source=self.modernttk_source,
                    ctx=ctx,
                )

                if run_toolchains:
                    install_toolchains(install_dir, self.plat, ctx=ctx)

                if run_shortcuts or run_desktop_shortcut:
                    create_os_shortcuts(
                        install_dir,
                        self.plat,
                        create_menu=run_shortcuts,
                        create_desktop=run_desktop_shortcut,
                        ctx=ctx,
                    )

                self._launched_target = find_launch_executable(install_dir, self.plat)
                self._install_succeeded = True
                ctx.log("\n========================================================================")
                ctx.log("  C64U Studio installation complete!")
                ctx.log("========================================================================")
                ctx.progress(1.0, "Installation complete! Ready to launch C64U Studio.")
                self.root.after(0, self._on_install_finished, True, None)
            except InstallCancelled as exc:
                ctx.log(f"\nInstallation cancelled: {exc}")
                ctx.progress(0.0, "Installation cancelled.")
                self.root.after(0, self._on_install_finished, False, None)
            except Exception as exc:
                ctx.log(f"\nERROR: Installation failed: {exc}")
                ctx.progress(0.0, f"Installation failed: {exc}")
                self.root.after(0, self._on_install_finished, False, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_install_finished(self, ok: bool, err: Optional[str]) -> None:
        self._installing = False
        self._set_controls_enabled(True)
        self._refresh_dir_hint()
        if ok:
            if self._launched_target is not None:
                self.btn_launch.configure(state="normal")
            self.messagebox.showinfo(
                "Installation Complete",
                "C64U Studio has been installed successfully!",
                parent=self.root,
            )
        elif err:
            self.messagebox.showerror("Installation Error", f"Installation failed:\n\n{err}", parent=self.root)

    def _launch_installed(self) -> None:
        target = self._launched_target
        if target is None or not target.exists():
            return
        try:
            if self.plat.os_name == "macos" and target.suffix == ".app":
                subprocess.Popen(["open", str(target)])
            elif self.plat.os_name == "windows":
                subprocess.Popen([str(target)], cwd=str(target.parent))
            else:
                subprocess.Popen([str(target)], cwd=str(target.parent), start_new_session=True)
        except Exception as exc:
            self.messagebox.showerror("Launch Error", f"Could not launch C64U Studio:\n{exc}", parent=self.root)

    def _on_close(self) -> None:
        if self._installing and self._active_ctx is not None:
            if self.messagebox.askyesno("Cancel Installation?", "An installation is in progress. Cancel it now?", parent=self.root):
                self._active_ctx.cancel_event.set()
            return
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0 if (self._install_succeeded or not self._installing) else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="c64u-studio-installer",
        description="Standalone cross-platform installer for C64U Studio (Windows, Linux, macOS).",
    )
    ap.add_argument("--install-dir", type=Path, default=None, help="Destination installation folder")
    ap.add_argument("--gui", action="store_true", help="Launch graphical installer UI")
    ap.add_argument("--cli", "--no-gui", dest="cli", action="store_true", help="Run in terminal/CLI mode without GUI")
    ap.add_argument("--yes", "-y", action="store_true", help="Non-interactive mode (accept all prompts)")
    ap.add_argument("--overwrite", action="store_true", help="Overwrite existing files without prompting")
    ap.add_argument("--skip-existing", action="store_true", help="Keep existing files without overwriting")
    ap.add_argument("--from-source", action="store_true", help="Install from latest GitHub source archive instead of prebuilt binary")
    ap.add_argument("--modernttk-source", default=None, help="Optional pip URL/path for ModernTtk wheel or git repo")
    ap.add_argument("--skip-prereqs", action="store_true", help="Skip OS package manager prerequisite checks")
    ap.add_argument("--skip-toolchains", action="store_true", help="Skip KickAssembler / Oscar64 installation")
    ap.add_argument("--skip-shortcuts", action="store_true", help="Skip desktop/Start Menu shortcut creation")
    ap.add_argument("--no-desktop-shortcut", action="store_true", help="Do not place a C64U Studio shortcut on the Desktop")
    ap.add_argument("--dry-run", action="store_true", help="Print planned actions without making changes")
    args = ap.parse_args(argv)

    plat = detect_platform()
    install_dir = (args.install_dir or default_install_dir(plat)).expanduser().resolve()

    overwrite_mode = "ask"
    if args.overwrite:
        overwrite_mode = "overwrite_all"
    elif args.skip_existing:
        overwrite_mode = "skip_all"

    # Decide GUI vs CLI mode cleanly
    use_gui = False
    if args.gui:
        use_gui = can_launch_gui()
    elif not (args.cli or args.yes or args.dry_run):
        use_gui = can_launch_gui()

    if use_gui:
        _hide_dedicated_windows_console()
        try:
            gui = InstallerGUI(
                plat,
                install_dir,
                skip_prereqs=args.skip_prereqs,
                skip_toolchains=args.skip_toolchains,
                skip_shortcuts=args.skip_shortcuts,
                create_desktop_shortcut=not (args.skip_shortcuts or args.no_desktop_shortcut),
                from_source=args.from_source,
                modernttk_source=args.modernttk_source,
                overwrite_mode=overwrite_mode,
            )
            return gui.run()
        except Exception as exc:
            print(f"Note: Graphical installer could not start ({exc}); falling back to CLI mode.")

    ctx = InstallContext(
        overwrite_mode=overwrite_mode,
        assume_yes=args.yes,
        gui_mode=False,
    )

    print("========================================================================")
    print("  C64U STUDIO — STANDALONE CROSS-PLATFORM INSTALLER")
    print(f"  Platform: {plat.os_name} ({plat.arch})  |  Package Manager: {plat.pkg_manager or 'manual'}")
    print(f"  Install Folder: {install_dir}")
    print("========================================================================")

    try:
        if not args.skip_prereqs:
            install_prerequisites(plat, assume_yes=args.yes, dry_run=args.dry_run, ctx=ctx)

        install_c64u_studio(
            install_dir,
            plat,
            from_source=args.from_source,
            modernttk_source=args.modernttk_source,
            dry_run=args.dry_run,
            ctx=ctx,
        )

        if not args.skip_toolchains:
            install_toolchains(install_dir, plat, dry_run=args.dry_run, ctx=ctx)

        if not args.skip_shortcuts:
            create_os_shortcuts(
                install_dir,
                plat,
                create_desktop=not args.no_desktop_shortcut,
                dry_run=args.dry_run,
                ctx=ctx,
            )
    except InstallCancelled as exc:
        print(f"\n{exc}")
        return 1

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
