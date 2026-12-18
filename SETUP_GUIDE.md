# C64U Studio — Cross-Platform Installation & Setup Guide

Welcome to the official installation and setup guide for **C64U Studio** on **Windows**, **Linux (Fedora 45, Ubuntu/Debian, Arch, openSUSE)**, and **macOS (Apple Silicon & Intel)**.

> Looking for feature walkthroughs and keyboard shortcuts? See the [Complete Illustrated User Manual](USER_MANUAL.md) *(also accessible inside the app via **Help → User Manual**)*.

---

## Table of Contents

1. [One-Command Standalone Installation](#1-one-command-standalone-installation)
2. [Using the Compiled Standalone Installer Binary](#2-using-the-compiled-standalone-installer-binary)
3. [Platform Prerequisites & Manual Setup](#3-platform-prerequisites--manual-setup)
4. [First Launch & Connecting Your C64 Ultimate](#4-first-launch--connecting-your-c64-ultimate)
5. [Built-In Automatic Updates (GitHub Releases)](#5-built-in-automatic-updates-github-releases)
6. [Building & Publishing Multi-Platform Releases](#6-building--publishing-multi-platform-releases)
7. [Troubleshooting](#7-troubleshooting)

---

## 1. One-Command Standalone Installation

The standalone installer automatically detects your operating system and package manager, installs all required prerequisites (Python + Tkinter, Git, Java OpenJDK/JRE, Wayland/X11 clipboard tools, C++ build tools, and C64 bitmap fonts), downloads and verifies the latest **C64U Studio** release from GitHub, installs **KickAssembler** and **Oscar64**, and creates desktop shortcuts.

### Linux (Fedora 45, Ubuntu/Debian, Arch, openSUSE) & macOS
```bash
curl -fsSL https://raw.githubusercontent.com/asteng88/c64u-antigravity-bridge/main/install.sh | bash
```

### Windows (PowerShell)
```powershell
irm https://raw.githubusercontent.com/asteng88/c64u-antigravity-bridge/main/install.ps1 | iex
```

### Installer Options (`install_c64u_studio.py`)
You can also download and run `install_c64u_studio.py` directly with custom flags (it uses 100% Python standard library with zero third-party dependencies):

```bash
# Non-interactive install to a custom folder
python3 install_c64u_studio.py --yes --install-dir ~/Apps/C64U-Studio

# Preview every command the installer will run without making changes
python3 install_c64u_studio.py --dry-run

# Force installing from the latest GitHub source archive instead of prebuilt binary
python3 install_c64u_studio.py --from-source --yes

# Skip OS package manager or toolchains if you already have them installed
python3 install_c64u_studio.py --skip-prereqs --skip-toolchains
```

---

## 2. Using the Compiled Standalone Installer Binary

On machines where Python is not installed at all, download the single-file native installer from [GitHub Releases](https://github.com/asteng88/c64u-antigravity-bridge/releases):

| Platform | Standalone Installer Binary | Default Install Folder |
| :--- | :--- | :--- |
| **Windows (x64)** | `C64U-Studio-Installer.exe` | `%LOCALAPPDATA%\C64U-Studio` |
| **Linux (x64 / Fedora 45)** | `C64U-Studio-Installer` | `~/C64U-Studio` |
| **macOS (Apple Silicon / Intel)** | `C64U-Studio-Installer` | `~/C64U-Studio` |

On Linux/macOS, mark it executable and run it:
```bash
chmod +x C64U-Studio-Installer
./C64U-Studio-Installer
```

---

## 3. Platform Prerequisites & Manual Setup

If you prefer installing prerequisites manually before running C64U Studio from source or a prebuilt bundle:

### Fedora 45 (and Fedora / RHEL Derivatives)
```bash
sudo dnf install -y --skip-unavailable \
  python3 python3-tkinter python3-devel python3-pip \
  git java-latest-openjdk-headless \
  wl-clipboard xclip fontconfig \
  dejavu-sans-fonts dejavu-sans-mono-fonts \
  gcc-c++ make binutils
```
- **Why `python3-tkinter`?** Fedora does not bundle Tk with base Python.
- **Why `wl-clipboard` + `xclip`?** Fedora 45 runs Wayland by default; `wl-clipboard` enables `Ctrl+V` image pasting and sprite copying in Sprite Studio (`xclip` covers X11 sessions).
- **Why `gcc-c++` + `make`?** Allows the installer to compile a native Linux **Oscar64** C compiler automatically into `tools/oscar64/bin/oscar64`.
- **Launching:** Run `./c64u-studio.sh` (from source), `./C64U-Studio` (from `dist/linux/C64U-Studio/`), or open **C64U Studio** from your Applications Menu.

### Ubuntu / Debian
```bash
sudo apt-get update
sudo apt-get install -y \
  python3 python3-tk python3-venv python3-pip \
  git default-jre-headless \
  wl-clipboard xclip fontconfig fonts-dejavu-core \
  g++ make binutils
```

### Arch Linux
```bash
sudo pacman -S --needed \
  python tk git jre-openjdk-headless \
  wl-clipboard xclip fontconfig ttf-dejavu \
  gcc make binutils
```

### macOS (Apple Silicon & Intel)
1. Install [Homebrew](https://brew.sh/) if you do not have it yet.
2. Install prerequisites:
   ```bash
   brew install python@3.13 python-tk@3.13 git openjdk
   xcode-select --install   # Required only if compiling Oscar64 from source
   ```
3. Launch via `./c64u-studio.sh` or `~/Applications/C64U-Studio.command` (or `C64U-Studio.app` when using the macOS bundle).

### Windows 10 / 11
- Run `install.ps1` (or `setup.ps1` inside a cloned repository), which configures Python 3.10+, Java 17 JRE (portable or via `winget`), KickAssembler, and Oscar64 automatically.
- Launch via **Start Menu → C64U Studio**, `C64U-Studio.exe`, or `C64U-Studio.bat`.

---

## 4. First Launch & Connecting Your C64 Ultimate

1. Launch **C64U Studio**.
2. Press **`Ctrl+,`** (or click **Settings** in the top bar / left sidebar) to open **Studio Settings**:
   - **IP Address / Host:** Enter your C64U's IP address (e.g., `192.168.1.64`) or `c64u.local`.
   - **Port:** `80` (default).
   - **Network Password:** Enter your C64U password if enabled under *Ultimate Menu → Network Services*.
   - Click **Test Connection** — C64U Studio verifies live connectivity and firmware version (recommending **1.2.1+** for per-title `.cfg` profiles, FTP storage, and the built-in Machine Code Monitor).
   - Click **Apply & Save**.
3. *(Optional)* Press **`Ctrl+K`** to connect **Google Antigravity CLI (`agy`)** or **Claude Code (`claude`)** and link the `c64u-bridge` MCP server in one click.

---

## 5. Built-In Automatic Updates (GitHub Releases)

C64U Studio includes a direct **GitHub Releases Auto-Updater** modeled after SignalWin:

- **Automatic Background Check:** 3 seconds after startup, C64U Studio quietly checks `asteng88/c64u-antigravity-bridge/releases/latest` against your packaged `VERSION` file.
- **Manual Check Anytime:** Click **`Help → Check for Updates`** (or open the Command Palette `Ctrl+Shift+P` → `Check Updates`).
- **Verified HTTPS & SHA-256 Downloads:** Update assets download strictly over HTTPS with live progress, cancellation support, exact byte-length validation, and SHA-256 digest verification when published by GitHub.
- **1-Click In-Place Self-Update & Restart:**
  - When running a compiled standalone bundle (`C64U-Studio.exe` on Windows, `C64U-Studio` on Linux, or `C64U-Studio.app` on macOS), clicking **Download & Install** swaps the binary/bundle atomically with automatic rollback on error, schedules `.old` cleanup, and cleanly relaunches the new version.
  - When running from a source checkout, **Open Release Page** takes you directly to the release notes (or re-run `git pull` / `install.sh`).
- **Skip Version:** Clicking **Skip Version** saves that version in `studio_settings.json` so you won't be prompted again until a newer release ships.

---

## 6. Building & Publishing Multi-Platform Releases

To compile standalone native bundles (IDE + Setup + Standalone Installer) on each OS:

```bash
# On Windows (produces dist/C64U-Studio/ + dist/C64U-Studio-Installer.exe)
python build_exe.py

# On Linux / Fedora 45 (produces dist/linux/C64U-Studio/ + dist/linux/C64U-Studio-Installer)
python3 build_exe.py

# On macOS (produces dist/macos/C64U-Studio.app + dist/macos/C64U-Studio-Installer)
python3 build_exe.py
```

Package each platform's output for GitHub Releases using naming that the auto-updater and standalone installer detect automatically:

| Platform | Recommended GitHub Release Asset Name |
| :--- | :--- |
| **Windows** | `C64U-Studio-v<ver>-windows-x64.zip` + `C64U-Studio-Installer-windows-x64.exe` |
| **Linux** | `C64U-Studio-v<ver>-linux-x64.tar.gz` + `C64U-Studio-Installer-linux-x64` |
| **macOS** | `C64U-Studio-v<ver>-macos-arm64.zip` + `C64U-Studio-Installer-macos-arm64` |

> **Tip:** Update the single-source [`VERSION`](VERSION) file (and `pyproject.toml`) before tagging a new GitHub Release (`vX.Y.Z`) so every installed copy detects the update immediately.

---

## 7. Troubleshooting

- **`No module named tkinter` on Linux:** Install `python3-tkinter` (Fedora) or `python3-tk` (Ubuntu/Debian).
- **Retro C64 Mode font looks generic on Linux/macOS:** Run `fc-cache -f ~/.local/share/fonts/c64u-studio` (Linux) or confirm `PetMe64.ttf` is in `~/Library/Fonts/` (macOS), then restart C64U Studio.
- **Sprite Studio `Ctrl+V` paste says clipboard unavailable on Fedora Wayland:** Ensure `wl-clipboard` is installed (`sudo dnf install -y wl-clipboard`).
- **Auto-Update reports write-protected folder:** Move `C64U-Studio` to a user-writable folder (`~/C64U-Studio` or `%LOCALAPPDATA%\C64U-Studio`) so in-place replacement can swap files safely.
