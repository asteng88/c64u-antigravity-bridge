"""
Dual-style GitHub Releases Auto-Update Dialog for C64U Studio.

Mirrors SignalWin's ``UpdateDialog`` experience while adapting automatically to
C64U Studio's active UI style (ModernTtk Fluent or Classic Retro C64 Mode):
- Displays Current vs. Latest version badges and asset size
- Renders GitHub Release Notes in a scrollable viewer
- Streams verified HTTPS downloads with live progress bar & cancellation
- Supports 1-click ``Download & Install`` (in-place replacement + relaunch) for
  compiled Windows/Linux/macOS executables, or ``Open Release Page`` in source mode
- Persists ``Skip Version`` into ``studio_settings.json``
"""
from __future__ import annotations

import tempfile
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from typing import Any, Callable, Optional

from .modern_ui import HAS_MODERNTTK, ModalStyle, StudioBadge, mtk
from .updater import (
    GITHUB_RELEASES_PAGE,
    ReleaseInfo,
    download_update_asset,
    is_frozen_executable,
    relaunch_executable,
    replace_executable_in_place,
)
from .version import APP_VERSION


def _fmt_mb(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0 MB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class UpdateDialog:
    """Dialog presenting a new C64U Studio GitHub release with 1-click self-update."""

    def __init__(
        self,
        parent: Any,
        release: ReleaseInfo,
        *,
        on_skip_version: Optional[Callable[[str], None]] = None,
        on_prepare_relaunch: Optional[Callable[[], None]] = None,
    ) -> None:
        self.parent = parent
        self.release = release
        self._on_skip_version = on_skip_version
        self._on_prepare_relaunch = on_prepare_relaunch
        self._cancel_ev = threading.Event()
        self._downloading = False

        self.dlg: Optional[tk.Toplevel] = None
        self.status_lbl: Any = None
        self.install_btn: Any = None
        self.skip_btn: Any = None
        self.later_btn: Any = None
        self._pb: Any = None
        self._retro_pb_canvas: Optional[tk.Canvas] = None
        self._footer_frame: Any = None

    def show_tk(self) -> tk.Toplevel:
        retro_t = getattr(self.parent, "_retro_theme_dict", None)
        t = retro_t() if callable(retro_t) else {
            "border_idle": "#6C5EB5",
            "paper": "#352879",
            "ink": "#FFFFFF",
            "accent": "#70A4B2",
            "accent_bright": "#B8C76F",
            "panel_bg": "#241B58",
            "editor_bg": "#1A1342",
            "button_bg": "#50459B",
            "button_fg": "#FFFFFF",
            "success": "#9AD284",
            "danger": "#9A6759",
            "cyan": "#70A4B2",
            "font_family": "Courier New",
        }
        ms = ModalStyle(self.parent, t)
        modern = ms.is_modern

        dlg = tk.Toplevel(self.parent.root)
        self.dlg = dlg
        if hasattr(self.parent, "_apply_application_icon"):
            self.parent._apply_application_icon(dlg)

        ms.configure_window(
            dlg,
            title=f"Update Available — C64U Studio v{self.release.version}"
            if modern
            else f"UPDATE AVAILABLE // C64U STUDIO v{self.release.version}",
            geometry="600x480",
            minsize=(500, 380),
        )
        dlg._preferred_size = (600, 480)

        pad_x = 16 if modern else 12
        outer = ms.frame(dlg, surface="bg")
        outer.pack(fill=tk.BOTH, expand=True, padx=pad_x, pady=12)

        # Header
        hdr = ms.frame(outer, surface="bg")
        hdr.pack(fill=tk.X, pady=(0, 8))
        ms.label(
            hdr,
            text="A new version of C64U Studio is available"
            if modern
            else f"[ NEW VERSION AVAILABLE: C64U STUDIO v{self.release.version} ]",
            surface="bg",
            bold=True,
            font_size_delta=3,
            retro_fg_key="accent_bright",
            retro_size=10,
        ).pack(anchor="w")

        ver_row = ms.frame(hdr, surface="bg")
        ver_row.pack(fill=tk.X, pady=(6, 0))
        if modern and HAS_MODERNTTK:
            StudioBadge(ver_row, text=f"Current: v{APP_VERSION}", bootstyle="secondary-subtle").pack(
                side=tk.LEFT, padx=(0, 6)
            )
            StudioBadge(ver_row, text=f"Latest: v{self.release.version}", bootstyle="success-subtle").pack(
                side=tk.LEFT, padx=(0, 8)
            )
            if self.release.asset_size > 0:
                ms.label(
                    ver_row,
                    text=_fmt_mb(self.release.asset_size),
                    surface="bg",
                    muted=True,
                    font_size_delta=-1,
                ).pack(side=tk.LEFT)
        else:
            size_txt = f"  •  {_fmt_mb(self.release.asset_size)}" if self.release.asset_size > 0 else ""
            ms.label(
                ver_row,
                text=f"CURRENT: v{APP_VERSION}   -->   LATEST: v{self.release.version}{size_txt}",
                surface="bg",
                retro_fg_key="cyan",
                retro_size=8,
            ).pack(side=tk.LEFT)

        # Release notes box
        notes_outer, notes_body = ms.card(
            outer,
            title=self.release.name or f"C64U Studio {self.release.tag_name}",
            padding=10,
        )
        notes_outer.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        notes_wrap = ms.frame(notes_body, surface="surface")
        notes_wrap.pack(fill=tk.BOTH, expand=True)
        sb = ms.scrollbar(notes_wrap)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        notes_box = ms.textbox(notes_wrap, font_size=9, wrap="word", yscrollcommand=sb.set)
        notes_box.configure(height=10)
        notes_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=notes_box.yview)
        notes_box.insert("1.0", self.release.body.strip() or "Includes new features, bug fixes, and improvements.")
        notes_box.configure(state="disabled")

        can_self_update = is_frozen_executable() and bool(self.release.asset_url)
        default_status = (
            "Click 'Download & Install' to verify SHA-256, update automatically, and restart C64U Studio."
            if can_self_update
            else "Download the latest C64U Studio release from GitHub Releases or run the standalone installer."
        )
        self.status_lbl = ms.label(
            outer,
            text=default_status,
            surface="bg",
            muted=True,
            font_size_delta=-1,
            retro_fg_key="ink",
            retro_size=8,
            wraplength=550,
            justify=tk.LEFT,
            anchor="w",
        )
        self.status_lbl.pack(fill=tk.X, pady=(0, 6))

        if modern and HAS_MODERNTTK and hasattr(mtk, "ProgressBar"):
            self._pb = mtk.ProgressBar(outer, value=0.0, bootstyle="primary", show_percent=True, width=550)
        else:
            self._retro_pb_canvas = tk.Canvas(
                outer,
                height=18,
                bg=str(t["editor_bg"]),
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
            )

        # Footer action bar
        foot = ms.frame(outer, surface="bg")
        foot.pack(fill=tk.X, pady=(4, 0))
        self._footer_frame = foot

        self.skip_btn = ms.button(
            foot,
            text="SKIP VERSION",
            modern_text="Skip Version",
            icon="close",
            command=self._skip_version,
            role="secondary",
            variant="ghost",
            height=30,
            padx=10,
        )
        self.skip_btn.pack(side=tk.LEFT)

        ms.button(
            foot,
            text="GITHUB RELEASES",
            modern_text="GitHub Releases",
            icon="external_link",
            command=lambda: webbrowser.open(self.release.html_url or GITHUB_RELEASES_PAGE),
            role="info",
            variant="ghost",
            height=30,
            padx=10,
        ).pack(side=tk.LEFT, padx=(6, 0))

        self.install_btn = ms.button(
            foot,
            text="DOWNLOAD & INSTALL" if can_self_update else "OPEN RELEASE PAGE",
            modern_text="Download & Install" if can_self_update else "Open Release Page",
            icon="cloud_download" if can_self_update else "external_link",
            command=self._start_install if can_self_update else self._open_release_page,
            role="primary",
            height=32,
            padx=14,
        )
        self.install_btn.pack(side=tk.RIGHT)

        self.later_btn = ms.button(
            foot,
            text="LATER",
            modern_text="Later",
            command=self._on_close,
            role="secondary",
            variant="outline",
            height=32,
            padx=12,
        )
        self.later_btn.pack(side=tk.RIGHT, padx=(0, 8))

        dlg.protocol("WM_DELETE_WINDOW", self._on_close)
        dlg.bind("<Escape>", lambda _e: self._on_close())
        return dlg

    def _safe_after(self, fn: Callable[[], None]) -> None:
        if self.dlg is None:
            return
        try:
            if self.dlg.winfo_exists():
                self.dlg.after(0, fn)
        except tk.TclError:
            pass

    def _open_release_page(self) -> None:
        webbrowser.open(self.release.html_url or GITHUB_RELEASES_PAGE)
        if self.dlg is not None and self.dlg.winfo_exists():
            self.dlg.destroy()

    def _skip_version(self) -> None:
        if self._on_skip_version is not None:
            self._on_skip_version(self.release.version)
        if self.dlg is not None and self.dlg.winfo_exists():
            self.dlg.destroy()

    def _on_close(self) -> None:
        if self._downloading:
            self._cancel_ev.set()
        if self.dlg is not None and self.dlg.winfo_exists():
            self.dlg.destroy()

    def _set_btn_state(self, btn: Any, *, text: Optional[str] = None, state: Optional[str] = None) -> None:
        if btn is None:
            return
        try:
            if hasattr(btn, "configure_button"):
                kw: dict[str, Any] = {}
                if text is not None:
                    kw["text"] = text
                if state is not None:
                    kw["state"] = state
                btn.configure_button(**kw)
            else:
                kw2: dict[str, Any] = {}
                if text is not None:
                    kw2["text"] = text
                if state is not None:
                    kw2["state"] = state
                btn.configure(**kw2)
        except Exception:
            pass

    def _start_install(self) -> None:
        if self._downloading or not self.release.asset_url:
            return
        self._downloading = True
        self._cancel_ev.clear()
        self._set_btn_state(self.install_btn, text="Downloading...", state="disabled")
        self._set_btn_state(self.skip_btn, state="disabled")
        self._set_btn_state(self.later_btn, text="Cancel")

        if self._pb is not None:
            self._pb.pack(fill=tk.X, pady=(0, 8), before=self._footer_frame)
        elif self._retro_pb_canvas is not None:
            self._retro_pb_canvas.pack(fill=tk.X, pady=(0, 8), before=self._footer_frame)

        asset_name = self.release.asset_name or "C64U-Studio"
        if self.status_lbl is not None:
            self.status_lbl.configure(text=f"Downloading {asset_name}...")

        asset_url = self.release.asset_url
        exp_size = self.release.asset_size
        exp_sha = self.release.asset_sha256

        def _worker() -> None:
            tmp_dir = Path(tempfile.gettempdir()) / "C64UStudioUpdate"
            dest = tmp_dir / asset_name
            try:
                def _prog(done: int, total: int) -> None:
                    pct = (done * 100.0 / total) if total > 0 else 0.0
                    txt = (
                        f"Downloading {asset_name} — {_fmt_mb(done)} / {_fmt_mb(total)}"
                        if total > 0
                        else f"Downloading... {_fmt_mb(done)}"
                    )
                    self._safe_after(lambda p=pct, t_msg=txt: self._set_progress(p, t_msg))

                download_update_asset(
                    asset_url,
                    dest,
                    expected_size=exp_size,
                    expected_sha256=exp_sha,
                    cancel_event=self._cancel_ev,
                    on_progress=_prog,
                )
                self._safe_after(lambda: self._finish_install(dest))
            except Exception as exc:
                err_msg = str(exc)
                self._safe_after(lambda m=err_msg: self._on_error(m))

        threading.Thread(target=_worker, name="c64u-studio-updater", daemon=True).start()

    def _set_progress(self, pct: float, status: str) -> None:
        if self.dlg is None or not self.dlg.winfo_exists():
            return
        clamped = max(0.0, min(100.0, pct))
        try:
            if self._pb is not None:
                self._pb.set(clamped)
            elif self._retro_pb_canvas is not None:
                c = self._retro_pb_canvas
                w = max(200, c.winfo_width())
                c.delete("all")
                c.create_rectangle(0, 0, int(w * clamped / 100.0), 18, fill="#9AD284", outline="")
                c.create_text(w // 2, 9, text=f"{clamped:.0f}%", fill="#FFFFFF", font=("Courier New", 8, "bold"))
            if self.status_lbl is not None:
                self.status_lbl.configure(text=status)
        except tk.TclError:
            pass

    def _on_error(self, message: str) -> None:
        if self.dlg is None or not self.dlg.winfo_exists():
            return
        self._downloading = False
        if self.status_lbl is not None:
            self.status_lbl.configure(text=f"Update failed: {message}")
        self._set_btn_state(self.install_btn, text="Retry Download", state="normal")
        self._set_btn_state(self.skip_btn, state="normal")
        self._set_btn_state(self.later_btn, text="Close")

    def _finish_install(self, downloaded_asset: Path) -> None:
        if self.dlg is None or not self.dlg.winfo_exists():
            return
        try:
            if self.status_lbl is not None:
                self.status_lbl.configure(text="Installing update and restarting C64U Studio...")
            self.dlg.update_idletasks()
            new_exe = replace_executable_in_place(downloaded_asset)
            if self._on_prepare_relaunch is not None:
                self._on_prepare_relaunch()
            relaunch_executable(new_exe)
            self.dlg.after(50, lambda: self.parent.root.destroy())
        except Exception as exc:
            self._on_error(str(exc))
