"""
Interactive IDE Companion Tool Windows for C64U Studio:
1. ``DebuggerWindow``     — In-IDE 6502/6510 Step Debugger (Run, Step Into/Over/Out,
                            Breakpoints, Watchpoints, Registers, Memory, Stack, Screen).
2. ``BranchViewerWindow`` — Visual 6502 Branch & Jump Control-Flow Viewer (jump arcs,
                            byte offsets, out-of-range & page-crossing detection).
3. ``AsmAdvisorWindow``   — 6502 Assembly Speed & Size Optimization Advisor with
                            before/after previews and one-click safe auto-fixes.
4. ``PetsciiPickerModal`` — Quick PETSCII control/color tag inserter for BASIC V2 / pBASIC.

All windows adapt automatically to C64U Studio's active theme (ModernTtk Fluent
or Classic Retro C64).
"""

from __future__ import annotations

import re
import tkinter as tk
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, List, Optional

from .asm_advisor import (
    OptimizationHint,
    OptimizationReport,
    analyze_assembly,
    apply_all_safe_fixes,
    apply_optimization_fix,
)
from .basic_editor import PETSCII_QUICK_INSERT
from .branch_viewer import BranchAnalysisReport, BranchTargetInfo, analyze_branches
from .debugger import DebugSession, DebugSnapshot, DisasmLine
from .modern_ui import HAS_MODERNTTK, StudioButton, StudioEntry, StudioScrollbar
from .monitor_sync import resolve_breakpoint_spec, sync_monitor_session
from .platform_ui import default_mono_font, default_ui_font
from .themes import THEMES

if TYPE_CHECKING:
    from .c64_studio import C64StudioApp


def _palette_for_parent(parent: "C64StudioApp") -> Dict[str, str]:
    """Return a unified color/font dictionary matching either ModernTtk or Retro theme."""
    if parent.is_modern_ui() and getattr(parent, "_modern_palette", None):
        mp = parent._modern_palette
        is_dark = bool(mp.get("is_dark", True))
        return {
            "bg": str(mp.get("bg", "#18181b")),
            "surface": str(mp.get("surface", "#222228")),
            "surface_alt": str(mp.get("surface_alt", "#2b2b33")),
            "fg": str(mp.get("fg", "#f1f5f9")),
            "muted": str(mp.get("fg_muted", "#94a3b8")),
            "accent": str(mp.get("accent", "#38bdf8")),
            "success": "#34d399" if is_dark else "#059669",
            "warning": "#fbbf24" if is_dark else "#d97706",
            "danger": "#f87171" if is_dark else "#dc2626",
            "purple": "#c084fc" if is_dark else "#7c3aed",
            "editor_bg": str(mp.get("editor_bg", "#141419")),
            "editor_fg": str(mp.get("editor_fg", "#e2e8f0")),
            "select_bg": "#1e3a5f" if is_dark else "#dbeafe",
            "font": str(mp.get("mono_font", default_mono_font())),
            "ui_font": str(mp.get("ui_font", default_ui_font())),
        }
    default_theme = next(iter(THEMES.values()))
    t = THEMES.get(getattr(parent, "current_theme", ""), default_theme)
    return {
        "bg": str(t.get("paper", "#352879")),
        "surface": str(t.get("panel_bg", "#291E63")),
        "surface_alt": str(t.get("gutter_bg", t.get("editor_bg", "#1D1548"))),
        "fg": str(t.get("ink", "#FFFFFF")),
        "muted": str(t.get("gutter_fg", t.get("accent_bright", "#70A4B2"))),
        "accent": str(t.get("accent", "#70A4B2")),
        "success": str(t.get("success", "#9AD284")),
        "warning": str(t.get("warning", "#B8C76F")),
        "danger": str(t.get("danger", "#9A6759")),
        "purple": "#CC88FF",
        "editor_bg": str(t.get("editor_bg", "#211955")),
        "editor_fg": str(t.get("editor_fg", "#A5B4FC")),
        "select_bg": str(t.get("button_active_bg", "#70A4B2")),
        "font": str(t.get("font_family", default_mono_font())),
        "ui_font": str(t.get("font_family", default_mono_font())),
    }


def _make_btn(
    master: tk.Misc,
    text: str,
    command: Callable[[], None],
    pal: Dict[str, str],
    *,
    accent: bool = False,
    danger: bool = False,
    success: bool = False,
    modern: bool = False,
) -> tk.Widget:
    if modern and HAS_MODERNTTK:
        style = (
            "success-pill" if success
            else ("danger-pill" if danger else ("primary-pill" if accent else "secondary-subtle-pill"))
        )
        return StudioButton(master, text=text, bootstyle=style, height=28, padx=10, command=command)
    bg = (
        pal["success"] if success
        else (pal["danger"] if danger else (pal["accent"] if accent else pal["surface_alt"]))
    )
    fg = "#000000" if (success or accent) else ("#FFFFFF" if danger else pal["fg"])
    return tk.Button(
        master,
        text=text,
        command=command,
        font=(pal["font"], 8, "bold"),
        bg=bg,
        fg=fg,
        relief=tk.FLAT,
        padx=8,
        pady=3,
        cursor="hand2",
    )


def _jump_parent_asm_to_line(parent: "C64StudioApp", line_no: int) -> None:
    """Jump C64U Studio's ASM editor to ``line_no`` and highlight it cleanly."""
    if line_no < 1:
        return
    try:
        if parent.file_mode != "asm":
            parent.asm_focus_mode = True
            parent._update_mode_badge()
        parent.switch_tab("tab-asm")
        parent.asm_text.tag_remove("find_match", "1.0", tk.END)
        parent.asm_text.tag_add("find_match", f"{line_no}.0", f"{line_no}.end")
        parent.asm_text.mark_set(tk.INSERT, f"{line_no}.0")
        parent.asm_text.see(f"{line_no}.0")
        parent._on_asm_cursor_move()
    except Exception:
        pass


# ===========================================================================
# 1. Branch & Jump Control-Flow Viewer Window
# ===========================================================================

class BranchViewerWindow:
    """Interactive visual 6502 Branch, JMP, and JSR Control-Flow Viewer."""

    def __init__(self, parent: "C64StudioApp") -> None:
        self.parent = parent
        self.win: Optional[tk.Toplevel] = None
        self.report: BranchAnalysisReport = BranchAnalysisReport()
        self.filtered_branches: List[BranchTargetInfo] = []
        self.filter_mode: str = "all"
        self.selected_branch: Optional[BranchTargetInfo] = None

    def show(self) -> tk.Toplevel:
        if self.win is not None and self.win.winfo_exists():
            self.refresh()
            self.win.lift()
            self.win.focus_set()
            return self.win

        pal = _palette_for_parent(self.parent)
        modern = self.parent.is_modern_ui() and HAS_MODERNTTK
        win = tk.Toplevel(self.parent.root)
        win.title("C64U Studio — 6502 Branch & Jump Viewer")
        win.geometry("1040x640")
        win.configure(bg=pal["bg"])
        self.win = win

        # Header & controls
        hdr = tk.Frame(win, bg=pal["surface"], padx=10, pady=8)
        hdr.pack(fill=tk.X)

        self.summary_lbl = tk.Label(
            hdr,
            text="6502 Branch & Jump Viewer",
            font=(pal["font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["accent"],
            anchor="w",
        )
        self.summary_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        for key, label in (
            ("all", "All"),
            ("branch", "Branches"),
            ("loop", "Loops"),
            ("warn", "Warnings"),
        ):
            btn = _make_btn(
                hdr,
                label,
                lambda k=key: self.set_filter(k),
                pal,
                modern=modern,
            )
            btn.pack(side=tk.LEFT, padx=2)

        _make_btn(hdr, "Refresh", self.refresh, pal, accent=True, modern=modern).pack(side=tk.LEFT, padx=(6, 0))

        # Main split: Visual Arc Canvas (left) + Jump List Table (right)
        body = tk.PanedWindow(win, orient=tk.HORIZONTAL, bg=pal["bg"], sashwidth=5, bd=0)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        left_frame = tk.Frame(body, bg=pal["editor_bg"])
        right_frame = tk.Frame(body, bg=pal["surface"])
        body.add(left_frame, minsize=460, width=560)
        body.add(right_frame, minsize=380, width=450)

        # Left: scrollable visual jump-arc canvas
        canvas_vscroll = StudioScrollbar(left_frame, orient="vertical") if modern else tk.Scrollbar(left_frame, orient="vertical")
        canvas_vscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.arc_canvas = tk.Canvas(
            left_frame,
            bg=pal["editor_bg"],
            highlightthickness=0,
            bd=0,
            yscrollcommand=canvas_vscroll.set,
        )
        self.arc_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        canvas_vscroll.config(command=self.arc_canvas.yview)

        # Right: Jump table + action buttons
        tbl_hdr = tk.Label(
            right_frame,
            text="SRC    ADDR   INSTR -> TARGET           DST   OFFSET   STATUS",
            font=(pal["font"], 8, "bold"),
            bg=pal["surface_alt"],
            fg=pal["muted"],
            anchor="w",
            padx=6,
            pady=4,
        )
        tbl_hdr.pack(fill=tk.X)

        list_wrap = tk.Frame(right_frame, bg=pal["editor_bg"])
        list_wrap.pack(fill=tk.BOTH, expand=True)

        list_scroll = StudioScrollbar(list_wrap, orient="vertical") if modern else tk.Scrollbar(list_wrap, orient="vertical")
        list_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.branch_listbox = tk.Listbox(
            list_wrap,
            font=(pal["font"], 8),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            selectbackground=pal["select_bg"],
            selectforeground=pal["fg"],
            bd=0,
            highlightthickness=0,
            activestyle="none",
            yscrollcommand=list_scroll.set,
        )
        self.branch_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=4)
        list_scroll.config(command=self.branch_listbox.yview)
        self.branch_listbox.bind("<<ListboxSelect>>", self._on_select)
        self.branch_listbox.bind("<Double-Button-1>", lambda _e: self.jump_to_target())

        self.detail_lbl = tk.Label(
            right_frame,
            text="Select a branch or jump to inspect offsets, cycles, and page boundaries.",
            font=(pal["font"], 8),
            bg=pal["surface"],
            fg=pal["muted"],
            anchor="w",
            justify=tk.LEFT,
            wraplength=420,
            padx=8,
            pady=6,
        )
        self.detail_lbl.pack(fill=tk.X)

        act_bar = tk.Frame(right_frame, bg=pal["surface"], padx=8, pady=6)
        act_bar.pack(fill=tk.X)
        _make_btn(act_bar, "Jump to Source", self.jump_to_source, pal, modern=modern).pack(side=tk.LEFT, padx=(0, 6))
        _make_btn(act_bar, "Jump to Target", self.jump_to_target, pal, accent=True, modern=modern).pack(side=tk.LEFT)
        _make_btn(act_bar, "Close", win.destroy, pal, modern=modern).pack(side=tk.RIGHT)

        win.bind("<Escape>", lambda _e: win.destroy())
        self.refresh()
        return win

    def set_filter(self, mode: str) -> None:
        self.filter_mode = mode
        self._render_list_and_arcs()

    def refresh(self) -> BranchAnalysisReport:
        source = self.parent.asm_text.get("1.0", "end-1c") if hasattr(self.parent, "asm_text") else ""
        symbols = getattr(self.parent, "_loaded_symbols", ()) or ()
        self.report = analyze_branches(source, symbols=symbols)
        if self.win is not None and self.win.winfo_exists():
            self.summary_lbl.configure(text=f"Branches: {self.report.summary()}")
            self._render_list_and_arcs(source)
        return self.report

    def _branch_color(self, b: BranchTargetInfo, pal: Dict[str, str]) -> str:
        if b.out_of_range:
            return pal["danger"]
        if b.kind == "branch" and b.crosses_page:
            return pal["warning"]
        if b.kind in ("jump", "call"):
            return pal["purple"]
        if b.direction in ("up", "self"):
            return pal["accent"]
        return pal["success"]

    def _render_list_and_arcs(self, source: Optional[str] = None) -> None:
        if self.win is None or not self.win.winfo_exists():
            return
        pal = _palette_for_parent(self.parent)
        if source is None:
            source = self.parent.asm_text.get("1.0", "end-1c") if hasattr(self.parent, "asm_text") else ""

        if self.filter_mode == "branch":
            items = [b for b in self.report.branches if b.kind == "branch"]
        elif self.filter_mode == "loop":
            items = [b for b in self.report.branches if b.direction in ("up", "self")]
        elif self.filter_mode == "warn":
            items = [b for b in self.report.branches if b.out_of_range or (b.kind == "branch" and b.crosses_page) or not b.resolved]
        else:
            items = list(self.report.branches)

        self.filtered_branches = items
        self.branch_listbox.delete(0, tk.END)
        for idx, b in enumerate(items):
            dst = f"L{b.target_line:<4d}" if b.target_line is not None else "EXT  "
            instr = f"{b.mnemonic} {b.operand}"[:22]
            row = f"L{b.source_line:<4d} ${b.source_address:04X} {instr:<22s} {dst} {b.offset_text:>6s}  {b.status}"
            self.branch_listbox.insert(tk.END, row)
            if b.out_of_range:
                self.branch_listbox.itemconfigure(idx, fg=pal["danger"])
            elif b.kind == "branch" and b.crosses_page:
                self.branch_listbox.itemconfigure(idx, fg=pal["warning"])

        self._draw_arc_canvas(source, items, pal)

    def _draw_arc_canvas(self, source: str, items: List[BranchTargetInfo], pal: Dict[str, str]) -> None:
        canvas = self.arc_canvas
        canvas.delete("all")
        lines = source.splitlines()
        row_h = 18
        lanes = max(1, min(12, self.report.max_lane + 1))
        lane_w = 13
        gutter_x = 16 + lanes * lane_w
        code_x = gutter_x + 56

        # Draw code lines
        for line_no, raw in enumerate(lines, start=1):
            y = 10 + (line_no - 1) * row_h
            addr = self.report.line_addresses.get(line_no)
            addr_txt = f"${addr:04X}" if addr is not None else "     "
            is_hi = (
                self.selected_branch is not None
                and line_no in (self.selected_branch.source_line, self.selected_branch.target_line)
            )
            if is_hi:
                canvas.create_rectangle(0, y - 2, 1600, y + row_h - 2, fill=pal["select_bg"], outline="")
            canvas.create_text(
                gutter_x + 4,
                y + row_h // 2 - 2,
                text=f"{line_no:4d} {addr_txt}",
                anchor="w",
                font=(pal["font"], 8),
                fill=pal["muted"],
            )
            canvas.create_text(
                code_x + 36,
                y + row_h // 2 - 2,
                text=raw[:78],
                anchor="w",
                font=(pal["font"], 8),
                fill=pal["editor_fg"],
            )

        # Draw visual branch arcs in assigned non-overlapping lanes
        for b in items:
            if b.target_line is None:
                continue
            lane = min(b.lane, lanes - 1)
            x_lane = gutter_x - 8 - lane * lane_w
            y1 = 10 + (b.source_line - 1) * row_h + row_h // 2 - 2
            y2 = 10 + (b.target_line - 1) * row_h + row_h // 2 - 2
            col = self._branch_color(b, pal)
            width = 2.5 if (self.selected_branch is b) else 1.5
            # Horizontal tick out from source -> vertical rail -> arrow into target
            canvas.create_line(gutter_x - 2, y1, x_lane, y1, x_lane, y2, gutter_x - 2, y2, fill=col, width=width, arrow=tk.LAST, arrowshape=(6, 7, 3))
            canvas.create_oval(gutter_x - 5, y1 - 2, gutter_x - 1, y1 + 2, fill=col, outline="")

        total_h = max(300, 24 + len(lines) * row_h)
        canvas.configure(scrollregion=(0, 0, 960, total_h))

    def _on_select(self, _event=None) -> None:
        sel = self.branch_listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.filtered_branches):
            b = self.filtered_branches[idx]
            self.selected_branch = b
            cyc_txt = f"{b.base_cycles} cyc (not taken) / {b.taken_cycles} cyc (taken)" if b.kind == "branch" else f"{b.base_cycles} cyc"
            tgt_txt = f"line {b.target_line} (${b.target_address:04X})" if b.target_line and b.target_address is not None else (
                f"${b.target_address:04X} (external)" if b.target_address is not None else "unresolved"
            )
            self.detail_lbl.configure(
                text=f"L{b.source_line} ${b.source_address:04X}: {b.mnemonic} {b.operand} -> {tgt_txt} | Offset: {b.offset_text} | {cyc_txt} | {b.status}"
            )
            source = self.parent.asm_text.get("1.0", "end-1c") if hasattr(self.parent, "asm_text") else ""
            self._draw_arc_canvas(source, self.filtered_branches, _palette_for_parent(self.parent))
            # Scroll canvas to source line
            total_lines = max(1, len(source.splitlines()))
            self.arc_canvas.yview_moveto(max(0.0, (b.source_line - 5) / total_lines))

    def jump_to_source(self) -> None:
        if self.selected_branch is not None:
            _jump_parent_asm_to_line(self.parent, self.selected_branch.source_line)

    def jump_to_target(self) -> None:
        if self.selected_branch is not None and self.selected_branch.target_line is not None:
            _jump_parent_asm_to_line(self.parent, self.selected_branch.target_line)


# ===========================================================================
# 2. 6502 Assembly Speed & Size Optimization Advisor Window
# ===========================================================================

class AsmAdvisorWindow:
    """Interactive 6502/6510 Speed & Size Optimization Advisor with one-click fixes."""

    def __init__(self, parent: "C64StudioApp") -> None:
        self.parent = parent
        self.win: Optional[tk.Toplevel] = None
        self.report: OptimizationReport = OptimizationReport()
        self.filtered_hints: List[OptimizationHint] = []
        self.selected_hint: Optional[OptimizationHint] = None
        self.filter_mode: str = "all"

    def show(self) -> tk.Toplevel:
        if self.win is not None and self.win.winfo_exists():
            self.refresh()
            self.win.lift()
            self.win.focus_set()
            return self.win

        pal = _palette_for_parent(self.parent)
        modern = self.parent.is_modern_ui() and HAS_MODERNTTK
        win = tk.Toplevel(self.parent.root)
        win.title("C64U Studio — 6502 Assembly Optimization Advisor")
        win.geometry("1300x700")
        win.minsize(1160, 560)
        win.configure(bg=pal["bg"])
        self.win = win

        hdr = tk.Frame(win, bg=pal["surface"], padx=12, pady=8)
        hdr.pack(fill=tk.X)

        # Pack action & filter buttons on the right FIRST so long summaries can never clip buttons
        btn_bar = tk.Frame(hdr, bg=pal["surface"])
        btn_bar.pack(side=tk.RIGHT, padx=(10, 0))

        for key, lbl in (("all", "All"), ("speed", "Speed"), ("size", "Size"), ("warning", "Warnings"), ("fixable", "Auto-Fix")):
            _make_btn(btn_bar, lbl, lambda k=key: self.set_filter(k), pal, modern=modern).pack(side=tk.LEFT, padx=2)

        _make_btn(btn_bar, "Re-Analyze", self.refresh, pal, accent=True, modern=modern).pack(side=tk.LEFT, padx=(8, 4))
        _make_btn(btn_bar, "Apply All Safe Fixes", self.apply_all_safe, pal, success=True, modern=modern).pack(side=tk.LEFT)

        self.summary_lbl = tk.Label(
            hdr,
            text="6502 Assembly Optimization Advisor",
            font=(pal["font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["success"],
            anchor="w",
        )
        self.summary_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        body = tk.PanedWindow(win, orient=tk.HORIZONTAL, bg=pal["bg"], sashwidth=5, bd=0)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        left = tk.Frame(body, bg=pal["editor_bg"])
        right = tk.Frame(body, bg=pal["surface"], padx=10, pady=8)
        body.add(left, minsize=480, width=650)
        body.add(right, minsize=440, width=570)

        h_scroll = StudioScrollbar(left, orient="vertical") if modern else tk.Scrollbar(left, orient="vertical")
        h_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.hint_listbox = tk.Listbox(
            left,
            font=(pal["font"], 8),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            selectbackground=pal["select_bg"],
            selectforeground=pal["fg"],
            bd=0,
            highlightthickness=0,
            activestyle="none",
            yscrollcommand=h_scroll.set,
        )
        self.hint_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=4)
        h_scroll.config(command=self.hint_listbox.yview)
        self.hint_listbox.bind("<<ListboxSelect>>", self._on_select)
        self.hint_listbox.bind("<Double-Button-1>", lambda _e: self.jump_to_selected())

        self.detail_title = tk.Label(
            right,
            text="Select an optimization hint",
            font=(pal["font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["accent"],
            anchor="w",
            wraplength=520,
            justify=tk.LEFT,
        )
        self.detail_title.pack(fill=tk.X, pady=(0, 6))

        self.detail_expl = tk.Label(
            right,
            text="The advisor checks 6502 peephole idioms, branch page crossings, zero-page candidates, dead code, and VIC-II raster budgets.",
            font=(pal["ui_font"], 9),
            bg=pal["surface"],
            fg=pal["fg"],
            anchor="w",
            wraplength=520,
            justify=tk.LEFT,
        )
        self.detail_expl.pack(fill=tk.X, pady=(0, 8))

        tk.Label(right, text="BEFORE / CURRENT CODE:", font=(pal["font"], 8, "bold"), bg=pal["surface"], fg=pal["danger"], anchor="w").pack(fill=tk.X)
        self.before_text = tk.Text(right, height=5, font=(pal["font"], 9), bg=pal["editor_bg"], fg=pal["danger"], bd=0, padx=8, pady=6)
        self.before_text.pack(fill=tk.X, pady=(2, 8))
        self.before_text.configure(state="disabled")

        tk.Label(right, text="SUGGESTED OPTIMIZATION:", font=(pal["font"], 8, "bold"), bg=pal["surface"], fg=pal["success"], anchor="w").pack(fill=tk.X)
        self.after_text = tk.Text(right, height=5, font=(pal["font"], 9), bg=pal["editor_bg"], fg=pal["success"], bd=0, padx=8, pady=6)
        self.after_text.pack(fill=tk.X, pady=(2, 10))
        self.after_text.configure(state="disabled")

        act = tk.Frame(right, bg=pal["surface"])
        act.pack(fill=tk.X, side=tk.BOTTOM)
        _make_btn(act, "Jump to Line", self.jump_to_selected, pal, accent=True, modern=modern).pack(side=tk.LEFT, padx=(0, 6))
        self.btn_apply_one = _make_btn(act, "Apply Safe Fix", self.apply_selected_fix, pal, success=True, modern=modern)
        self.btn_apply_one.pack(side=tk.LEFT)
        _make_btn(act, "Close", win.destroy, pal, modern=modern).pack(side=tk.RIGHT)

        win.bind("<Escape>", lambda _e: win.destroy())
        self.refresh()
        return win

    def set_filter(self, mode: str) -> None:
        self.filter_mode = mode
        self._render_hints()

    def refresh(self) -> OptimizationReport:
        source = self.parent.asm_text.get("1.0", "end-1c") if hasattr(self.parent, "asm_text") else ""
        symbols = getattr(self.parent, "_loaded_symbols", ()) or ()
        self.report = analyze_assembly(source, symbols=symbols)
        if self.win is not None and self.win.winfo_exists():
            self.summary_lbl.configure(text=self.report.summary())
            self._render_hints()
        return self.report

    def _render_hints(self) -> None:
        if self.win is None or not self.win.winfo_exists():
            return
        pal = _palette_for_parent(self.parent)
        if self.filter_mode == "fixable":
            items = [h for h in self.report.hints if h.auto_fixable]
        elif self.filter_mode in ("speed", "size", "warning"):
            items = [h for h in self.report.hints if h.category == self.filter_mode]
        else:
            items = list(self.report.hints)

        self.filtered_hints = items
        self.selected_hint = None
        self.hint_listbox.delete(0, tk.END)
        for idx, h in enumerate(items):
            span = f"L{h.line_start}" if h.line_start == h.line_end else f"L{h.line_start}-{h.line_end}"
            fix = " [FIX]" if h.auto_fixable else ""
            row = f"{span:<9s} [{h.rule_id:<17s}] ({h.savings_label:<13s}){fix} {h.title}"
            self.hint_listbox.insert(tk.END, row)
            if h.category == "warning":
                self.hint_listbox.itemconfigure(idx, fg=pal["warning"])
            elif h.auto_fixable:
                self.hint_listbox.itemconfigure(idx, fg=pal["success"])

    def _set_readonly(self, widget: tk.Text, value: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    def _on_select(self, _event=None) -> None:
        sel = self.hint_listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.filtered_hints):
            h = self.filtered_hints[idx]
            self.selected_hint = h
            self.detail_title.configure(text=f"L{h.line_start}: {h.title} ({h.savings_label})")
            self.detail_expl.configure(text=h.explanation)
            self._set_readonly(self.before_text, h.original_code)
            self._set_readonly(self.after_text, h.suggested_code)
            self.btn_apply_one.configure(state=tk.NORMAL if h.auto_fixable else tk.DISABLED)

    def jump_to_selected(self) -> None:
        if self.selected_hint is not None:
            _jump_parent_asm_to_line(self.parent, self.selected_hint.line_start)

    def apply_selected_fix(self) -> bool:
        if self.selected_hint is None or not self.selected_hint.auto_fixable:
            return False
        src = self.parent.asm_text.get("1.0", "end-1c")
        updated, ok = apply_optimization_fix(src, self.selected_hint)
        if not ok:
            return False
        self.parent._set_asm_text(updated)
        self.parent._write_log(f"✓ Applied 6502 optimization [{self.selected_hint.rule_id}] at L{self.selected_hint.line_start} ({self.selected_hint.savings_label}).")
        self.parent.notify(f"APPLIED {self.selected_hint.rule_id} ({self.selected_hint.savings_label})")
        self.refresh()
        return True

    def apply_all_safe(self) -> int:
        src = self.parent.asm_text.get("1.0", "end-1c")
        updated, count = apply_all_safe_fixes(src, self.report)
        if count > 0:
            self.parent._set_asm_text(updated)
            self.parent._write_log(f"✓ Applied {count} safe 6502 optimization(s) in ASM editor.")
            self.parent.notify(f"APPLIED {count} SAFE 6502 OPTIMIZATION(S)")
            self.refresh()
        else:
            self.parent.notify("NO SAFE AUTO-FIXES AVAILABLE", severity="information")
        return count


# ===========================================================================
# 3. Interactive In-IDE 6502/6510 Step Debugger Window
# ===========================================================================

class DebuggerWindow:
    """Full interactive 6502/6510 step debugger inside C64U Studio."""

    def __init__(self, parent: "C64StudioApp") -> None:
        self.parent = parent
        self.session = DebugSession()
        self.win: Optional[tk.Toplevel] = None
        self.disasm_lines: List[DisasmLine] = []
        self.mem_view_addr: int = 0x0810
        self.right_tab: str = "mem"
        self._reg_labels: Dict[str, tk.Label] = {}
        self._loaded_prg_path: Optional[Path] = None

    def load_prg(
        self,
        prg_or_path: bytes | Path | str,
        *,
        entry_addr: Optional[int] = None,
        source_text: Optional[str] = None,
    ) -> DebugSnapshot:
        symbols = getattr(self.parent, "_loaded_symbols", ()) or ()
        if isinstance(prg_or_path, (Path, str)):
            self._loaded_prg_path = Path(prg_or_path)
        src = source_text
        if src is None and hasattr(self.parent, "asm_text"):
            src = self.parent.asm_text.get("1.0", "end-1c")
        snap = self.session.load_prg(prg_or_path, entry_addr=entry_addr, symbols=symbols, source_text=src)
        self.mem_view_addr = self.session.entry_address
        self._refresh_ui(snap)
        return snap

    def show(self, prg_path: Optional[Path] = None) -> tk.Toplevel:
        if self.win is not None and self.win.winfo_exists():
            if prg_path is not None and prg_path.is_file():
                self.load_prg(prg_path)
            else:
                self._refresh_ui(self.session.snapshot())
            self.win.lift()
            self.win.focus_set()
            return self.win

        pal = _palette_for_parent(self.parent)
        modern = self.parent.is_modern_ui() and HAS_MODERNTTK
        win = tk.Toplevel(self.parent.root)
        win.title("C64U Studio — Interactive 6502/6510 Step Debugger")
        win.geometry("1120x700")
        win.configure(bg=pal["bg"])
        self.win = win

        # 1. Execution Control Bar
        ctrl = tk.Frame(win, bg=pal["surface"], padx=10, pady=8)
        ctrl.pack(fill=tk.X)

        _make_btn(ctrl, "Build & Load", self.action_build_and_load, pal, accent=True, modern=modern).pack(side=tk.LEFT, padx=(0, 8))
        _make_btn(ctrl, "▶ Run [F5]", self.action_run, pal, success=True, modern=modern).pack(side=tk.LEFT, padx=2)
        _make_btn(ctrl, "Step Into [F11]", self.action_step_into, pal, modern=modern).pack(side=tk.LEFT, padx=2)
        _make_btn(ctrl, "Step Over [F10]", self.action_step_over, pal, modern=modern).pack(side=tk.LEFT, padx=2)
        _make_btn(ctrl, "Step Out [⇧F11]", self.action_step_out, pal, modern=modern).pack(side=tk.LEFT, padx=2)
        _make_btn(ctrl, "Run to Sel", self.action_run_to_selected, pal, modern=modern).pack(side=tk.LEFT, padx=2)
        _make_btn(ctrl, "Reset", self.action_reset, pal, danger=True, modern=modern).pack(side=tk.LEFT, padx=(6, 8))
        _make_btn(ctrl, "Sync .MON", self.action_sync_breakpoints_to_mon, pal, modern=modern).pack(side=tk.RIGHT)

        # 2. Live CPU Register & Raster Strip
        reg_bar = tk.Frame(win, bg=pal["surface_alt"], padx=10, pady=6)
        reg_bar.pack(fill=tk.X, padx=8, pady=(6, 0))

        self._reg_labels = {}
        for key in ("PC", "A", "X", "Y", "SP", "P", "CYCLES", "RASTER", "FRAME"):
            lbl = tk.Label(
                reg_bar,
                text=f"{key}: --",
                font=(pal["font"], 9, "bold"),
                bg=pal["surface_alt"],
                fg=pal["fg"],
                padx=8,
            )
            lbl.pack(side=tk.LEFT)
            self._reg_labels[key] = lbl

        self.status_lbl = tk.Label(
            win,
            text="Load a compiled .PRG or click 'Build & Load' to begin stepping.",
            font=(pal["font"], 8),
            bg=pal["bg"],
            fg=pal["accent"],
            anchor="w",
            padx=12,
            pady=4,
        )
        self.status_lbl.pack(fill=tk.X)

        # 3. Main Split: Disassembly (Left) + Inspector Tabs (Right)
        body = tk.PanedWindow(win, orient=tk.HORIZONTAL, bg=pal["bg"], sashwidth=5, bd=0)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=(2, 8))

        left = tk.Frame(body, bg=pal["editor_bg"])
        right = tk.Frame(body, bg=pal["surface"])
        body.add(left, minsize=460, width=560)
        body.add(right, minsize=460, width=530)

        dis_hdr = tk.Label(
            left,
            text="BP PC  ADDR   BYTES     SYMBOL         INSTRUCTION  (Double-click to toggle breakpoint)",
            font=(pal["font"], 8, "bold"),
            bg=pal["surface_alt"],
            fg=pal["muted"],
            anchor="w",
            padx=6,
            pady=4,
        )
        dis_hdr.pack(fill=tk.X)

        dis_wrap = tk.Frame(left, bg=pal["editor_bg"])
        dis_wrap.pack(fill=tk.BOTH, expand=True)
        d_scroll = StudioScrollbar(dis_wrap, orient="vertical") if modern else tk.Scrollbar(dis_wrap, orient="vertical")
        d_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.disasm_listbox = tk.Listbox(
            dis_wrap,
            font=(pal["font"], 9),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            selectbackground=pal["select_bg"],
            selectforeground=pal["fg"],
            bd=0,
            highlightthickness=0,
            activestyle="none",
            yscrollcommand=d_scroll.set,
        )
        self.disasm_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=4)
        d_scroll.config(command=self.disasm_listbox.yview)
        self.disasm_listbox.bind("<Double-Button-1>", self._on_toggle_disasm_bp)

        # Right inspector tab switcher
        rtab_bar = tk.Frame(right, bg=pal["surface_alt"], padx=6, pady=5)
        rtab_bar.pack(fill=tk.X)
        for tid, label in (
            ("mem", "Memory"),
            ("bp", "Breakpoints"),
            ("trace", "Stack & Trace"),
            ("screen", "C64 Screen"),
        ):
            _make_btn(rtab_bar, label, lambda k=tid: self._switch_right_tab(k), pal, modern=modern).pack(side=tk.LEFT, padx=2)

        self.right_stack = tk.Frame(right, bg=pal["surface"])
        self.right_stack.pack(fill=tk.BOTH, expand=True)

        # --- Right Pane A: Memory Hex Dump & Poke ---
        self.pane_mem = tk.Frame(self.right_stack, bg=pal["surface"], padx=6, pady=6)
        mem_top = tk.Frame(self.pane_mem, bg=pal["surface"])
        mem_top.pack(fill=tk.X, pady=(0, 4))
        tk.Label(mem_top, text="Addr:", font=(pal["font"], 8, "bold"), bg=pal["surface"], fg=pal["muted"]).pack(side=tk.LEFT)
        self.mem_addr_var = tk.StringVar(master=win, value="$0810")
        mem_ent = StudioEntry(mem_top, textvariable=self.mem_addr_var, width=8, height=26) if modern else tk.Entry(mem_top, textvariable=self.mem_addr_var, width=8, font=(pal["font"], 8), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT)
        mem_ent.pack(side=tk.LEFT, padx=4)
        mem_ent.bind("<Return>", lambda _e: self._goto_mem_entry())
        _make_btn(mem_top, "Go", self._goto_mem_entry, pal, accent=True, modern=modern).pack(side=tk.LEFT, padx=(0, 6))
        for q_lbl, q_addr in (("ZP", 0x0000), ("Stack", 0x0100), ("Scr", 0x0400), ("Code", 0x0810), ("VIC", 0xD000), ("SID", 0xD400)):
            _make_btn(mem_top, q_lbl, lambda a=q_addr: self._jump_mem(a), pal, modern=modern).pack(side=tk.LEFT, padx=1)

        self.mem_text = tk.Text(
            self.pane_mem,
            font=(pal["font"], 8),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            bd=0,
            padx=6,
            pady=6,
            wrap="none",
        )
        self.mem_text.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        self.mem_text.configure(state="disabled")

        poke_bar = tk.Frame(self.pane_mem, bg=pal["surface"])
        poke_bar.pack(fill=tk.X)
        tk.Label(poke_bar, text="Patch $ADDR:", font=(pal["font"], 8), bg=pal["surface"], fg=pal["muted"]).pack(side=tk.LEFT)
        self.poke_addr_var = tk.StringVar(master=win, value="$D020")
        tk.Entry(poke_bar, textvariable=self.poke_addr_var, width=8, font=(pal["font"], 8), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT).pack(side=tk.LEFT, padx=4)
        tk.Label(poke_bar, text="Byte:", font=(pal["font"], 8), bg=pal["surface"], fg=pal["muted"]).pack(side=tk.LEFT)
        self.poke_val_var = tk.StringVar(master=win, value="$01")
        tk.Entry(poke_bar, textvariable=self.poke_val_var, width=6, font=(pal["font"], 8), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT).pack(side=tk.LEFT, padx=4)
        _make_btn(poke_bar, "Poke", self._apply_mem_poke, pal, accent=True, modern=modern).pack(side=tk.LEFT, padx=4)

        # --- Right Pane B: Breakpoints & Watchpoints ---
        self.pane_bp = tk.Frame(self.right_stack, bg=pal["surface"], padx=6, pady=6)
        bp_add = tk.Frame(self.pane_bp, bg=pal["surface"])
        bp_add.pack(fill=tk.X, pady=(0, 6))
        tk.Label(bp_add, text="BP ($addr/sym [if cond]):", font=(pal["font"], 8), bg=pal["surface"], fg=pal["muted"]).pack(side=tk.LEFT)
        self.bp_spec_var = tk.StringVar(master=win, value="")
        bp_ent = tk.Entry(bp_add, textvariable=self.bp_spec_var, width=22, font=(pal["font"], 8), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT)
        bp_ent.pack(side=tk.LEFT, padx=4, fill=tk.X, expand=True)
        bp_ent.bind("<Return>", lambda _e: self._add_bp_from_entry())
        _make_btn(bp_add, "Add BP", self._add_bp_from_entry, pal, accent=True, modern=modern).pack(side=tk.LEFT, padx=2)
        _make_btn(bp_add, "Watch", self._add_watch_from_entry, pal, modern=modern).pack(side=tk.LEFT, padx=2)

        self.bp_listbox = tk.Listbox(
            self.pane_bp,
            font=(pal["font"], 8),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            selectbackground=pal["select_bg"],
            bd=0,
            highlightthickness=0,
            activestyle="none",
        )
        self.bp_listbox.pack(fill=tk.BOTH, expand=True, pady=(0, 6))

        bp_btns = tk.Frame(self.pane_bp, bg=pal["surface"])
        bp_btns.pack(fill=tk.X)
        _make_btn(bp_btns, "Remove Selected", self._remove_selected_bp, pal, danger=True, modern=modern).pack(side=tk.LEFT, padx=(0, 6))
        _make_btn(bp_btns, "Import @break", self._import_source_bps, pal, modern=modern).pack(side=tk.LEFT)

        # --- Right Pane C: Stack & Execution Trace ---
        self.pane_trace = tk.Frame(self.right_stack, bg=pal["surface"], padx=6, pady=6)
        tk.Label(self.pane_trace, text="STACK ($0100-$01FF) & EXECUTION TRACE:", font=(pal["font"], 8, "bold"), bg=pal["surface"], fg=pal["muted"], anchor="w").pack(fill=tk.X)
        self.trace_text = tk.Text(
            self.pane_trace,
            font=(pal["font"], 8),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            bd=0,
            padx=6,
            pady=6,
            wrap="none",
        )
        self.trace_text.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        self.trace_text.configure(state="disabled")

        # --- Right Pane D: Simulated C64 40x25 Screen ---
        self.pane_screen = tk.Frame(self.right_stack, bg=pal["surface"], padx=6, pady=6)
        self.screen_info_lbl = tk.Label(self.pane_screen, text="VIC-II Screen RAM ($0400-$07E7)", font=(pal["font"], 8, "bold"), bg=pal["surface"], fg=pal["accent"], anchor="w")
        self.screen_info_lbl.pack(fill=tk.X, pady=(0, 4))
        self.screen_text = tk.Text(
            self.pane_screen,
            font=(pal["font"], 9),
            bg="#352879",
            fg="#70A4B2",
            bd=4,
            relief=tk.SOLID,
            padx=8,
            pady=6,
            width=42,
            height=26,
            wrap="none",
        )
        self.screen_text.pack(fill=tk.BOTH, expand=True)
        self.screen_text.configure(state="disabled")

        self._switch_right_tab("mem")

        # Debugger hotkeys
        win.bind("<F5>", lambda _e: self.action_run())
        win.bind("<F11>", lambda _e: self.action_step_into())
        win.bind("<F10>", lambda _e: self.action_step_over())
        win.bind("<Shift-F11>", lambda _e: self.action_step_out())
        win.bind("<Escape>", lambda _e: win.destroy())

        # Auto-load target PRG if provided or already built in Studio
        candidate = prg_path or getattr(self.parent, "last_prg_path", None) or getattr(self.parent, "binary_source", None)
        if candidate is not None and Path(candidate).is_file():
            try:
                self.load_prg(Path(candidate))
            except Exception as exc:
                self.status_lbl.configure(text=f"Could not load {Path(candidate).name}: {exc}")
        else:
            self._refresh_ui(self.session.snapshot())
        return win

    def _switch_right_tab(self, tab_id: str) -> None:
        self.right_tab = tab_id
        for p in (self.pane_mem, self.pane_bp, self.pane_trace, self.pane_screen):
            p.pack_forget()
        target = {
            "mem": self.pane_mem,
            "bp": self.pane_bp,
            "trace": self.pane_trace,
            "screen": self.pane_screen,
        }.get(tab_id, self.pane_mem)
        target.pack(fill=tk.BOTH, expand=True)
        self._refresh_right_inspector()

    def _refresh_ui(self, snap: DebugSnapshot) -> None:
        if self.win is None or not self.win.winfo_exists():
            return
        pal = _palette_for_parent(self.parent)
        values = {
            "PC": f"PC:${snap.pc:04X}",
            "A": f"A:${snap.a:02X}",
            "X": f"X:${snap.x:02X}",
            "Y": f"Y:${snap.y:02X}",
            "SP": f"SP:${snap.sp:02X}",
            "P": f"P:{snap.flags_str}",
            "CYCLES": f"CYC:{snap.cycles:,}",
            "RASTER": f"LINE:{snap.raster_line:03d}",
            "FRAME": f"FRM:{snap.frame}",
        }
        for k, txt in values.items():
            lbl = self._reg_labels.get(k)
            if lbl is not None:
                lbl.configure(
                    text=txt,
                    fg=pal["warning"] if k in snap.changed_regs else (pal["accent"] if k == "PC" else pal["fg"]),
                )

        sym_tag = f" [{snap.current_symbol}]" if snap.current_symbol else ""
        src_tag = f" (L{snap.current_source_line})" if snap.current_source_line else ""
        self.status_lbl.configure(text=f"{snap.stop_reason}  |  Next: ${snap.pc:04X}{sym_tag}{src_tag}: {snap.current_disasm}")

        # Refresh disassembly window centered around PC
        self.disasm_lines = self.session.disassemble_window(start_addr=snap.pc, count=30)
        self.disasm_listbox.delete(0, tk.END)
        for idx, line in enumerate(self.disasm_lines):
            bp_mk = "●" if line.has_breakpoint else " "
            pc_mk = "▶" if line.is_pc else " "
            sym_str = (line.symbol or "")[:14]
            row = f"{bp_mk} {pc_mk} ${line.address:04X}  {line.hex_bytes:<8s}  {sym_str:<14s} {line.text}"
            self.disasm_listbox.insert(tk.END, row)
            if line.is_pc:
                self.disasm_listbox.itemconfigure(idx, bg=pal["select_bg"], fg=pal["warning"])
            elif line.has_breakpoint:
                self.disasm_listbox.itemconfigure(idx, fg=pal["danger"])

        # Highlight corresponding source line in C64U Studio's ASM editor when known
        if snap.current_source_line is not None and hasattr(self.parent, "asm_text"):
            try:
                self.parent.asm_text.tag_remove("find_match", "1.0", tk.END)
                self.parent.asm_text.tag_add("find_match", f"{snap.current_source_line}.0", f"{snap.current_source_line}.end")
                self.parent.asm_text.see(f"{snap.current_source_line}.0")
            except Exception:
                pass

        self._refresh_right_inspector()

    def _refresh_right_inspector(self) -> None:
        if self.win is None or not self.win.winfo_exists():
            return
        if self.right_tab == "mem":
            dump = self.session.format_hex_dump(self.mem_view_addr, length=256)
            self.mem_text.configure(state="normal")
            self.mem_text.delete("1.0", tk.END)
            self.mem_text.insert("1.0", dump)
            self.mem_text.configure(state="disabled")
        elif self.right_tab == "bp":
            self.bp_listbox.delete(0, tk.END)
            for bp in sorted(self.session.breakpoints.values(), key=lambda b: b.address):
                lbl = f" ({bp.label})" if bp.label else ""
                cond = f" if {bp.condition}" if bp.condition else ""
                self.bp_listbox.insert(tk.END, f"BP  {bp.hex_address}{lbl}{cond}  [hits:{bp.hit_count}]")
            for wp in sorted(self.session.watchpoints):
                self.bp_listbox.insert(tk.END, f"WP  ${wp:04X} (write watchpoint)")
        elif self.right_tab == "trace":
            lines = ["=== STACK ($0100 + SP) ==="]
            stk = self.session.stack_entries(16)
            if stk:
                lines.append("  " + "  ".join(f"${a:04X}:${v:02X}" for a, v in stk[:8]))
                if len(stk) > 8:
                    lines.append("  " + "  ".join(f"${a:04X}:${v:02X}" for a, v in stk[8:]))
            else:
                lines.append("  (stack empty)")
            lines.append("")
            lines.append("=== RECENT EXECUTION TRACE ===")
            for tr in reversed(list(self.session.trace)[-40:]):
                lines.append(
                    f"#{tr.step:<5d} ${tr.pc:04X} {tr.instruction:<18s} "
                    f"A:{tr.a:02X} X:{tr.x:02X} Y:{tr.y:02X} SP:{tr.sp:02X} (+{tr.cycles_delta}c)"
                )
            self.trace_text.configure(state="normal")
            self.trace_text.delete("1.0", tk.END)
            self.trace_text.insert("1.0", "\n".join(lines))
            self.trace_text.configure(state="disabled")
        elif self.right_tab == "screen":
            snap = self.session.snapshot()
            self.screen_info_lbl.configure(
                text=f"VIC-II Screen RAM ($0400-$07E7) | Border=${snap.border_color:02X}  BG=${snap.bg_color:02X}  Raster={snap.raster_line}"
            )
            scr = "\n".join(self.session.render_screen_lines())
            self.screen_text.configure(state="normal")
            self.screen_text.delete("1.0", tk.END)
            self.screen_text.insert("1.0", scr)
            self.screen_text.configure(state="disabled")

    # ---- Debugger UI Actions ----

    def action_build_and_load(self) -> None:
        def _on_built(prg: Optional[Path]) -> None:
            if prg and prg.is_file():
                self.load_prg(prg)

        self.parent.action_build(_on_built, package_extra=False, _skip_save_prompt=True)

    def action_step_into(self) -> DebugSnapshot:
        snap = self.session.step_into()
        self._refresh_ui(snap)
        return snap

    def action_step_over(self) -> DebugSnapshot:
        snap = self.session.step_over()
        self._refresh_ui(snap)
        return snap

    def action_step_out(self) -> DebugSnapshot:
        snap = self.session.step_out()
        self._refresh_ui(snap)
        return snap

    def action_run(self) -> DebugSnapshot:
        snap = self.session.run()
        self._refresh_ui(snap)
        return snap

    def action_run_to_selected(self) -> Optional[DebugSnapshot]:
        sel = self.disasm_listbox.curselection()
        if not sel:
            return None
        idx = int(sel[0])
        if 0 <= idx < len(self.disasm_lines):
            snap = self.session.run_to_address(self.disasm_lines[idx].address)
            self._refresh_ui(snap)
            return snap
        return None

    def action_reset(self) -> DebugSnapshot:
        snap = self.session.reset()
        self._refresh_ui(snap)
        return snap

    def _on_toggle_disasm_bp(self, _event=None) -> None:
        sel = self.disasm_listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.disasm_lines):
            self.session.toggle_breakpoint(self.disasm_lines[idx].address)
            self._refresh_ui(self.session.snapshot())

    def _parse_hex_or_sym(self, text: str) -> Optional[int]:
        raw = text.strip()
        if not raw:
            return None
        if raw.lower() in self.session.symbol_to_addr:
            return self.session.symbol_to_addr[raw.lower()]
        if raw.startswith("$"):
            try:
                return int(raw[1:], 16) & 0xFFFF
            except ValueError:
                return None
        if raw.lower().startswith("0x"):
            try:
                return int(raw, 16) & 0xFFFF
            except ValueError:
                return None
        try:
            return int(raw, 16) & 0xFFFF
        except ValueError:
            return None

    def _jump_mem(self, addr: int) -> None:
        self.mem_view_addr = addr & 0xFFFF
        self.mem_addr_var.set(f"${self.mem_view_addr:04X}")
        self._refresh_right_inspector()

    def _goto_mem_entry(self) -> None:
        addr = self._parse_hex_or_sym(self.mem_addr_var.get())
        if addr is not None:
            self._jump_mem(addr)

    def _apply_mem_poke(self) -> None:
        addr = self._parse_hex_or_sym(self.poke_addr_var.get())
        val = self._parse_hex_or_sym(self.poke_val_var.get())
        if addr is not None and val is not None:
            self.session.wr(addr, val & 0xFF)
            self._refresh_ui(self.session.snapshot())

    def _add_bp_from_entry(self) -> None:
        spec = self.bp_spec_var.get().strip()
        if not spec:
            return
        resolved = resolve_breakpoint_spec(spec, self.session.symbols)
        if resolved is not None:
            self.session.add_breakpoint(resolved.address, condition=resolved.condition, label=resolved.label)
        else:
            addr = self._parse_hex_or_sym(spec.split()[0])
            if addr is not None:
                cond = None
                if " if " in spec.lower():
                    cond = spec[spec.lower().index(" if ") + 4 :].strip()
                self.session.add_breakpoint(addr, condition=cond)
        self.bp_spec_var.set("")
        self._refresh_ui(self.session.snapshot())

    def _add_watch_from_entry(self) -> None:
        addr = self._parse_hex_or_sym(self.bp_spec_var.get().strip().split()[0] if self.bp_spec_var.get().strip() else "")
        if addr is not None:
            self.session.add_watchpoint(addr)
            self.bp_spec_var.set("")
            self._refresh_right_inspector()

    def _remove_selected_bp(self) -> None:
        sel = self.bp_listbox.curselection()
        if not sel:
            return
        text = self.bp_listbox.get(int(sel[0]))
        m = re.search(r"\$([0-9A-Fa-f]{4})", text)
        if not m:
            return
        addr = int(m.group(1), 16)
        if text.startswith("WP"):
            self.session.remove_watchpoint(addr)
        else:
            self.session.remove_breakpoint(addr)
        self._refresh_ui(self.session.snapshot())

    def _import_source_bps(self) -> None:
        src = self.parent.asm_text.get("1.0", "end-1c") if hasattr(self.parent, "asm_text") else ""
        added = self.session.import_source_breakpoints(src)
        self.status_lbl.configure(text=f"Imported {len(added)} @break annotation(s) from source.")
        self._refresh_ui(self.session.snapshot())

    def action_sync_breakpoints_to_mon(self) -> None:
        target = self._loaded_prg_path or getattr(self.parent, "last_prg_path", None) or getattr(self.parent, "loaded_file", None)
        if target is None:
            self.parent.notify("BUILD OR LOAD A .PRG FIRST TO SYNC .MON", severity="warning")
            return
        mon_bps = self.session.export_monitor_breakpoints()
        res = sync_monitor_session(
            target,
            extra_breakpoints=[bp.address for bp in mon_bps],
            source_path=getattr(self.parent, "loaded_file", None),
        )
        if res.ok:
            self.parent._write_log(f"✓ Synced IDE Debugger breakpoints -> {res.summary()}")
            self.parent.notify(f"SYNCED {len(mon_bps)} BREAKPOINT(S) TO .MON")
        else:
            self.parent.notify(res.summary(), severity="error")


# ===========================================================================
# 4. PETSCII Quick Insert Modal for BASIC V2 / pBASIC Editor
# ===========================================================================

class PetsciiPickerModal:
    """Compact popup picker to insert C64 PETSCII control/color tags into the BASIC editor."""

    def show_tk(self, parent: "C64StudioApp", on_insert: Callable[[str], None]) -> tk.Toplevel:
        pal = _palette_for_parent(parent)
        modern = parent.is_modern_ui() and HAS_MODERNTTK
        dlg = tk.Toplevel(parent.root)
        dlg.title("Insert C64 PETSCII Control / Color Tag")
        dlg.geometry("540x360")
        dlg.configure(bg=pal["bg"])

        tk.Label(
            dlg,
            text="Click a PETSCII control or color code to insert at cursor inside BASIC strings:",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["bg"],
            fg=pal["accent"],
            anchor="w",
            padx=12,
            pady=8,
        ).pack(fill=tk.X)

        grid = tk.Frame(dlg, bg=pal["bg"], padx=10, pady=4)
        grid.pack(fill=tk.BOTH, expand=True)

        cols = 4
        for idx, (label, tag) in enumerate(PETSCII_QUICK_INSERT):
            r, c = divmod(idx, cols)
            btn = _make_btn(
                grid,
                f"{tag}  {label}",
                lambda t=tag: (on_insert(t), dlg.destroy()),
                pal,
                modern=modern,
            )
            btn.grid(row=r, column=c, sticky="ew", padx=3, pady=3)
        for c in range(cols):
            grid.columnconfigure(c, weight=1)

        footer = tk.Frame(dlg, bg=pal["bg"], padx=10, pady=8)
        footer.pack(fill=tk.X)
        _make_btn(footer, "Close (Esc)", dlg.destroy, pal, modern=modern).pack(side=tk.RIGHT)
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        return dlg
