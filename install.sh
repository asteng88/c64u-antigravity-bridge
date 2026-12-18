#!/usr/bin/env bash
# ============================================================================
# C64U Studio — One-Command Standalone Bootstrap Installer (Linux & macOS)
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/asteng88/c64u-antigravity-bridge/main/install.sh | bash
# Or locally:
#   ./install.sh --yes
# ============================================================================
set -euo pipefail

RAW_INSTALLER_URL="https://raw.githubusercontent.com/asteng88/c64u-antigravity-bridge/main/install_c64u_studio.py"

# Ensure Python 3 exists before invoking the standalone Python installer
if ! command -v python3 >/dev/null 2>&1; then
    echo "[C64U Studio] Python 3 not found — attempting to install python3 first..."
    if command -v dnf >/dev/null 2>&1; then
        sudo dnf install -y python3 python3-tkinter
    elif command -v apt-get >/dev/null 2>&1; then
        sudo apt-get update && sudo apt-get install -y python3 python3-tk python3-venv
    elif command -v pacman >/dev/null 2>&1; then
        sudo pacman -S --needed --noconfirm python tk
    elif command -v zypper >/dev/null 2>&1; then
        sudo zypper install -y python3 python3-tk
    elif command -v brew >/dev/null 2>&1; then
        brew install python@3.13 python-tk@3.13
    else
        echo "[C64U Studio] ERROR: Please install Python 3.10+ and re-run this script." >&2
        exit 1
    fi
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || pwd)"
if [ -f "$SCRIPT_DIR/install_c64u_studio.py" ]; then
    exec python3 "$SCRIPT_DIR/install_c64u_studio.py" "$@"
fi

TMP_SCRIPT="$(mktemp /tmp/install_c64u_studio.XXXXXX.py)"
trap 'rm -f "$TMP_SCRIPT"' EXIT
curl -fsSL "$RAW_INSTALLER_URL" -o "$TMP_SCRIPT"
exec python3 "$TMP_SCRIPT" "$@"
