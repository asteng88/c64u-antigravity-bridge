"""
Native C64U Load Screen Studio Window for C64U Studio.

Provides a visual Commodore 64 Load Screen Generator powered by:
  - Antigravity's built-in Retro Arcade Illustrator (`image-generator` / Nano Banana)
  - Image Import & Clipboard Paste (`Ctrl+V`) + built-in 1980s Synthwave/Space backdrops
  - Real-time 1980s Metallic Chrome Title & Mathematically Exact Commodore Logo compositor
  - Perceptual CIELAB Koala Painter (160x200 `.kla`) & Hi-Res Bitmap (320x200 `.art`) converter
  - Live Cell-Clash Heatmap, Side-by-Side Comparison, CRT Scanlines, 1-Click DMA Run on C64U,
    Game Project export (`loading_scene.py`), and KickAssembler `.asm` transfer to the IDE editor.
"""

from __future__ import annotations

import re
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any, Optional

from PIL import Image, ImageGrab, ImageTk

from .compiler import CrossCompiler
from .load_screen import (
    ART_STYLE_PRESETS,
    C64_COLOR_NAMES,
    CHROME_STYLES,
    DITHER_MODES,
    LOGO_PLACEMENTS,
    TITLE_POSITIONS,
    LoadScreenConfig,
    LoadScreenResult,
    apply_crt_scanlines,
    convert_to_c64_load_screen,
    export_koala_scene_project,
    generate_ai_load_screen_artwork,
    generate_load_screen_asm,
    generate_procedural_retro_backdrop,
    render_clash_heatmap,
)
from .modern_ui import is_modern_ui, mtk
from .project import add_step, find_manifest


class LoadScreenStudioWindow:
    """First-class C64U Load Screen Generator window (ModernTtk)."""

    PREVIEW_W = 640
    PREVIEW_H = 400

    def __init__(self, parent: Any) -> None:
        self.parent = parent
        self.modern = True
        self.win: Optional[tk.Toplevel] = None
        self._source_image: Image.Image = generate_procedural_retro_backdrop("Synthwave Horizon")
        self._source_path: Optional[Path] = None
        self._last_result: Optional[LoadScreenResult] = None
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._recompute_after_id: Optional[str] = None
        self._ai_busy = False
        self._backdrop_cycle = 0

    def _palette(self) -> dict[str, str]:
        p = mtk.ThemeManager.instance().palette
        return {
            "bg": p.bg,
            "card": p.surface,
            "card_alt": getattr(p, "surface_alt", p.surface),
            "border": p.border,
            "fg": p.fg,
            "muted": p.fg_muted,
            "accent": p.primary,
            "accent_fg": "#FFFFFF",
            "success": p.success,
            "warn": p.warning,
            "danger": p.danger,
            "input_bg": p.input_bg,
            "font": "Segoe UI" if tk.TkVersion else "DejaVu Sans",
        }

    def _default_game_title(self) -> str:
        loaded = getattr(self.parent, "loaded_file", None)
        if loaded is not None:
            stem = loaded.stem
            if stem.lower() == "build" and loaded.parent.name:
                stem = loaded.parent.name
            cleaned = re.sub(r"[_\-]+", " ", stem).strip().upper()
            if cleaned and cleaned != "UNTITLED":
                return cleaned
        return "C64U STUDIO"

    def show(self) -> tk.Toplevel:
        if self.win is not None and self.win.winfo_exists():
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
            return self.win

        pal = self._palette()
        win = tk.Toplevel(self.parent.root)
        self.win = win
        if hasattr(self.parent, "_apply_application_icon"):
            self.parent._apply_application_icon(win)
        win.title("C64U Load Screen Studio — AI Retro Arcade Illustrator & Koala/Hi-Res Converter")
        win.configure(bg=pal["bg"])
        win.minsize(1060, 680)
        win.geometry("1180x760")

        # Tk state variables
        self.var_style = tk.StringVar(master=win, value="1980s Arcade Box Art")
        self.var_title = tk.StringVar(master=win, value=self._default_game_title())
        self.var_subtitle = tk.StringVar(master=win, value="PRESS FIRE TO PLAY")
        self.var_chrome = tk.StringVar(master=win, value="Classic 80s Chrome")
        self.var_title_pos = tk.StringVar(master=win, value="Top")
        self.var_logo = tk.StringVar(master=win, value="Top-Right")
        self.var_logo_label = tk.StringVar(master=win, value="COMMODORE 64")
        self.var_frame = tk.BooleanVar(master=win, value=False)
        self.var_mode = tk.StringVar(master=win, value="koala")
        self.var_dither = tk.StringVar(master=win, value="bayer")
        self.var_dither_str = tk.DoubleVar(master=win, value=0.65)
        self.var_bg = tk.StringVar(master=win, value="Auto")
        self.var_border = tk.StringVar(master=win, value="0: Black")
        self.var_contrast = tk.DoubleVar(master=win, value=1.15)
        self.var_saturation = tk.DoubleVar(master=win, value=1.20)
        self.var_view = tk.StringVar(master=win, value="c64")
        self.var_scanlines = tk.BooleanVar(master=win, value=True)
        self.var_status = tk.StringVar(
            master=win,
            value="Ready — Generate artwork with AGY Retro Arcade Illustrator, import/paste an image, or tune the retro compositor.",
        )
        self.var_metrics = tk.StringVar(master=win, value="Koala 160x200 | 10,003 bytes")

        self._build_layout(win, pal)

        # Bind live recompute on all compositor/quantizer controls
        for var in (
            self.var_title,
            self.var_subtitle,
            self.var_chrome,
            self.var_title_pos,
            self.var_logo,
            self.var_logo_label,
            self.var_frame,
            self.var_mode,
            self.var_dither,
            self.var_bg,
            self.var_border,
            self.var_view,
            self.var_scanlines,
        ):
            var.trace_add("write", lambda *_: self._schedule_recompute(60))

        win.bind("<Control-v>", lambda _e: self._paste_clipboard_image())
        win.bind("<Control-V>", lambda _e: self._paste_clipboard_image())

        self.recompute_now()
        return win

    def _build_layout(self, win: tk.Toplevel, pal: dict[str, str]) -> None:
        ui_font = pal["font"]

        # Header Bar
        hdr = tk.Frame(win, bg=pal["card"], highlightbackground=pal["border"], highlightthickness=1)
        hdr.pack(fill="x", padx=12, pady=(10, 6))
        hdr_in = tk.Frame(hdr, bg=pal["card"])
        hdr_in.pack(fill="x", padx=14, pady=8)
        tk.Label(
            hdr_in,
            text="C64U LOAD SCREEN STUDIO",
            bg=pal["card"],
            fg=pal["fg"],
            font=(ui_font, 13, "bold"),
        ).pack(side="left")
        tk.Label(
            hdr_in,
            text="  •  AGY Retro Arcade Illustrator + 1980s Chrome & Commodore Logo + CIELAB Koala/Hi-Res",
            bg=pal["card"],
            fg=pal["muted"],
            font=(ui_font, 9),
        ).pack(side="left")
        tk.Label(
            hdr_in,
            textvariable=self.var_metrics,
            bg=pal["card_alt"],
            fg=pal["success"],
            font=(ui_font, 9, "bold"),
            padx=10,
            pady=3,
        ).pack(side="right")

        # Bottom Status + Export Footer (packed side="bottom" first so ALWAYS visible!)
        footer_wrap = tk.Frame(win, bg=pal["bg"])
        footer_wrap.pack(side="bottom", fill="x", padx=12, pady=(4, 10))

        status_lbl = tk.Label(
            footer_wrap,
            textvariable=self.var_status,
            bg=pal["card"],
            fg=pal["fg"],
            anchor="w",
            padx=12,
            pady=5,
            font=(ui_font, 9),
            highlightbackground=pal["border"],
            highlightthickness=1,
        )
        status_lbl.pack(fill="x", pady=(0, 6))

        btn_bar = tk.Frame(footer_wrap, bg=pal["bg"])
        btn_bar.pack(fill="x")

        def _mk_btn(parent_f: tk.Widget, text: str, cmd: Any, bg: str, fg: str = "#FFFFFF") -> tk.Button:
            return tk.Button(
                parent_f,
                text=text,
                command=cmd,
                bg=bg,
                fg=fg,
                activebackground=bg,
                activeforeground=fg,
                relief="flat",
                bd=0,
                padx=14,
                pady=7,
                font=(ui_font, 9, "bold"),
                cursor="hand2",
            )

        self.btn_run_c64u = _mk_btn(btn_bar, "▶ Run on C64U (DMA)", self.action_run_on_c64u, "#10B981", "#052E16")
        self.btn_run_c64u.pack(side="left", padx=(0, 8))

        self.btn_export_bin = _mk_btn(btn_bar, "Export .KLA / .ART", self.action_export_binary, pal["accent"], pal["accent_fg"])
        self.btn_export_bin.pack(side="left", padx=(0, 8))

        self.btn_export_project = _mk_btn(btn_bar, "Add to Game Project", self.action_export_to_project, "#7C3AED", "#FFFFFF")
        self.btn_export_project.pack(side="left", padx=(0, 8))

        self.btn_send_asm = _mk_btn(btn_bar, "Send ASM to Editor", self.action_send_asm_to_editor, "#0284C7", "#FFFFFF")
        self.btn_send_asm.pack(side="left", padx=(0, 8))

        self.btn_save_png = _mk_btn(btn_bar, "Save Preview PNG", self.action_save_preview_png, "#475569", "#FFFFFF")
        self.btn_save_png.pack(side="left")

        _mk_btn(btn_bar, "Close", win.destroy, "#334155", "#F8FAFC").pack(side="right")

        # Main Two-Pane Body
        body = tk.Frame(win, bg=pal["bg"])
        body.pack(side="top", fill="both", expand=True, padx=12, pady=2)

        # Left Controls Column (fixed clean width with vertical scroll safety)
        left_outer = tk.Frame(body, bg=pal["bg"], width=440)
        left_outer.pack(side="left", fill="y", padx=(0, 10))
        left_outer.pack_propagate(False)

        left_canvas = tk.Canvas(left_outer, bg=pal["bg"], highlightthickness=0, bd=0)
        left_sb = ttk.Scrollbar(left_outer, orient="vertical", command=left_canvas.yview)
        left_inner = tk.Frame(left_canvas, bg=pal["bg"])
        left_inner.bind("<Configure>", lambda _e: left_canvas.configure(scrollregion=left_canvas.bbox("all")))
        left_win_id = left_canvas.create_window((0, 0), window=left_inner, anchor="nw")
        left_canvas.bind("<Configure>", lambda e: left_canvas.itemconfigure(left_win_id, width=e.width))
        left_canvas.configure(yscrollcommand=left_sb.set)
        left_canvas.pack(side="left", fill="both", expand=True)
        left_sb.pack(side="right", fill="y")

        def _card(title: str) -> tk.Frame:
            c = tk.Frame(left_inner, bg=pal["card"], highlightbackground=pal["border"], highlightthickness=1)
            c.pack(fill="x", pady=(0, 8))
            inner = tk.Frame(c, bg=pal["card"])
            inner.pack(fill="x", padx=12, pady=9)
            tk.Label(inner, text=title, bg=pal["card"], fg=pal["fg"], font=(ui_font, 10, "bold"), anchor="w").pack(
                fill="x", pady=(0, 6)
            )
            return inner

        # Card 1: AGY Retro Arcade Illustrator & Source Image
        c_ai = _card("1. Retro Arcade Illustrator (AI / Image Source)")
        tk.Label(
            c_ai,
            text="Artwork Prompt (sent to AGY's Nano Banana image-generator):",
            bg=pal["card"],
            fg=pal["muted"],
            font=(ui_font, 8),
            anchor="w",
        ).pack(fill="x")
        self.txt_prompt = tk.Text(
            c_ai,
            height=3,
            bg=pal["input_bg"],
            fg=pal["fg"],
            insertbackground=pal["fg"],
            relief="flat",
            wrap="word",
            font=(ui_font, 9),
            highlightbackground=pal["border"],
            highlightthickness=1,
            padx=6,
            pady=4,
        )
        self.txt_prompt.pack(fill="x", pady=(2, 6))
        self.txt_prompt.insert(
            "1.0",
            "High-drama 1980s retro arcade action scene with bold silhouetted heroes, glowing neon spotlights, and dynamic energy motion",
        )

        row_style = tk.Frame(c_ai, bg=pal["card"])
        row_style.pack(fill="x", pady=(0, 6))
        tk.Label(row_style, text="Art Style:", bg=pal["card"], fg=pal["fg"], font=(ui_font, 9)).pack(side="left", padx=(0, 6))
        ttk.Combobox(
            row_style,
            textvariable=self.var_style,
            values=list(ART_STYLE_PRESETS.keys()),
            state="readonly",
            width=26,
        ).pack(side="left", fill="x", expand=True)

        row_ai_btns = tk.Frame(c_ai, bg=pal["card"])
        row_ai_btns.pack(fill="x", pady=(0, 4))
        self.btn_generate_ai = _mk_btn(
            row_ai_btns,
            "✦ Generate with AGY Illustrator",
            self.action_generate_ai_artwork,
            "#2563EB",
            "#FFFFFF",
        )
        self.btn_generate_ai.pack(fill="x")

        row_src = tk.Frame(c_ai, bg=pal["card"])
        row_src.pack(fill="x", pady=(2, 0))
        _mk_btn(row_src, "Import Image...", self.action_import_image, "#334155", "#F8FAFC").pack(
            side="left", fill="x", expand=True, padx=(0, 4)
        )
        _mk_btn(row_src, "Paste (Ctrl+V)", self._paste_clipboard_image, "#334155", "#F8FAFC").pack(
            side="left", fill="x", expand=True, padx=(0, 4)
        )
        _mk_btn(row_src, "Synth Backdrop", self.action_cycle_backdrop, "#475569", "#F8FAFC").pack(
            side="left", fill="x", expand=True
        )

        # Card 2: 1980s Chrome Title & Mathematically Exact Commodore Logo
        c_comp = _card("2. 1980s Metallic Chrome Title & Commodore Logo")
        row_t = tk.Frame(c_comp, bg=pal["card"])
        row_t.pack(fill="x", pady=(0, 4))
        tk.Label(row_t, text="Game Title:", bg=pal["card"], fg=pal["fg"], width=11, anchor="w", font=(ui_font, 9)).pack(
            side="left"
        )
        tk.Entry(
            row_t,
            textvariable=self.var_title,
            bg=pal["input_bg"],
            fg=pal["fg"],
            insertbackground=pal["fg"],
            relief="flat",
            highlightbackground=pal["border"],
            highlightthickness=1,
            font=(ui_font, 9, "bold"),
        ).pack(side="left", fill="x", expand=True, ipady=3)

        row_sub = tk.Frame(c_comp, bg=pal["card"])
        row_sub.pack(fill="x", pady=(0, 6))
        tk.Label(row_sub, text="Subtitle:", bg=pal["card"], fg=pal["fg"], width=11, anchor="w", font=(ui_font, 9)).pack(
            side="left"
        )
        tk.Entry(
            row_sub,
            textvariable=self.var_subtitle,
            bg=pal["input_bg"],
            fg=pal["fg"],
            insertbackground=pal["fg"],
            relief="flat",
            highlightbackground=pal["border"],
            highlightthickness=1,
            font=(ui_font, 9),
        ).pack(side="left", fill="x", expand=True, ipady=3)

        row_ch = tk.Frame(c_comp, bg=pal["card"])
        row_ch.pack(fill="x", pady=(0, 5))
        tk.Label(row_ch, text="Chrome:", bg=pal["card"], fg=pal["fg"], font=(ui_font, 9)).pack(side="left", padx=(0, 4))
        ttk.Combobox(row_ch, textvariable=self.var_chrome, values=list(CHROME_STYLES), state="readonly", width=18).pack(
            side="left", padx=(0, 8)
        )
        tk.Label(row_ch, text="Pos:", bg=pal["card"], fg=pal["fg"], font=(ui_font, 9)).pack(side="left", padx=(0, 4))
        ttk.Combobox(row_ch, textvariable=self.var_title_pos, values=list(TITLE_POSITIONS), state="readonly", width=8).pack(
            side="left", fill="x", expand=True
        )

        row_lg = tk.Frame(c_comp, bg=pal["card"])
        row_lg.pack(fill="x", pady=(0, 4))
        tk.Label(row_lg, text="C= Logo:", bg=pal["card"], fg=pal["fg"], font=(ui_font, 9)).pack(side="left", padx=(0, 4))
        ttk.Combobox(row_lg, textvariable=self.var_logo, values=list(LOGO_PLACEMENTS), state="readonly", width=12).pack(
            side="left", padx=(0, 8)
        )
        tk.Checkbutton(
            row_lg,
            text="Arcade Frame",
            variable=self.var_frame,
            bg=pal["card"],
            fg=pal["fg"],
            selectcolor=pal["input_bg"],
            activebackground=pal["card"],
            activeforeground=pal["fg"],
        ).pack(side="left")

        # Card 3: C64 Hardware Bitmap Conversion & Quantizer
        c_c64 = _card("3. C64 Bitmap Format & CIELAB Quantizer")
        row_m = tk.Frame(c_c64, bg=pal["card"])
        row_m.pack(fill="x", pady=(0, 5))
        tk.Radiobutton(
            row_m,
            text="Koala Multicolor (160x200 .KLA)",
            variable=self.var_mode,
            value="koala",
            bg=pal["card"],
            fg=pal["fg"],
            selectcolor=pal["input_bg"],
            activebackground=pal["card"],
            activeforeground=pal["fg"],
        ).pack(side="left", padx=(0, 8))
        tk.Radiobutton(
            row_m,
            text="Hi-Res (320x200 .ART)",
            variable=self.var_mode,
            value="hires",
            bg=pal["card"],
            fg=pal["fg"],
            selectcolor=pal["input_bg"],
            activebackground=pal["card"],
            activeforeground=pal["fg"],
        ).pack(side="left")

        row_d = tk.Frame(c_c64, bg=pal["card"])
        row_d.pack(fill="x", pady=(0, 5))
        tk.Label(row_d, text="Dither:", bg=pal["card"], fg=pal["fg"], font=(ui_font, 9)).pack(side="left", padx=(0, 4))
        ttk.Combobox(row_d, textvariable=self.var_dither, values=list(DITHER_MODES), state="readonly", width=10).pack(
            side="left", padx=(0, 8)
        )
        bg_choices = ["Auto"] + [f"{i}: {name}" for i, name in enumerate(C64_COLOR_NAMES)]
        tk.Label(row_d, text="BG:", bg=pal["card"], fg=pal["fg"], font=(ui_font, 9)).pack(side="left", padx=(0, 4))
        ttk.Combobox(row_d, textvariable=self.var_bg, values=bg_choices, state="readonly", width=12).pack(
            side="left", fill="x", expand=True
        )

        row_b = tk.Frame(c_c64, bg=pal["card"])
        row_b.pack(fill="x", pady=(0, 4))
        tk.Label(row_b, text="Border:", bg=pal["card"], fg=pal["fg"], font=(ui_font, 9)).pack(side="left", padx=(0, 4))
        ttk.Combobox(
            row_b,
            textvariable=self.var_border,
            values=[f"{i}: {name}" for i, name in enumerate(C64_COLOR_NAMES)],
            state="readonly",
            width=12,
        ).pack(side="left", padx=(0, 8))
        tk.Label(row_b, text="Dither %:", bg=pal["card"], fg=pal["fg"], font=(ui_font, 9)).pack(side="left")
        tk.Scale(
            row_b,
            from_=0.0,
            to=1.0,
            resolution=0.05,
            orient="horizontal",
            variable=self.var_dither_str,
            showvalue=False,
            bg=pal["card"],
            fg=pal["fg"],
            highlightthickness=0,
            troughcolor=pal["input_bg"],
            command=lambda _v: self._schedule_recompute(90),
        ).pack(side="left", fill="x", expand=True)

        for lbl_txt, var in (("Contrast:", self.var_contrast), ("Saturation:", self.var_saturation)):
            r_sl = tk.Frame(c_c64, bg=pal["card"])
            r_sl.pack(fill="x", pady=1)
            tk.Label(r_sl, text=lbl_txt, bg=pal["card"], fg=pal["fg"], width=10, anchor="w", font=(ui_font, 9)).pack(
                side="left"
            )
            tk.Scale(
                r_sl,
                from_=0.5,
                to=2.0,
                resolution=0.05,
                orient="horizontal",
                variable=var,
                showvalue=True,
                bg=pal["card"],
                fg=pal["fg"],
                highlightthickness=0,
                troughcolor=pal["input_bg"],
                command=lambda _v: self._schedule_recompute(90),
            ).pack(side="left", fill="x", expand=True)

        # Right Live Preview Panel
        right = tk.Frame(body, bg=pal["card"], highlightbackground=pal["border"], highlightthickness=1)
        right.pack(side="left", fill="both", expand=True)
        right_in = tk.Frame(right, bg=pal["card"])
        right_in.pack(fill="both", expand=True, padx=12, pady=10)

        view_bar = tk.Frame(right_in, bg=pal["card"])
        view_bar.pack(fill="x", pady=(0, 8))
        for val, text in (
            ("c64", "C64 Hardware Preview"),
            ("split", "Side-by-Side (Source | C64)"),
            ("clash", "Cell Clash Heatmap"),
        ):
            tk.Radiobutton(
                view_bar,
                text=text,
                variable=self.var_view,
                value=val,
                bg=pal["card"],
                fg=pal["fg"],
                selectcolor=pal["input_bg"],
                activebackground=pal["card"],
                activeforeground=pal["fg"],
                font=(ui_font, 9, "bold"),
            ).pack(side="left", padx=(0, 10))
        tk.Checkbutton(
            view_bar,
            text="CRT Scanlines",
            variable=self.var_scanlines,
            bg=pal["card"],
            fg=pal["fg"],
            selectcolor=pal["input_bg"],
            activebackground=pal["card"],
            activeforeground=pal["fg"],
        ).pack(side="right")

        self.preview_canvas = tk.Canvas(
            right_in,
            width=self.PREVIEW_W,
            height=self.PREVIEW_H,
            bg="#000000",
            highlightbackground=pal["border"],
            highlightthickness=2,
        )
        self.preview_canvas.pack(expand=True)

    def _parse_color_choice(self, raw: str, *, allow_auto: bool = False) -> Optional[int]:
        s = (raw or "").strip()
        if allow_auto and (not s or s.lower() == "auto"):
            return None
        try:
            return int(s.split(":", 1)[0].strip()) & 0x0F
        except ValueError:
            return None if allow_auto else 0

    def current_config(self) -> LoadScreenConfig:
        return LoadScreenConfig(
            mode=self.var_mode.get() or "koala",
            dither=self.var_dither.get() or "bayer",
            dither_strength=float(self.var_dither_str.get()),
            bg_color=self._parse_color_choice(self.var_bg.get(), allow_auto=True),
            border_color=self._parse_color_choice(self.var_border.get(), allow_auto=False) or 0,
            contrast=float(self.var_contrast.get()),
            saturation=float(self.var_saturation.get()),
            title_text=self.var_title.get(),
            subtitle_text=self.var_subtitle.get(),
            chrome_style=self.var_chrome.get(),
            title_position=self.var_title_pos.get(),
            commodore_logo=self.var_logo.get(),
            commodore_label=self.var_logo_label.get(),
            arcade_frame=bool(self.var_frame.get()),
        )

    def _schedule_recompute(self, delay_ms: int = 80) -> None:
        if self.win is None or not self.win.winfo_exists():
            return
        if self._recompute_after_id is not None:
            try:
                self.win.after_cancel(self._recompute_after_id)
            except tk.TclError:
                pass
        self._recompute_after_id = self.win.after(delay_ms, self.recompute_now)

    def recompute_now(self) -> Optional[LoadScreenResult]:
        self._recompute_after_id = None
        if self.win is None or not self.win.winfo_exists():
            return None
        cfg = self.current_config()
        res = convert_to_c64_load_screen(self._source_image, cfg)
        self._last_result = res

        mode_lbl = "Koala 160x200" if res.mode == "koala" else "Hi-Res 320x200"
        bg_name = C64_COLOR_NAMES[res.bg_color]
        self.var_metrics.set(
            f"{mode_lbl}  |  BG: {res.bg_color} ({bg_name})  |  Clashes: {len(res.clash_cells)}/1000  |  {len(res.binary_data):,} B"
        )

        view = self.var_view.get()
        if view == "clash":
            base_320 = render_clash_heatmap(res)
            disp = base_320.resize((self.PREVIEW_W, self.PREVIEW_H), Image.Resampling.NEAREST)
        elif view == "split" and res.composited_image is not None and res.preview_image is not None:
            left_half = res.composited_image.crop((0, 0, 160, 200)).resize((320, 400), Image.Resampling.NEAREST)
            right_half = res.preview_image.crop((160, 0, 320, 200)).resize((320, 400), Image.Resampling.NEAREST)
            disp = Image.new("RGB", (640, 400))
            disp.paste(left_half, (0, 0))
            disp.paste(right_half, (320, 0))
            # Crisp center divider line
            for y in range(400):
                disp.putpixel((319, y), (255, 255, 255))
                disp.putpixel((320, y), (255, 255, 255))
        else:
            disp = (res.preview_image or Image.new("RGB", (320, 200))).resize(
                (self.PREVIEW_W, self.PREVIEW_H), Image.Resampling.NEAREST
            )

        if self.var_scanlines.get():
            disp = apply_crt_scanlines(disp)

        self._preview_photo = ImageTk.PhotoImage(disp, master=self.win)
        self.preview_canvas.delete("all")
        self.preview_canvas.create_image(self.PREVIEW_W // 2, self.PREVIEW_H // 2, image=self._preview_photo, anchor="center")
        return res

    # -------------------------------------------------------------------------
    # Artwork Sources: AGY Retro Arcade Illustrator, Import, Paste, Backdrop
    # -------------------------------------------------------------------------

    def action_generate_ai_artwork(self) -> None:
        if self._ai_busy or self.win is None:
            return
        brief = self.txt_prompt.get("1.0", "end-1c").strip()
        if not brief:
            self.var_status.set("Please describe the loading screen artwork in the prompt box first.")
            return
        agy = getattr(self.parent, "agy", None)
        if agy is None:
            self.var_status.set("AGY CLI connector is not initialized.")
            return

        self._ai_busy = True
        self.btn_generate_ai.configure(state=tk.DISABLED, text="✦ Retro Arcade Illustrator Painting...")
        self.var_status.set("Invoking AGY Retro Arcade Illustrator (image-generator / Nano Banana)...")

        style_name = self.var_style.get()
        leave_room = bool(self.var_title.get().strip() and self.var_chrome.get() != "Off")
        title_pos = self.var_title_pos.get()
        model_id = self.parent.agy_model_var.get().strip() if hasattr(self.parent, "agy_model_var") else ""
        effort = self.parent.agy_effort_var.get().strip() if hasattr(self.parent, "agy_effort_var") else "medium"
        loaded = getattr(self.parent, "loaded_file", None)
        out_dir = (loaded.parent / "loading") if (loaded is not None and loaded.parent.is_dir()) else None

        def _on_status(msg: str) -> None:
            if self.win is not None and self.win.winfo_exists():
                self.win.after(0, lambda m=msg: self.var_status.set(f"Retro Arcade Illustrator: {m}"))

        def _worker() -> None:
            img, saved_path, msg = generate_ai_load_screen_artwork(
                agy,
                brief,
                style_name=style_name,
                output_dir=out_dir,
                leave_title_room=leave_room,
                title_position=title_pos,
                model=model_id,
                effort=effort,
                on_status=_on_status,
            )

            def _finish() -> None:
                self._ai_busy = False
                if self.win is None or not self.win.winfo_exists():
                    return
                self.btn_generate_ai.configure(state=tk.NORMAL, text="✦ Generate with AGY Illustrator")
                if img is not None:
                    self._source_image = img
                    self._source_path = saved_path
                    self.recompute_now()
                    self.var_status.set(f"✓ {msg}")
                    if hasattr(self.parent, "show_completion_popup"):
                        self.parent.show_completion_popup(
                            "Load Screen Artwork Ready",
                            "Retro Arcade Illustrator finished painting and composited your C64 loading screen.",
                            detail=str(saved_path or ""),
                        )
                else:
                    self.var_status.set(f"✗ {msg}")

            if self.win is not None and self.win.winfo_exists():
                self.win.after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()

    def action_import_image(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.win,
            title="Import Load Screen Artwork",
            filetypes=[("Image Files", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"), ("All Files", "*.*")],
        )
        if not chosen:
            return
        try:
            with Image.open(chosen) as im:
                self._source_image = im.convert("RGB").copy()
            self._source_path = Path(chosen)
            self.recompute_now()
            self.var_status.set(f"✓ Imported artwork: {Path(chosen).name}")
        except Exception as exc:
            self.var_status.set(f"✗ Could not open image: {exc}")

    def _paste_clipboard_image(self) -> None:
        try:
            clip = ImageGrab.grabclipboard()
        except Exception as exc:
            self.var_status.set(f"Clipboard image paste unavailable ({exc}). Use Import Image instead.")
            return
        if isinstance(clip, Image.Image):
            self._source_image = clip.convert("RGB").copy()
            self._source_path = None
            self.recompute_now()
            self.var_status.set("✓ Pasted artwork from clipboard!")
        elif isinstance(clip, list) and clip and Path(clip[0]).is_file():
            try:
                with Image.open(clip[0]) as im:
                    self._source_image = im.convert("RGB").copy()
                self._source_path = Path(clip[0])
                self.recompute_now()
                self.var_status.set(f"✓ Pasted image file: {Path(clip[0]).name}")
            except Exception as exc:
                self.var_status.set(f"✗ Could not read pasted image file: {exc}")
        else:
            self.var_status.set("No image found on clipboard — copy an image or use Import Image.")

    def action_cycle_backdrop(self) -> None:
        presets = ("Synthwave Horizon", "Deep Space Starfield")
        self._backdrop_cycle = (self._backdrop_cycle + 1) % len(presets)
        name = presets[self._backdrop_cycle]
        self._source_image = generate_procedural_retro_backdrop(name)
        self._source_path = None
        self.recompute_now()
        self.var_status.set(f"✓ Generated built-in retro backdrop: {name}")

    # -------------------------------------------------------------------------
    # Exports & Direct C64U Hardware Execution
    # -------------------------------------------------------------------------

    def action_export_binary(self) -> None:
        res = self._last_result or self.recompute_now()
        if res is None:
            return
        ext = res.file_extension
        label = "Koala Painter Multicolor" if ext == ".kla" else "C64 Hi-Res Art Studio"
        default_name = re.sub(r"[^a-zA-Z0-9_]+", "_", self.var_title.get().strip().lower()).strip("_") or "loading_screen"
        chosen = filedialog.asksaveasfilename(
            parent=self.win,
            title=f"Export {label} ({ext})",
            initialfile=f"{default_name}{ext}",
            defaultextension=ext,
            filetypes=[(f"{label} (*{ext})", f"*{ext}"), ("All Files", "*.*")],
        )
        if not chosen:
            return
        out = Path(chosen)
        out.write_bytes(res.binary_data)
        self.var_status.set(f"✓ Exported {out.name} ({len(res.binary_data):,} bytes)")
        if hasattr(self.parent, "show_completion_popup"):
            self.parent.show_completion_popup(
                "Load Screen Exported",
                f"Saved {out.name} ({len(res.binary_data):,} bytes) successfully.",
                detail=str(out),
            )

    def action_export_to_project(self) -> None:
        res = self._last_result or self.recompute_now()
        if res is None:
            return
        loaded = getattr(self.parent, "loaded_file", None)
        manifest = find_manifest(loaded) if loaded is not None else None
        if manifest is not None:
            target_dir = manifest.parent / "loading"
        elif loaded is not None and loaded.parent.is_dir():
            target_dir = loaded.parent / "loading"
        else:
            chosen_dir = filedialog.askdirectory(parent=self.win, title="Select Folder for Loading Screen Assets")
            if not chosen_dir:
                return
            target_dir = Path(chosen_dir)

        scene_path, bin_path, art_path = export_koala_scene_project(
            res,
            target_dir,
            stem="loading_scene",
            source_image=self._source_image,
            config=self.current_config(),
        )
        registered_msg = ""
        if manifest is not None and res.mode == "koala":
            try:
                if add_step(manifest, "koala", scene_path):
                    registered_msg = f" & registered in {manifest.name}"
            except Exception:
                pass
        self.var_status.set(f"✓ Exported {scene_path.name}, {bin_path.name}, {art_path.name}{registered_msg}")
        if hasattr(self.parent, "show_completion_popup"):
            self.parent.show_completion_popup(
                "Load Screen Added to Project",
                f"Exported {scene_path.name} and {bin_path.name}{registered_msg}.",
                detail=str(target_dir),
            )

    def action_send_asm_to_editor(self) -> None:
        res = self._last_result or self.recompute_now()
        if res is None:
            return
        title = self.var_title.get().strip() or "C64U Load Screen"
        asm_code = generate_load_screen_asm(res, title=title)
        slug = re.sub(r"[^a-zA-Z0-9_]+", "_", title.lower()).strip("_") or "load_screen"
        if hasattr(self.parent, "_open_or_reuse_untitled_tab"):
            tab = self.parent._open_or_reuse_untitled_tab(f"{slug}_loader.asm")
            self.parent.file_mode = "asm"
            self.parent.file_kind = "code"
            self.parent.asm_focus_mode = True
            self.parent._set_asm_text(asm_code)
            self.parent.last_asm = asm_code
            self.parent._sync_active_tab_from_widgets()
            self.parent.switch_tab("tab-asm")
            self.parent._update_mode_badge()
            self.parent.notify(f"LOAD SCREEN ASM LOADED ({len(asm_code.splitlines())} LINES)")
            self.var_status.set(f"✓ Sent KickAssembler viewer ({slug}_loader.asm) to Studio Editor.")
            if hasattr(self.parent, "show_completion_popup"):
                self.parent.show_completion_popup(
                    "Load Screen ASM Ready",
                    f"Loaded standalone KickAssembler viewer ({slug}_loader.asm) into the Studio Editor.",
                )

    def action_save_preview_png(self) -> None:
        res = self._last_result or self.recompute_now()
        if res is None or res.preview_image is None:
            return
        chosen = filedialog.asksaveasfilename(
            parent=self.win,
            title="Save C64 Load Screen Preview PNG",
            initialfile="load_screen_preview.png",
            defaultextension=".png",
            filetypes=[("PNG Image", "*.png")],
        )
        if not chosen:
            return
        out = Path(chosen)
        scaled = res.preview_image.resize((640, 400), Image.Resampling.NEAREST)
        if self.var_scanlines.get():
            scaled = apply_crt_scanlines(scaled)
        scaled.save(out)
        self.var_status.set(f"✓ Saved preview PNG: {out.name}")
        if hasattr(self.parent, "show_completion_popup"):
            self.parent.show_completion_popup("Preview Saved", f"Saved {out.name} (640x400).", detail=str(out))

    def action_run_on_c64u(self) -> None:
        res = self._last_result or self.recompute_now()
        if res is None:
            return
        client = getattr(self.parent, "client", None)
        if client is None:
            self.var_status.set("✗ C64U hardware client is not configured.")
            return
        compiler = getattr(self.parent, "compiler", None) or CrossCompiler()
        asm_code = generate_load_screen_asm(res, title=self.var_title.get().strip() or "C64U Load Screen")
        self.var_status.set("Compiling KickAssembler viewer & DMA-pushing to C64U...")
        self.btn_run_c64u.configure(state=tk.DISABLED)

        def _worker() -> None:
            ok = False
            msg = ""
            try:
                with tempfile.TemporaryDirectory(prefix="c64u_ls_dma_") as td:
                    asm_p = Path(td) / "load_screen.asm"
                    prg_p = Path(td) / "load_screen.prg"
                    asm_p.write_text(asm_code, encoding="utf-8")
                    comp = compiler.compile(asm_p, output_prg=prg_p, assembler="kickass")
                    if not comp.success or not prg_p.is_file():
                        raise RuntimeError(comp.error_message or comp.stderr or "KickAssembler compile failed.")
                    dma_res = client.run_prg(prg_p)
                    ok = True
                    msg = f"Load screen running on C64U ({prg_p.stat().st_size:,} bytes) — {dma_res}"
            except Exception as exc:
                msg = str(exc)

            def _finish() -> None:
                if self.win is None or not self.win.winfo_exists():
                    return
                self.btn_run_c64u.configure(state=tk.NORMAL)
                self.var_status.set(f"✓ {msg}" if ok else f"✗ DMA Run Failed: {msg}")
                if ok and hasattr(self.parent, "show_completion_popup"):
                    self.parent.show_completion_popup("Load Screen Running on C64U", msg)

            if self.win is not None and self.win.winfo_exists():
                self.win.after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()
