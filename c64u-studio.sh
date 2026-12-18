#!/usr/bin/env bash
# ============================================================================
# C64U STUDIO // Commodore 64 Ultimate Multi-Language IDE (Linux & macOS)
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

EXTRA_PYPATH="$SCRIPT_DIR/src"
if [ -d "$SCRIPT_DIR/../ModernTtk/modernttk" ]; then
    EXTRA_PYPATH="$EXTRA_PYPATH:$SCRIPT_DIR/../ModernTtk"
fi
export PYTHONPATH="${EXTRA_PYPATH}${PYTHONPATH:+:$PYTHONPATH}"

# 1. Prefer Linux/macOS virtual environment (.venv-linux or .venv)
for VENV_DIR in "$SCRIPT_DIR/.venv-linux" "$SCRIPT_DIR/.venv"; do
    if [ -x "$VENV_DIR/bin/python" ]; then
        exec "$VENV_DIR/bin/python" -m c64u_studio "$@"
    fi
done

# 2. Fallback to uv
if command -v uv >/dev/null 2>&1; then
    exec uv run python -m c64u_studio "$@"
fi

# 3. Fallback to system python3
if command -v python3 >/dev/null 2>&1; then
    exec python3 -m c64u_studio "$@"
fi

echo "[C64U Studio] ERROR: python3 was not found. Install Python 3.10+ and python3-tkinter." >&2
exit 1
