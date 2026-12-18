"""
Rich in-app Markdown User Manual viewer for C64U Studio.

Renders ``USER_MANUAL.md`` with styled headings, inline code, fenced code blocks,
aligned tables, callout quotes, clickable Table of Contents navigation, text search,
and inline scaled PNG screenshots (via Pillow) — following either Modern Mode or
Classic Retro C64 Mode styling automatically.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from typing import Any, List, Optional, Tuple

try:
    from PIL import Image, ImageTk

    HAS_PIL = True
except Exception:
    HAS_PIL = False

from .modern_ui import HAS_MODERNTTK, ModalStyle, is_modern_ui, mtk
from .platform_ui import default_mono_font, default_ui_font


_MD_IMG_RE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")
_HTML_IMG_RE = re.compile(r'<img\s+[^>]*src=["\']([^"\']+)["\'][^>]*>', re.IGNORECASE)
_HTML_ALT_RE = re.compile(r'alt=["\']([^"\']*)["\']', re.IGNORECASE)
_INLINE_TOKEN_RE = re.compile(
    r"(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[([^\]]+)\]\(([^)]+)\))"
)


def find_user_manual_path() -> Optional[Path]:
    """Locate USER_MANUAL.md in a frozen bundle, repository root, or working directory."""
    candidates: List[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "USER_MANUAL.md")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "USER_MANUAL.md")
    candidates.extend(
        [
            Path(__file__).resolve().parents[2] / "USER_MANUAL.md",
            Path(__file__).resolve().parents[1] / "USER_MANUAL.md",
            Path.cwd() / "USER_MANUAL.md",
        ]
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


class UserManualWindow:
    """Interactive Markdown User Manual viewer with TOC sidebar and embedded screenshots."""

    MAX_IMG_WIDTH = 760

    def __init__(self, parent: Any, manual_path: Optional[Path] = None) -> None:
        self.parent = parent
        self.manual_path = manual_path or find_user_manual_path()
        self.dlg: Optional[tk.Toplevel] = None
        self.toc_list: Optional[tk.Listbox] = None
        self.text: Optional[tk.Text] = None
        self.search_var: Optional[tk.StringVar] = None
        self.search_entry: Any = None
        self.close_btn: Any = None
        self.open_ext_btn: Any = None
        self._toc_marks: List[str] = []
        self._photo_refs: List[Any] = []
        self._search_pos: str = "1.0"
        self.loaded_image_count: int = 0

    def show_tk(self) -> tk.Toplevel:
        if self.dlg is not None:
            try:
                if self.dlg.winfo_exists():
                    self.dlg.lift()
                    self.dlg.focus_force()
                    return self.dlg
            except tk.TclError:
                pass

        retro_t = getattr(self.parent, "_retro_theme_dict", None)
        t = retro_t() if callable(retro_t) else {
            "border_idle": "#6C5EB5",
            "paper": "#352879",
            "ink": "#FFFFFF",
            "accent": "#70A4B2",
            "accent_bright": "#B8C76F",
            "panel_bg": "#241B58",
            "editor_bg": "#1A1342",
            "input_bg": "#1A1342",
            "input_fg": "#FFFFFF",
            "button_bg": "#50459B",
            "button_fg": "#FFFFFF",
            "cyan": "#70A4B2",
            "font_family": "Courier New",
        }
        ms = ModalStyle(self.parent, t)
        modern = ms.is_modern

        dlg = tk.Toplevel(self.parent.root)
        self.dlg = dlg
        if hasattr(self.parent, "_apply_application_icon"):
            self.parent._apply_application_icon(dlg)

        scr_w = max(800, dlg.winfo_screenwidth())
        scr_h = max(600, dlg.winfo_screenheight())
        win_w = min(1220, scr_w - 80)
        win_h = min(820, scr_h - 90)

        ms.configure_window(
            dlg,
            title="C64U Studio — Complete User Manual"
            if modern
            else "C64U STUDIO // COMPLETE USER MANUAL",
            geometry=f"{win_w}x{win_h}",
            minsize=(820, 560),
        )
        dlg._preferred_size = (win_w, win_h)

        # Colors & fonts
        if modern and HAS_MODERNTTK:
            pal = mtk.ThemeManager.instance().palette
            bg_main = pal.bg
            bg_surface = pal.surface
            bg_alt = pal.surface_alt
            fg_text = pal.fg
            fg_muted = pal.fg_muted
            fg_accent = pal.primary
            fg_h2 = pal.info
            fg_code = pal.success
            border_col = pal.border
            body_font = (default_ui_font(), 10)
            mono_font = (default_mono_font(), 9)
        else:
            bg_main = str(t["paper"])
            bg_surface = str(t["panel_bg"])
            bg_alt = str(t["editor_bg"])
            fg_text = str(t["ink"])
            fg_muted = str(t.get("panel_fg", t["cyan"]))
            fg_accent = str(t["accent_bright"])
            fg_h2 = str(t["cyan"])
            fg_code = str(t["accent_bright"])
            border_col = str(t["accent"])
            ff = str(t.get("font_family", "Courier New"))
            body_font = (ff, 9)
            mono_font = (ff, 9)

        # Header + Search Toolbar
        pad_x = 16 if modern else 12
        top_bar = ms.frame(dlg, surface="bg")
        top_bar.pack(fill=tk.X, padx=pad_x, pady=(12, 8))

        ms.label(
            top_bar,
            text="C64U Studio User Manual" if modern else "[ C64U STUDIO — COMPLETE USER MANUAL ]",
            surface="bg",
            bold=True,
            font_size_delta=4,
            retro_fg_key="accent_bright",
            retro_size=11,
        ).pack(side=tk.LEFT)

        self.search_var = tk.StringVar(master=dlg, value="")

        def _do_find(_event: Any = None) -> None:
            if self.text is None or self.search_var is None:
                return
            needle = self.search_var.get().strip()
            self.text.tag_remove("search_hit", "1.0", tk.END)
            if not needle:
                return
            idx = self.text.search(needle, self._search_pos, stopindex=tk.END, nocase=True)
            if not idx:
                idx = self.text.search(needle, "1.0", stopindex=tk.END, nocase=True)
            if idx:
                end_idx = f"{idx}+{len(needle)}c"
                self.text.tag_add("search_hit", idx, end_idx)
                self.text.see(idx)
                self._search_pos = end_idx

        self.close_btn = ms.button(
            top_bar,
            text="CLOSE [ESC]",
            modern_text="Close",
            command=dlg.destroy,
            role="secondary",
            height=30,
            padx=12,
        )
        self.close_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.open_ext_btn = ms.button(
            top_bar,
            text="OPEN .MD FILE",
            modern_text="Open .md File",
            icon="external_link",
            command=self._open_external,
            role="info",
            height=30,
            padx=12,
        )
        self.open_ext_btn.pack(side=tk.RIGHT, padx=(6, 0))

        find_btn = ms.button(
            top_bar,
            text="FIND",
            modern_text="Find",
            icon="search",
            command=_do_find,
            role="primary",
            height=30,
            padx=10,
        )
        find_btn.pack(side=tk.RIGHT, padx=(4, 0))

        self.search_entry = ms.entry(
            top_bar,
            textvariable=self.search_var,
            placeholder="Find in manual (Ctrl+F)...",
            width=210 if modern else 22,
            height=30,
        )
        self.search_entry.pack(side=tk.RIGHT, padx=(8, 0))
        try:
            inner_e = getattr(self.search_entry, "_entry", self.search_entry)
            inner_e.bind("<Return>", _do_find)
        except Exception:
            pass

        # Main Split Body: Left TOC Sidebar + Right Rendered Manual
        body = ms.frame(dlg, surface="bg")
        body.pack(fill=tk.BOTH, expand=True, padx=pad_x, pady=(0, 12))

        toc_wrap = tk.Frame(
            body,
            bg=bg_surface,
            highlightthickness=1,
            highlightbackground=border_col,
            width=295,
        )
        toc_wrap.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        toc_wrap.pack_propagate(False)

        tk.Label(
            toc_wrap,
            text="CONTENTS" if not modern else "Table of Contents",
            font=(body_font[0], body_font[1], "bold"),
            bg=bg_surface,
            fg=fg_accent,
            anchor="w",
            padx=10,
            pady=8,
        ).pack(fill=tk.X)

        toc_inner = tk.Frame(toc_wrap, bg=bg_surface)
        toc_inner.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 6))

        toc_sb = ms.scrollbar(toc_inner)
        toc_sb.pack(side=tk.RIGHT, fill=tk.Y)

        self.toc_list = tk.Listbox(
            toc_inner,
            bg=bg_surface,
            fg=fg_text,
            selectbackground=fg_accent,
            selectforeground="#000000" if not modern else "#FFFFFF",
            activestyle="none",
            borderwidth=0,
            highlightthickness=0,
            font=(body_font[0], max(8, body_font[1] - 1)),
            yscrollcommand=toc_sb.set,
            cursor="hand2",
        )
        self.toc_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        toc_sb.config(command=self.toc_list.yview)

        def _on_toc_select(_event: Any = None) -> None:
            if self.toc_list is None or self.text is None:
                return
            sel = self.toc_list.curselection()
            if not sel:
                return
            idx = int(sel[0])
            if 0 <= idx < len(self._toc_marks):
                self.text.see(self._toc_marks[idx])

        self.toc_list.bind("<<ListboxSelect>>", _on_toc_select)

        # Right Document Viewport
        doc_wrap = tk.Frame(
            body,
            bg=bg_alt,
            highlightthickness=1,
            highlightbackground=border_col,
        )
        doc_wrap.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        doc_sb = ms.scrollbar(doc_wrap)
        doc_sb.pack(side=tk.RIGHT, fill=tk.Y)

        self.text = tk.Text(
            doc_wrap,
            wrap="word",
            bg=bg_alt,
            fg=fg_text,
            font=body_font,
            borderwidth=0,
            highlightthickness=0,
            padx=22,
            pady=16,
            spacing1=2,
            spacing2=2,
            spacing3=4,
            yscrollcommand=doc_sb.set,
        )
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        doc_sb.config(command=self.text.yview)

        # Configure rich typography tags
        self.text.tag_configure("h1", font=(body_font[0], 18, "bold"), foreground=fg_accent, spacing1=10, spacing3=8)
        self.text.tag_configure("h2", font=(body_font[0], 14, "bold"), foreground=fg_h2, spacing1=14, spacing3=6)
        self.text.tag_configure("h3", font=(body_font[0], 11, "bold"), foreground=fg_accent, spacing1=10, spacing3=4)
        self.text.tag_configure("bold", font=(body_font[0], body_font[1], "bold"), foreground=fg_text)
        self.text.tag_configure("italic", font=(body_font[0], body_font[1], "italic"), foreground=fg_muted)
        self.text.tag_configure("code", font=mono_font, foreground=fg_code, background=bg_surface)
        self.text.tag_configure("code_block", font=mono_font, foreground=fg_code, background=bg_surface, lmargin1=16, lmargin2=16, spacing1=1, spacing3=1)
        self.text.tag_configure("quote", font=(body_font[0], body_font[1], "italic"), foreground=fg_muted, background=bg_surface, lmargin1=18, lmargin2=18, spacing1=4, spacing3=4)
        self.text.tag_configure("bullet", lmargin1=18, lmargin2=32)
        self.text.tag_configure("table_hdr", font=(mono_font[0], mono_font[1], "bold"), foreground=fg_accent, background=bg_surface, lmargin1=10, lmargin2=10)
        self.text.tag_configure("table_row", font=mono_font, foreground=fg_text, lmargin1=10, lmargin2=10)
        self.text.tag_configure("rule", foreground=border_col, spacing1=6, spacing3=6)
        self.text.tag_configure("img_wrap", justify="center", spacing1=8, spacing3=4)
        self.text.tag_configure("caption", font=(body_font[0], max(8, body_font[1] - 1), "italic"), foreground=fg_muted, justify="center", spacing3=10)
        self.text.tag_configure("search_hit", background="#D9A021", foreground="#000000")

        self._render_manual()
        self.text.configure(state="disabled")

        def _focus_search(_event: Any = None) -> str:
            try:
                inner_e = getattr(self.search_entry, "_entry", self.search_entry)
                inner_e.focus_set()
                inner_e.select_range(0, tk.END)
            except Exception:
                pass
            return "break"

        dlg.bind("<Control-f>", _focus_search)
        dlg.bind("<Control-F>", _focus_search)
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        return dlg

    def _open_external(self) -> None:
        if self.manual_path is None or not self.manual_path.exists():
            return
        try:
            if sys.platform == "win32":
                os.startfile(str(self.manual_path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(self.manual_path)])
            else:
                subprocess.Popen(["xdg-open", str(self.manual_path)])
        except Exception:
            pass

    def _insert_inline(self, text_str: str, base_tags: Tuple[str, ...] = ()) -> None:
        assert self.text is not None
        pos = 0
        for m in _INLINE_TOKEN_RE.finditer(text_str):
            if m.start() > pos:
                self.text.insert(tk.END, text_str[pos : m.start()], base_tags)
            tok = m.group(0)
            if tok.startswith("`") and tok.endswith("`"):
                self.text.insert(tk.END, tok[1:-1], (*base_tags, "code"))
            elif tok.startswith("**") and tok.endswith("**"):
                self.text.insert(tk.END, tok[2:-2], (*base_tags, "bold"))
            elif tok.startswith("*") and tok.endswith("*"):
                self.text.insert(tk.END, tok[1:-1], (*base_tags, "italic"))
            elif m.group(2) is not None:
                # Markdown link [label](url) -> render clean label
                self.text.insert(tk.END, m.group(2), (*base_tags, "bold"))
            else:
                self.text.insert(tk.END, tok, base_tags)
            pos = m.end()
        if pos < len(text_str):
            self.text.insert(tk.END, text_str[pos:], base_tags)

    def _embed_image(self, rel_src: str, caption: str) -> None:
        assert self.text is not None
        if not HAS_PIL or self.manual_path is None:
            self.text.insert(tk.END, f"[Screenshot: {caption or rel_src}]\n", ("caption",))
            return
        img_path = (self.manual_path.parent / rel_src).resolve()
        if not img_path.is_file():
            self.text.insert(tk.END, f"[Screenshot not found: {rel_src}]\n", ("caption",))
            return
        try:
            with Image.open(img_path) as raw:
                w, h = raw.size
                if w > self.MAX_IMG_WIDTH:
                    scale = self.MAX_IMG_WIDTH / float(w)
                    resized = raw.resize(
                        (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                        Image.Resampling.LANCZOS,
                    )
                else:
                    resized = raw.copy()
                photo = ImageTk.PhotoImage(resized, master=self.dlg)
            self._photo_refs.append(photo)
            self.loaded_image_count += 1
            self.text.insert(tk.END, "\n", ("img_wrap",))
            self.text.image_create(tk.END, image=photo)
            self.text.insert(tk.END, "\n", ("img_wrap",))
            if caption:
                self.text.insert(tk.END, f"{caption}\n", ("caption",))
        except Exception:
            self.text.insert(tk.END, f"[Screenshot: {caption or rel_src}]\n", ("caption",))

    def _flush_table(self, rows: List[List[str]]) -> None:
        assert self.text is not None
        if not rows:
            return
        ncols = max(len(r) for r in rows)
        cleaned: List[List[str]] = []
        for r in rows:
            padded = [re.sub(r"[`*]", "", c).strip() for c in r]
            while len(padded) < ncols:
                padded.append("")
            cleaned.append(padded)
        widths = [
            min(44, max(len(r[c]) for r in cleaned))
            for c in range(ncols)
        ]
        for row_idx, r in enumerate(cleaned):
            line = " | ".join(r[c][: widths[c]].ljust(widths[c]) for c in range(ncols))
            tag = "table_hdr" if row_idx == 0 else "table_row"
            self.text.insert(tk.END, f" {line} \n", (tag,))
            if row_idx == 0:
                sep = "-+-".join("-" * widths[c] for c in range(ncols))
                self.text.insert(tk.END, f" {sep} \n", ("rule",))
        self.text.insert(tk.END, "\n")

    def _render_manual(self) -> None:
        assert self.text is not None and self.toc_list is not None
        self._toc_marks.clear()
        self._photo_refs.clear()
        self.loaded_image_count = 0
        self.toc_list.delete(0, tk.END)

        if self.manual_path is None or not self.manual_path.is_file():
            self.text.insert(
                tk.END,
                "USER_MANUAL.md was not found in the workspace directory.\n",
                ("h2",),
            )
            return

        raw_lines = self.manual_path.read_text(encoding="utf-8", errors="replace").splitlines()
        in_code = False
        table_buf: List[List[str]] = []
        mark_counter = 0

        for line in raw_lines:
            stripped = line.strip()

            # Flush pending table if line is not a table row
            if table_buf and not stripped.startswith("|"):
                self._flush_table(table_buf)
                table_buf.clear()

            # Fenced code blocks
            if stripped.startswith("```"):
                in_code = not in_code
                if not in_code:
                    self.text.insert(tk.END, "\n")
                continue
            if in_code:
                self.text.insert(tk.END, f"{line}\n", ("code_block",))
                continue

            # Skip wrapper HTML <p ...> / </p>
            if stripped.lower() in ("<p align=\"center\">", "<p>", "</p>"):
                continue

            # HTML <img> tag
            html_img = _HTML_IMG_RE.search(stripped)
            if html_img:
                src = html_img.group(1).strip()
                alt_m = _HTML_ALT_RE.search(stripped)
                alt = alt_m.group(1).strip() if alt_m else ""
                self._embed_image(src, alt)
                continue

            # Markdown ![alt](path)
            md_img = _MD_IMG_RE.match(stripped)
            if md_img:
                self._embed_image(md_img.group(2).strip(), md_img.group(1).strip())
                continue

            # Horizontal rule
            if stripped in ("---", "***", "___"):
                self.text.insert(tk.END, "─" * 78 + "\n", ("rule",))
                continue

            # Markdown table row
            if stripped.startswith("|") and stripped.endswith("|"):
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                # Skip separator rows like | :--- | :---: |
                if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
                    continue
                table_buf.append(cells)
                continue

            # Headings
            if stripped.startswith("# "):
                title = stripped[2:].strip()
                mark_name = f"toc_{mark_counter}"
                mark_counter += 1
                self.text.mark_set(mark_name, tk.END)
                self.text.mark_gravity(mark_name, tk.LEFT)
                self._toc_marks.append(mark_name)
                self.toc_list.insert(tk.END, title)
                self.text.insert(tk.END, f"{title}\n", ("h1",))
                continue

            if stripped.startswith("## "):
                title = stripped[3:].strip()
                mark_name = f"toc_{mark_counter}"
                mark_counter += 1
                self.text.mark_set(mark_name, tk.END)
                self.text.mark_gravity(mark_name, tk.LEFT)
                self._toc_marks.append(mark_name)
                self.toc_list.insert(tk.END, f"  {title}")
                self.text.insert(tk.END, f"{title}\n", ("h2",))
                continue

            if stripped.startswith("### "):
                title = stripped[4:].strip()
                self.text.insert(tk.END, f"{title}\n", ("h3",))
                continue

            # Blockquotes
            if stripped.startswith("> "):
                self._insert_inline(stripped[2:].strip(), ("quote",))
                self.text.insert(tk.END, "\n", ("quote",))
                continue

            # Bullet / Numbered lists
            if stripped.startswith("- ") or stripped.startswith("* "):
                self.text.insert(tk.END, "• ", ("bullet", "bold"))
                self._insert_inline(stripped[2:].strip(), ("bullet",))
                self.text.insert(tk.END, "\n", ("bullet",))
                continue

            num_m = re.match(r"^(\d+\.)\s+(.*)$", stripped)
            if num_m:
                self.text.insert(tk.END, f"{num_m.group(1)} ", ("bullet", "bold"))
                self._insert_inline(num_m.group(2).strip(), ("bullet",))
                self.text.insert(tk.END, "\n", ("bullet",))
                continue

            # Blank line
            if not stripped:
                self.text.insert(tk.END, "\n")
                continue

            # Normal prose paragraph
            self._insert_inline(stripped)
            self.text.insert(tk.END, "\n")

        if table_buf:
            self._flush_table(table_buf)
