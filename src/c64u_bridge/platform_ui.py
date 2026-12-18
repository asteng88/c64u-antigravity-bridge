"""
Cross-platform UI, font, windowing, mousewheel, and clipboard helpers for C64U Studio.

Ensures seamless native behavior across Windows, Linux (Fedora 45 X11 & Wayland),
and macOS without leaking Windows-only Tk quirks (such as ``state("zoomed")`` or
``Segoe UI`` / ``Consolas`` font assumptions).
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tkinter as tk
from typing import Any, Callable, Optional


def default_ui_font() -> str:
    """Return the preferred crisp sans-serif UI font family for the host OS."""
    if sys.platform == "win32":
        return "Segoe UI"
    if sys.platform == "darwin":
        return "Helvetica Neue"
    return "DejaVu Sans"


def default_mono_font() -> str:
    """Return the preferred crisp monospace code font family for the host OS."""
    if sys.platform == "win32":
        return "Consolas"
    if sys.platform == "darwin":
        return "Menlo"
    return "DejaVu Sans Mono"


def maximize_window(win: tk.Misc) -> None:
    """
    Maximize a Tk root or Toplevel window safely on Windows, Linux (X11/Wayland), and macOS.

    Avoids ``tk.TclError: bad argument "zoomed"`` on Linux X11/Wayland where Tk uses
    ``attributes("-zoomed", True)`` instead of ``state("zoomed")``.
    """
    if sys.platform == "win32":
        try:
            win.state("zoomed")  # type: ignore[attr-defined]
            return
        except tk.TclError:
            pass
    elif sys.platform.startswith("linux"):
        try:
            win.attributes("-zoomed", True)  # type: ignore[attr-defined]
            return
        except tk.TclError:
            pass
    elif sys.platform == "darwin":
        try:
            win.state("zoomed")  # type: ignore[attr-defined]
            return
        except tk.TclError:
            pass

    # Portable geometry fallback for window managers that do not support zoomed state
    try:
        sw = max(1024, int(win.winfo_screenwidth()))
        sh = max(720, int(win.winfo_screenheight()) - 60)
        win.geometry(f"{sw}x{sh}+0+0")  # type: ignore[attr-defined]
    except Exception:
        pass


def wheel_delta_units(event: tk.Event) -> int:
    """
    Normalize Tk mousewheel events across Windows, macOS, and Linux X11/Wayland.

    Returns negative integer for scrolling UP and positive integer for scrolling DOWN
    (matching ``widget.yview_scroll(units, "units")``).
    """
    num = getattr(event, "num", None)
    if num == 4:
        return -3
    if num == 5:
        return 3
    delta = int(getattr(event, "delta", 0) or 0)
    if delta == 0:
        return 0
    if sys.platform == "darwin":
        return -delta
    step = int(-1 * (delta / 120))
    if step == 0:
        return -1 if delta > 0 else 1
    return step


def bind_mousewheel(widget: tk.Misc, callback: Callable[[tk.Event], Any], *, bind_all: bool = False) -> None:
    """Bind cross-platform mousewheel events (``<MouseWheel>`` + Linux ``<Button-4>/<Button-5>``)."""
    binder = widget.bind_all if bind_all else widget.bind
    binder("<MouseWheel>", callback)
    binder("<Button-4>", callback)
    binder("<Button-5>", callback)


def grab_clipboard_image() -> Optional[Any]:
    """
    Retrieve a PIL Image from the system clipboard across Windows, macOS, and Linux (Wayland & X11).

    Returns a ``PIL.Image.Image`` instance or ``None`` if no image is on the clipboard.
    """
    try:
        from PIL import Image, ImageGrab
    except Exception:
        return None

    # 1. Standard Pillow grabclipboard (Windows, macOS, and Linux with wl-paste/xclip)
    try:
        grabbed = ImageGrab.grabclipboard()
        if isinstance(grabbed, Image.Image):
            return grabbed
        if isinstance(grabbed, list) and grabbed:
            first = grabbed[0]
            if isinstance(first, str) and os.path.isfile(first):
                with Image.open(first) as opened:
                    return opened.copy()
    except Exception:
        pass

    # 2. Explicit Linux Wayland (`wl-paste`) and X11 (`xclip`) fallback
    if sys.platform.startswith("linux"):
        cmds = []
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
            cmds.append(["wl-paste", "--no-newline", "--type", "image/png"])
            cmds.append(["wl-paste", "--no-newline", "--type", "image/bmp"])
        if shutil.which("xclip"):
            cmds.append(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"])
        if shutil.which("wl-paste") and not os.environ.get("WAYLAND_DISPLAY"):
            cmds.append(["wl-paste", "--no-newline", "--type", "image/png"])

        for cmd in cmds:
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=4)
                if proc.returncode == 0 and proc.stdout:
                    with Image.open(io.BytesIO(proc.stdout)) as opened:
                        return opened.copy()
            except Exception:
                continue

    return None


def copy_text_to_clipboard(text: str) -> bool:
    """Copy plain UTF-8 text to the OS clipboard across Windows, macOS, and Linux (Wayland/X11)."""
    if sys.platform == "win32":
        try:
            subprocess.run(["clip"], input=text.encode("utf-16le"), check=True)
            return True
        except Exception:
            return False
    if sys.platform == "darwin":
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
            return True
        except Exception:
            return False

    # Linux: prefer Wayland `wl-copy` when on Wayland, then X11 `xclip` / `xsel`
    candidates = []
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        candidates.append(["wl-copy"])
    if shutil.which("xclip"):
        candidates.append(["xclip", "-selection", "clipboard"])
    if shutil.which("xsel"):
        candidates.append(["xsel", "--clipboard", "--input"])
    if shutil.which("wl-copy") and not os.environ.get("WAYLAND_DISPLAY"):
        candidates.append(["wl-copy"])

    for cmd in candidates:
        try:
            subprocess.run(cmd, input=text.encode("utf-8"), check=True, timeout=4)
            return True
        except Exception:
            continue
    return False
