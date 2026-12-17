"""
Native Python Commodore 64 Sprite & Animation Studio Window for C64U Studio.

First-class desktop window supporting Commodore 64 VIC-II sprites (Hi-Res, Multicolor,
Overlay, and Meta-Sprites).

Follows C64U Studio's active UI style (ModernTtk Fluent or Retro C64) automatically and
integrates directly with:
- C64U Studio's active editor tabs ("Send to Studio Editor" & "Find in Game" / "Re-Insert Code")
- C64U hardware DMA ("Run on C64U (DMA)") using Studio's configured IP/port/password
- Headless VIC-II simulator (`c64sim`) live preview
- AI/Image import with clipboard paste (`Ctrl+V`), AI edge de-fading, CIELAB C64
  palette snapping, sprite-sheet slicing, and pixel-by-pixel or auto conversion
- Procedural & AI smooth animation generators (keyframe tweening, motion cycles, onion-skin)
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image, ImageTk

from .compiler import CrossCompiler
from .gamedev import tools_root
from .modern_ui import (
    HAS_MODERNTTK,
    ModalStyle,
    StudioBadge,
    StudioButton,
    StudioCheckbox,
    StudioCombobox,
    StudioEntry,
    StudioScrollbar,
    StudioSwitch,
    is_modern_ui,
    mtk,
)
from .sprite import (
    PLATFORM_SPECS,
    MultiPlatformSpriteFrame,
    SpriteAnimationProject,
    copy_to_clipboard,
    create_commodore_logo_sprite,
    get_platform_palette,
    hex_to_rgb,
)
from .sprite_animator import (
    generate_ai_animation_frames,
    generate_motion_cycle,
    tween_keyframes,
)
from .sprite_import import import_image_to_frames
from .sprite_scanner import (
    DiscoveredSpriteGroup,
    reinsert_sprite_group,
    reinsert_sprite_group_detailed,
    scan_game_sprites,
)


TOOL_SPECS: Tuple[Tuple[str, str, str], ...] = (
    ("pen", "Pen (B)", "b"),
    ("eraser", "Erase (E)", "e"),
    ("fill", "Fill (G)", "g"),
    ("dropper", "Pick (I)", "i"),
    ("line", "Line (L)", "l"),
    ("rect", "Rect (R)", "r"),
    ("ellipse", "Oval (O)", "o"),
)

MOTION_PRESETS: Tuple[str, ...] = (
    "walk_cycle",
    "hover_bob",
    "rotate_bank",
    "pulse_breathe",
    "explode_dissolve",
)


def _legacy_sprite_to_frame(legacy_spr: Any, name: str = "frame_0") -> MultiPlatformSpriteFrame:
    mode = "multicolor" if str(getattr(legacy_spr.mode, "value", legacy_spr.mode)) == "multicolor" else "hires"
    slots = (
        [legacy_spr.bg_color, legacy_spr.extra_color_1, legacy_spr.color, legacy_spr.extra_color_2]
        if mode == "multicolor"
        else [legacy_spr.bg_color, legacy_spr.color]
    )
    return MultiPlatformSpriteFrame(
        platform="c64",
        mode=mode,
        width=legacy_spr.WIDTH,
        height=legacy_spr.HEIGHT,
        name=name,
        color_slots=slots,
        grid=[list(row) for row in legacy_spr.grid],
    )


class SpriteStudioWindow:
    """
    Native Python Commodore 64 Sprite Generator, Tidy-Up Importer, and Animation Studio.
    Adapts automatically to ModernTtk or Retro C64 styling based on ``parent.ui_mode``.
    """

    MAX_UNDO = 50

    def __init__(
        self,
        parent: Any,
        retro_theme: Dict[str, Any],
        *,
        on_send_to_editor: Optional[Callable[[str, str, str], None]] = None,
        on_scan_game_sprites: Optional[Callable[[], List[DiscoveredSpriteGroup]]] = None,
        on_reinsert_sprite_group: Optional[
            Callable[[DiscoveredSpriteGroup, List[MultiPlatformSpriteFrame]], Tuple[bool, str]]
        ] = None,
        initial_tab: str = "animate",
    ) -> None:
        self.parent = parent
        self.retro_theme = retro_theme
        self.on_send_to_editor = on_send_to_editor
        self.on_scan_game_sprites = on_scan_game_sprites
        self.on_reinsert_sprite_group = on_reinsert_sprite_group
        self._initial_tab = initial_tab
        self.ms = ModalStyle(parent, retro_theme)
        self.win: Optional[tk.Toplevel] = None
        self.discovered_groups: List[DiscoveredSpriteGroup] = []
        self.active_source_group: Optional[DiscoveredSpriteGroup] = None
        self._group_thumb_photos: List[ImageTk.PhotoImage] = []
        self._group_card_widgets: List[tk.Widget] = []
        self.game_groups_canvas: Optional[tk.Canvas] = None
        self.game_groups_inner: Optional[tk.Widget] = None
        self.game_status_lbl: Optional[tk.Label] = None
        self.linked_source_lbl: Optional[tk.Label] = None
        self.find_game_btn: Any = None
        self.reinsert_btn: Any = None
        self.reinsert_tab_btn: Any = None
        self._last_scan_folder: Optional[Path] = None

        # Project state (starts with the iconic Commodore chickenhead logo ready to edit!)
        initial_frame = _legacy_sprite_to_frame(create_commodore_logo_sprite(), name="frame_0")
        self.project = SpriteAnimationProject(
            name="c64_logo",
            platform="c64",
            mode="multicolor",
            width=24,
            height=21,
            fps=8,
            frames=[initial_frame],
        )
        self.current_frame_idx: int = 0
        self.active_tool: str = "pen"
        self.active_slot: int = 2  # Main sprite color slot in C64 MC
        self.zoom_px: int = 22

        # Drawing & undo state
        self._undo_stack: List[Dict[str, Any]] = []
        self._redo_stack: List[Dict[str, Any]] = []
        self._drag_active: bool = False
        self._drag_button: int = 1
        self._shape_start: Optional[Tuple[int, int]] = None
        self._hover_pos: Optional[Tuple[int, int]] = None
        self._loaded_source_image_bytes: Optional[bytes] = None

        # Animation playback state
        self._playing: bool = False
        self._play_after_id: Optional[str] = None
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._sim_photo: Optional[ImageTk.PhotoImage] = None
        self._thumb_photos: List[ImageTk.PhotoImage] = []
        self._thumb_buttons: List[Any] = []

        # Widget refs (populated in show())
        self.tool_buttons: Dict[str, Any] = {}
        self.slot_buttons: List[Any] = []
        self.palette_buttons: List[tk.Button] = []
        self.canvas: Optional[tk.Canvas] = None
        self.preview_canvas: Optional[tk.Canvas] = None
        self.code_text: Optional[tk.Text] = None
        self.status_lbl: Optional[tk.Label] = None
        self.frame_info_lbl: Optional[tk.Label] = None
        self.undo_btn: Any = None
        self.redo_btn: Any = None
        self.play_btn: Any = None
        self.import_status_lbl: Optional[tk.Label] = None
        self.anim_status_lbl: Optional[tk.Label] = None
        self.hw_status_lbl: Optional[tk.Label] = None
        self.filmstrip_inner: Optional[tk.Widget] = None
        self.slots_container: Optional[tk.Widget] = None
        self.palette_container: Optional[tk.Widget] = None
        self.right_tabs: Dict[str, tk.Widget] = {}
        self.right_tab_btns: Dict[str, Any] = {}
        self.active_right_tab: str = "animate"

        # Tk variables
        self.name_var: Optional[tk.StringVar] = None
        self.mode_var: Optional[tk.StringVar] = None
        self.size_var: Optional[tk.StringVar] = None
        self.preset_var: Optional[tk.StringVar] = None
        self.export_fmt_var: Optional[tk.StringVar] = None
        self.show_grid_var: Optional[tk.BooleanVar] = None
        self.onion_skin_var: Optional[tk.BooleanVar] = None
        self.mirror_x_var: Optional[tk.BooleanVar] = None
        self.mirror_y_var: Optional[tk.BooleanVar] = None
        self.filled_shape_var: Optional[tk.BooleanVar] = None
        self.fps_var: Optional[tk.StringVar] = None
        self.motion_preset_var: Optional[tk.StringVar] = None
        self.motion_frames_var: Optional[tk.StringVar] = None
        self.motion_intensity_var: Optional[tk.StringVar] = None
        self.tween_count_var: Optional[tk.StringVar] = None
        self.ai_prompt_var: Optional[tk.StringVar] = None
        self.bg_tol_var: Optional[tk.StringVar] = None
        self.alpha_cut_var: Optional[tk.StringVar] = None
        self.defade_var: Optional[tk.StringVar] = None
        self.sample_mode_var: Optional[tk.StringVar] = None
        self.sheet_rows_var: Optional[tk.StringVar] = None
        self.sheet_cols_var: Optional[tk.StringVar] = None
        self.auto_crop_var: Optional[tk.BooleanVar] = None
        self.preserve_aspect_var: Optional[tk.BooleanVar] = None
        self.auto_islands_var: Optional[tk.BooleanVar] = None
        self.lock_palette_var: Optional[tk.BooleanVar] = None

    @property
    def current_frame(self) -> MultiPlatformSpriteFrame:
        self.current_frame_idx = max(0, min(len(self.project.frames) - 1, self.current_frame_idx))
        return self.project.frames[self.current_frame_idx]

    # -------------------------------------------------------------------------
    # Window Construction
    # -------------------------------------------------------------------------

    def show(self) -> tk.Toplevel:
        if self.win is not None and self.win.winfo_exists():
            self.win.lift()
            self.win.focus_force()
            return self.win

        ms = self.ms
        win = tk.Toplevel(self.parent.root)
        self.win = win
        ms.configure_window(
            win,
            title="C64U Sprite & Animation Studio — Commodore 64 (VIC-II)"
            if ms.is_modern
            else "C64U SPRITE & ANIMATION STUDIO // COMMODORE 64",
            geometry="1340x860",
            minsize=(1120, 720),
            transient=False,
        )
        win.protocol("WM_DELETE_WINDOW", self.close)

        # Initialize Tk variables bound to this window
        self.name_var = tk.StringVar(master=win, value=self.project.name)
        self.mode_var = tk.StringVar(master=win, value=self.project.mode)
        self.size_var = tk.StringVar(master=win, value=f"{self.project.width}x{self.project.height}")
        self.preset_var = tk.StringVar(master=win, value="Commodore Logo")
        self.export_fmt_var = tk.StringVar(master=win, value="c64_kickass")
        self.show_grid_var = tk.BooleanVar(master=win, value=True)
        self.onion_skin_var = tk.BooleanVar(master=win, value=False)
        self.mirror_x_var = tk.BooleanVar(master=win, value=False)
        self.mirror_y_var = tk.BooleanVar(master=win, value=False)
        self.filled_shape_var = tk.BooleanVar(master=win, value=False)
        self.fps_var = tk.StringVar(master=win, value=str(self.project.fps))
        self.motion_preset_var = tk.StringVar(master=win, value="hover_bob")
        self.motion_frames_var = tk.StringVar(master=win, value="4")
        self.motion_intensity_var = tk.StringVar(master=win, value="1.0")
        self.tween_count_var = tk.StringVar(master=win, value="2")
        self.ai_prompt_var = tk.StringVar(master=win, value="smooth thruster flame and hover cycle")
        self.bg_tol_var = tk.StringVar(master=win, value="38")
        self.alpha_cut_var = tk.StringVar(master=win, value="128")
        self.defade_var = tk.StringVar(master=win, value="0.65")
        self.sample_mode_var = tk.StringVar(master=win, value="dominant")
        self.sheet_rows_var = tk.StringVar(master=win, value="1")
        self.sheet_cols_var = tk.StringVar(master=win, value="1")
        self.auto_crop_var = tk.BooleanVar(master=win, value=True)
        self.preserve_aspect_var = tk.BooleanVar(master=win, value=True)
        self.auto_islands_var = tk.BooleanVar(master=win, value=False)
        self.lock_palette_var = tk.BooleanVar(master=win, value=False)

        self._build_top_bar(win)
        self._build_main_workspace(win)
        self._build_status_bar(win)
        self._bind_shortcuts(win)

        # Initial render
        self._rebuild_slot_buttons()
        self._rebuild_palette_swatches()
        self._sync_tool_buttons()
        self._refresh_all()
        if self._initial_tab == "game":
            self.action_scan_game_sprites()

        # Start Sprite Studio maximized/zoomed for maximum canvas & toolbar workspace
        try:
            win.state("zoomed")
        except tk.TclError:
            try:
                win.attributes("-zoomed", True)
            except tk.TclError:
                pass

        return win

    def close(self) -> None:
        self._stop_playback()
        if self.win is not None and self.win.winfo_exists():
            self.win.destroy()

    def _build_top_bar(self, win: tk.Toplevel) -> None:
        ms = self.ms
        top = ms.frame(win, surface="surface", padx=12, pady=8)
        top.pack(fill=tk.X)

        ms.label(
            top,
            "Sprite Studio" if ms.is_modern else "[ SPRITE STUDIO ]",
            surface="surface",
            bold=True,
            font_size_delta=2,
            retro_fg_key="accent",
            retro_size=10,
        ).pack(side=tk.LEFT, padx=(0, 12))

        ms.label(top, "Name:", surface="surface", muted=ms.is_modern, retro_size=8).pack(side=tk.LEFT, padx=(0, 4))
        name_ent = ms.entry(top, textvariable=self.name_var, placeholder="hero_spr", width=110, height=30)
        name_ent.pack(side=tk.LEFT, padx=(0, 10))
        name_ent.bind("<KeyRelease>", lambda _e: self._on_name_changed())

        ms.label(top, "Mode:", surface="surface", muted=ms.is_modern, retro_size=8).pack(side=tk.LEFT, padx=(0, 4))
        self.mode_combo = ms.combobox(
            top,
            variable=self.mode_var,
            values=list(PLATFORM_SPECS["c64"]["modes"].keys()),
            command=self._on_mode_change,
            width=115,
            height=30,
        )
        self.mode_combo.pack(side=tk.LEFT, padx=(0, 8))

        ms.label(top, "Size:", surface="surface", muted=ms.is_modern, retro_size=8).pack(side=tk.LEFT, padx=(0, 4))
        self.size_combo = ms.combobox(
            top,
            variable=self.size_var,
            values=[f"{w}x{h}" for w, h in PLATFORM_SPECS["c64"]["sizes"]],
            command=self._on_size_change,
            width=82,
            height=30,
        )
        self.size_combo.pack(side=tk.LEFT, padx=(0, 10))

        self.preset_combo = ms.combobox(
            top,
            variable=self.preset_var,
            values=["Commodore Logo", "Blank Frame"],
            command=self._on_preset_selected,
            width=136,
            height=30,
        )
        self.preset_combo.pack(side=tk.LEFT, padx=(0, 8))

        # Right-aligned Studio & Hardware direct actions
        self.dma_btn = ms.button(
            top,
            text="RUN C64U",
            modern_text="Run on C64U",
            command=self.action_run_on_c64u,
            role="success",
            icon="play",
            height=30,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.dma_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.sim_btn = ms.button(
            top,
            text="C64SIM",
            modern_text="c64sim",
            command=self.action_preview_c64sim,
            role="info",
            variant="subtle" if ms.is_modern else "filled",
            icon="monitor",
            height=30,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.sim_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.send_editor_btn = ms.button(
            top,
            text="SEND TO IDE",
            modern_text="Send to Editor",
            command=self.action_send_to_studio_editor,
            role="primary",
            icon="code",
            height=30,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.send_editor_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.reinsert_btn = ms.button(
            top,
            text="RE-INSERT CODE",
            modern_text="Re-Insert Code",
            command=self.action_reinsert_into_code,
            role="warning",
            icon="save",
            height=30,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.reinsert_btn.pack(side=tk.RIGHT, padx=(6, 0))
        self.reinsert_btn.configure(state=tk.DISABLED)

        self.find_game_btn = ms.button(
            top,
            text="FIND SPRITES",
            modern_text="Find in Game",
            command=self.action_scan_game_sprites,
            role="info",
            icon="search",
            height=30,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.find_game_btn.pack(side=tk.RIGHT, padx=(6, 0))

        ms.button(
            top,
            text="SAVE .JSON",
            modern_text="Save",
            command=self.action_save_project_json,
            role="secondary",
            variant="subtle" if ms.is_modern else "filled",
            icon="save",
            height=30,
            retro_size=8,
            padx=8,
            pady=4,
        ).pack(side=tk.RIGHT, padx=(4, 0))

        ms.button(
            top,
            text="OPEN .JSON",
            modern_text="Open",
            command=self.action_open_project_json,
            role="secondary",
            variant="subtle" if ms.is_modern else "filled",
            icon="folder",
            height=30,
            retro_size=8,
            padx=8,
            pady=4,
        ).pack(side=tk.RIGHT)

    def _build_main_workspace(self, win: tk.Toplevel) -> None:
        ms = self.ms
        body = ms.frame(win, surface="bg", padx=10, pady=8)
        body.pack(fill=tk.BOTH, expand=True)

        # --- LEFT RAIL: Tools, Transforms, Color Slots, Hardware Palette ---
        left = ms.frame(body, surface="surface", padx=10, pady=10)
        left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8))
        left.configure(width=286)
        left.pack_propagate(False)

        # Undo / Redo row
        ur_row = ms.frame(left, surface="surface")
        ur_row.pack(fill=tk.X, pady=(0, 8))
        self.undo_btn = ms.button(
            ur_row,
            text="↩ UNDO",
            modern_text="Undo",
            command=self.undo,
            role="secondary",
            variant="subtle" if ms.is_modern else "filled",
            height=28,
            retro_size=8,
            padx=10,
            pady=3,
        )
        self.undo_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self.redo_btn = ms.button(
            ur_row,
            text="↪ REDO",
            modern_text="Redo",
            command=self.redo,
            role="secondary",
            variant="subtle" if ms.is_modern else "filled",
            height=28,
            retro_size=8,
            padx=10,
            pady=3,
        )
        self.redo_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))

        # Drawing Tools Grid
        ms.label(left, "Drawing Tools" if ms.is_modern else "DRAWING TOOLS:", surface="surface", bold=True, retro_fg_key="accent_bright").pack(fill=tk.X, pady=(0, 4))
        tools_grid = ms.frame(left, surface="surface")
        tools_grid.pack(fill=tk.X, pady=(0, 6))
        for i in range(2):
            tools_grid.columnconfigure(i, weight=1)
        for idx, (tkey, tlabel, _shortcut) in enumerate(TOOL_SPECS):
            tb = ms.button(
                tools_grid,
                text=tlabel.upper(),
                modern_text=tlabel,
                command=lambda k=tkey: self.set_tool(k),
                role="secondary",
                variant="subtle" if ms.is_modern else "filled",
                pill=False,
                height=28,
                retro_size=8,
                padx=6,
                pady=3,
            )
            tb.grid(row=idx // 2, column=idx % 2, sticky="ew", padx=2, pady=2)
            self.tool_buttons[tkey] = tb

        # Options: Mirror X, Mirror Y, Filled, Grid, Onion Skin
        opt_row1 = ms.frame(left, surface="surface")
        opt_row1.pack(fill=tk.X, pady=(2, 2))
        self._make_toggle(opt_row1, "Mirror X", self.mirror_x_var).pack(side=tk.LEFT, padx=(0, 8))
        self._make_toggle(opt_row1, "Mirror Y", self.mirror_y_var).pack(side=tk.LEFT, padx=(0, 8))
        self._make_toggle(opt_row1, "Fill", self.filled_shape_var).pack(side=tk.LEFT)

        opt_row2 = ms.frame(left, surface="surface")
        opt_row2.pack(fill=tk.X, pady=(0, 8))
        self._make_toggle(opt_row2, "Grid", self.show_grid_var, command=self._render_canvas).pack(side=tk.LEFT, padx=(0, 10))
        self._make_toggle(opt_row2, "Onion Skin", self.onion_skin_var, command=self._render_canvas).pack(side=tk.LEFT)

        # Transforms
        ms.label(left, "Transforms & Cleanup" if ms.is_modern else "TRANSFORMS:", surface="surface", bold=True, retro_fg_key="accent_bright").pack(fill=tk.X, pady=(0, 4))
        shift_row = ms.frame(left, surface="surface")
        shift_row.pack(fill=tk.X, pady=(0, 3))
        for txt, dx, dy in (("←", -1, 0), ("↑", 0, -1), ("↓", 0, 1), ("→", 1, 0)):
            ms.button(
                shift_row,
                text=txt,
                command=lambda x=dx, y=dy: self.action_shift(x, y),
                role="secondary",
                variant="subtle" if ms.is_modern else "filled",
                pill=False,
                height=26,
                retro_size=8,
                padx=8,
                pady=2,
            ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

        xf_grid = ms.frame(left, surface="surface")
        xf_grid.pack(fill=tk.X, pady=(0, 8))
        for i in range(3):
            xf_grid.columnconfigure(i, weight=1)
        xforms = [
            ("Flip H", self.action_flip_h),
            ("Flip V", self.action_flip_v),
            ("Rot 90°", self.action_rotate_90),
            ("Center", self.action_auto_center),
            ("Tidy", self.action_tidy_frame),
            ("Invert", self.action_invert),
        ]
        for idx, (lbl, fn) in enumerate(xforms):
            ms.button(
                xf_grid,
                text=lbl.upper(),
                modern_text=lbl,
                command=fn,
                role="secondary",
                variant="subtle" if ms.is_modern else "filled",
                pill=False,
                height=26,
                retro_size=8,
                padx=4,
                pady=2,
            ).grid(row=idx // 3, column=idx % 3, sticky="ew", padx=2, pady=2)

        ms.button(
            left,
            text="CLEAR FRAME",
            modern_text="Clear Frame",
            command=self.action_clear_frame,
            role="danger",
            variant="subtle" if ms.is_modern else "filled",
            pill=True,
            height=26,
            retro_size=8,
            padx=8,
            pady=3,
        ).pack(fill=tk.X, pady=(0, 8))

        # Active Color Slots
        ms.label(left, "Active Color Slots" if ms.is_modern else "COLOR SLOTS:", surface="surface", bold=True, retro_fg_key="accent_bright").pack(fill=tk.X, pady=(0, 4))
        self.slots_container = ms.frame(left, surface="surface")
        self.slots_container.pack(fill=tk.X, pady=(0, 8))

        # Hardware Palette Swatches
        ms.label(left, "Hardware Palette (Click to Assign)" if ms.is_modern else "HARDWARE PALETTE:", surface="surface", bold=True, retro_fg_key="accent_bright").pack(fill=tk.X, pady=(0, 4))
        self.palette_container = ms.frame(left, surface="surface")
        self.palette_container.pack(fill=tk.BOTH, expand=True)

        # --- CENTER COLUMN: Pixel Canvas + Animation Filmstrip ---
        center = ms.frame(body, surface="bg")
        center.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))

        # Canvas toolbar (Zoom + Frame Indicator)
        ctop = ms.frame(center, surface="surface", padx=10, pady=6)
        ctop.pack(fill=tk.X, pady=(0, 6))
        self.frame_info_lbl = ms.label(
            ctop,
            "Frame 1 / 1 — 24x21 (64 bytes)",
            surface="surface",
            bold=True,
            retro_fg_key="accent_bright",
        )
        self.frame_info_lbl.pack(side=tk.LEFT)

        ms.button(
            ctop,
            text="+",
            command=lambda: self.set_zoom(self.zoom_px + 2),
            role="secondary",
            variant="subtle" if ms.is_modern else "filled",
            height=26,
            padx=8,
            pady=2,
        ).pack(side=tk.RIGHT, padx=(4, 0))
        ms.button(
            ctop,
            text="−",
            command=lambda: self.set_zoom(self.zoom_px - 2),
            role="secondary",
            variant="subtle" if ms.is_modern else "filled",
            height=26,
            padx=8,
            pady=2,
        ).pack(side=tk.RIGHT, padx=(4, 0))
        ms.label(ctop, "Zoom:", surface="surface", muted=ms.is_modern, retro_size=8).pack(side=tk.RIGHT, padx=(0, 4))

        # Interactive Pixel Grid Canvas
        canvas_holder = ms.frame(center, surface="surface_alt", padx=8, pady=8)
        canvas_holder.pack(fill=tk.BOTH, expand=True, pady=(0, 6))

        bg_col = ms.surface_alt
        self.canvas = tk.Canvas(
            canvas_holder,
            bg=bg_col,
            highlightthickness=1,
            highlightbackground=ms.palette.border if ms.is_modern and ms.palette else str(self.retro_theme["accent"]),
            cursor="crosshair",
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<ButtonPress-1>", lambda e: self._on_canvas_press(e, 1))
        self.canvas.bind("<B1-Motion>", lambda e: self._on_canvas_drag(e, 1))
        self.canvas.bind("<ButtonRelease-1>", lambda e: self._on_canvas_release(e, 1))
        self.canvas.bind("<ButtonPress-3>", lambda e: self._on_canvas_press(e, 3))
        self.canvas.bind("<B3-Motion>", lambda e: self._on_canvas_drag(e, 3))
        self.canvas.bind("<ButtonRelease-3>", lambda e: self._on_canvas_release(e, 3))
        self.canvas.bind("<Motion>", self._on_canvas_hover)
        self.canvas.bind("<Leave>", self._on_canvas_leave)
        self.canvas.bind("<Configure>", lambda _e: self._render_canvas())

        # Filmstrip Timeline Panel
        tl_card = ms.frame(center, surface="surface", padx=10, pady=8)
        tl_card.pack(fill=tk.X)

        tl_bar = ms.frame(tl_card, surface="surface")
        tl_bar.pack(fill=tk.X, pady=(0, 6))

        self.play_btn = ms.button(
            tl_bar,
            text="▶ PLAY",
            modern_text="Play",
            command=self.toggle_playback,
            role="success",
            icon="play",
            height=28,
            retro_size=8,
            padx=10,
            pady=3,
        )
        self.play_btn.pack(side=tk.LEFT, padx=(0, 6))

        ms.label(tl_bar, "FPS:", surface="surface", muted=ms.is_modern, retro_size=8).pack(side=tk.LEFT, padx=(0, 4))
        fps_cb = ms.combobox(
            tl_bar,
            variable=self.fps_var,
            values=["2", "4", "6", "8", "10", "12", "15", "24"],
            command=self._on_fps_change,
            width=64,
            height=28,
        )
        fps_cb.pack(side=tk.LEFT, padx=(0, 10))

        for lbl, mlbl, fn, role in (
            ("+ ADD", "+ Frame", self.action_add_frame, "primary"),
            ("DUP", "Duplicate", self.action_duplicate_frame, "secondary"),
            ("DEL", "Delete", self.action_delete_frame, "danger"),
            ("◀", "◀", lambda: self.action_move_frame(-1), "secondary"),
            ("▶", "▶", lambda: self.action_move_frame(1), "secondary"),
        ):
            ms.button(
                tl_bar,
                text=lbl,
                modern_text=mlbl,
                command=fn,
                role=role,
                variant="subtle" if ms.is_modern else "filled",
                height=28,
                retro_size=8,
                padx=8,
                pady=3,
            ).pack(side=tk.LEFT, padx=(0, 4))

        self.filmstrip_inner = ms.frame(tl_card, surface="surface_alt", padx=6, pady=6)
        self.filmstrip_inner.pack(fill=tk.X)

        # --- RIGHT COLUMN: Tabbed Inspector (Game Sprites | Animate | Import | Export) ---
        right = ms.frame(body, surface="surface", padx=10, pady=10)
        right.pack(side=tk.RIGHT, fill=tk.Y)
        right.configure(width=400)
        right.pack_propagate(False)

        tab_bar = ms.frame(right, surface="surface")
        tab_bar.pack(fill=tk.X, pady=(0, 8))
        for tkey, tlbl in (
            ("game", "Game"),
            ("animate", "Animate"),
            ("import", "Import"),
            ("export", "Export"),
        ):
            tb = ms.button(
                tab_bar,
                text=tlbl.upper(),
                modern_text=tlbl,
                command=lambda k=tkey: self.switch_right_tab(k),
                role="secondary",
                variant="subtle" if ms.is_modern else "filled",
                pill=True,
                height=28,
                retro_size=8,
                padx=6,
                pady=3,
            )
            tb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
            self.right_tab_btns[tkey] = tb

        tab_stack = ms.frame(right, surface="surface")
        tab_stack.pack(fill=tk.BOTH, expand=True)

        self._build_game_sprites_tab(tab_stack)
        self._build_animate_tab(tab_stack)
        self._build_import_tab(tab_stack)
        self._build_export_tab(tab_stack)
        init_t = self._initial_tab if self._initial_tab in self.right_tabs else "animate"
        self.switch_right_tab(init_t)

    def _build_game_sprites_tab(self, stack: tk.Widget) -> None:
        ms = self.ms
        tab = ms.frame(stack, surface="surface")
        self.right_tabs["game"] = tab

        hdr_card, hdr_body = ms.card(
            tab,
            title="Auto-Find Game Sprites & Animations",
            subtitle="Detects sprite blocks & multi-frame animations in your game so you can edit and re-insert them directly into code.",
            padding=10,
            retro_pad=(8, 6),
        )
        hdr_card.pack(fill=tk.X, pady=(0, 8))

        btn_row = ms.frame(hdr_body, surface="surface")
        btn_row.pack(fill=tk.X, pady=(0, 6))
        ms.button(
            btn_row,
            text="AUTO-FIND IN GAME",
            modern_text="Auto-Find Sprites",
            command=self.action_scan_game_sprites,
            role="primary",
            icon="search",
            height=30,
            retro_size=8,
            padx=10,
            pady=4,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        ms.button(
            btn_row,
            text="SCAN FOLDER...",
            modern_text="Scan Folder...",
            command=self.action_scan_folder_dialog,
            role="secondary",
            variant="subtle" if ms.is_modern else "filled",
            icon="folder",
            height=30,
            retro_size=8,
            padx=10,
            pady=4,
        ).pack(side=tk.LEFT)

        self.linked_source_lbl = ms.label(
            hdr_body,
            "No game sprite loaded yet. Click Auto-Find to discover sprites.",
            surface="surface_alt",
            muted=ms.is_modern,
            retro_fg_key="cyan",
            anchor="w",
            padx=8,
            pady=5,
            wraplength=355,
        )
        self.linked_source_lbl.pack(fill=tk.X, pady=(0, 6))

        self.reinsert_tab_btn = ms.button(
            hdr_body,
            text="RE-INSERT ADJUSTED SPRITES INTO CODE",
            modern_text="Re-Insert Adjusted Sprites into Code",
            command=self.action_reinsert_into_code,
            role="success",
            icon="save",
            height=32,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.reinsert_tab_btn.pack(fill=tk.X)
        self.reinsert_tab_btn.configure(state=tk.DISABLED)

        # Scrollable discovered sprite groups list
        list_outer = ms.frame(tab, surface="surface_alt")
        list_outer.pack(fill=tk.BOTH, expand=True, pady=(0, 6))

        sb = ms.scrollbar(list_outer)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        self.game_groups_canvas = tk.Canvas(
            list_outer,
            bg=ms.surface_alt,
            highlightthickness=1,
            highlightbackground=ms.palette.border if ms.is_modern and ms.palette else str(self.retro_theme["accent"]),
            yscrollcommand=sb.set,
        )
        self.game_groups_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=self.game_groups_canvas.yview)

        self.game_groups_inner = ms.frame(self.game_groups_canvas, surface="surface_alt", padx=6, pady=6)
        self._game_groups_win_id = self.game_groups_canvas.create_window(
            (0, 0), window=self.game_groups_inner, anchor="nw"
        )
        self.game_groups_inner.bind(
            "<Configure>",
            lambda _e: self.game_groups_canvas.configure(scrollregion=self.game_groups_canvas.bbox("all"))
            if self.game_groups_canvas and self.game_groups_canvas.winfo_exists()
            else None,
        )
        self.game_groups_canvas.bind(
            "<Configure>",
            lambda e: self.game_groups_canvas.itemconfigure(self._game_groups_win_id, width=max(260, e.width - 4))
            if self.game_groups_canvas and self.game_groups_canvas.winfo_exists()
            else None,
        )

        self.game_status_lbl = ms.label(
            tab,
            "Tip: Multi-frame animations load together so you can preview & adjust fluid motion.",
            surface="surface",
            muted=ms.is_modern,
            retro_fg_key="ink",
            anchor="w",
            wraplength=365,
        )
        self.game_status_lbl.pack(fill=tk.X)

    def _build_animate_tab(self, stack: tk.Widget) -> None:
        ms = self.ms
        tab = ms.frame(stack, surface="surface")
        self.right_tabs["animate"] = tab

        # Live Preview Box
        ms.label(tab, "Live Animation Preview" if ms.is_modern else "LIVE PREVIEW:", surface="surface", bold=True, retro_fg_key="accent_bright").pack(fill=tk.X, pady=(0, 4))
        self.preview_canvas = tk.Canvas(
            tab,
            height=170,
            bg=ms.surface_alt,
            highlightthickness=1,
            highlightbackground=ms.palette.border if ms.is_modern and ms.palette else str(self.retro_theme["accent"]),
        )
        self.preview_canvas.pack(fill=tk.X, pady=(0, 8))

        # Procedural Motion Cycle Generator
        m_outer, m_body = ms.card(tab, title="Procedural Motion Generator", padding=10, retro_pad=(8, 6))
        m_outer.pack(fill=tk.X, pady=(0, 8))

        r1 = ms.frame(m_body, surface="surface")
        r1.pack(fill=tk.X, pady=(0, 6))
        ms.label(r1, "Preset:", surface="surface", retro_size=8).pack(side=tk.LEFT, padx=(0, 6))
        ms.combobox(
            r1,
            variable=self.motion_preset_var,
            values=list(MOTION_PRESETS),
            width=155,
            height=28,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ms.label(r1, "Frames:", surface="surface", retro_size=8).pack(side=tk.LEFT, padx=(0, 4))
        ms.entry(r1, textvariable=self.motion_frames_var, width=48, height=28).pack(side=tk.LEFT)

        r2 = ms.frame(m_body, surface="surface")
        r2.pack(fill=tk.X)
        ms.label(r2, "Intensity:", surface="surface", retro_size=8).pack(side=tk.LEFT, padx=(0, 6))
        ms.entry(r2, textvariable=self.motion_intensity_var, width=56, height=28).pack(side=tk.LEFT, padx=(0, 8))
        self.gen_motion_btn = ms.button(
            r2,
            text="GENERATE CYCLE",
            modern_text="Generate Cycle",
            command=self.action_generate_motion_cycle,
            role="primary",
            icon="sparkles",
            height=28,
            retro_size=8,
            padx=10,
            pady=3,
        )
        self.gen_motion_btn.pack(side=tk.RIGHT)

        # Keyframe Tweening
        tw_outer, tw_body = ms.card(tab, title="Keyframe Tweening (Smooth In-Betweens)", padding=10, retro_pad=(8, 6))
        tw_outer.pack(fill=tk.X, pady=(0, 8))
        tw_row = ms.frame(tw_body, surface="surface")
        tw_row.pack(fill=tk.X)
        ms.label(tw_row, "Insert between current & next:", surface="surface", muted=ms.is_modern, retro_size=8).pack(side=tk.LEFT, padx=(0, 6))
        ms.entry(tw_row, textvariable=self.tween_count_var, width=44, height=28).pack(side=tk.LEFT, padx=(0, 6))
        self.tween_btn = ms.button(
            tw_row,
            text="TWEEN",
            modern_text="Insert Tweens",
            command=self.action_tween_next_frame,
            role="info",
            variant="subtle" if ms.is_modern else "filled",
            height=28,
            retro_size=8,
            padx=10,
            pady=3,
        )
        self.tween_btn.pack(side=tk.RIGHT)

        # AI Sprite & Animation Synthesis (uses C64U Studio's connected AGY / Claude CLI engine)
        ai_outer, ai_body = ms.card(
            tab,
            title="AGY AI Sprite & Animation Generator",
            subtitle=self._ai_engine_subtitle(),
            padding=10,
            retro_pad=(8, 6),
        )
        ai_outer.pack(fill=tk.X, pady=(0, 8))
        ms.entry(
            ai_body,
            textvariable=self.ai_prompt_var,
            placeholder="Describe new sprite or animation (e.g. arcade spaceship, walk cycle)...",
            width=330,
            height=30,
        ).pack(fill=tk.X, pady=(0, 6))
        ai_btn_row = ms.frame(ai_body, surface="surface")
        ai_btn_row.pack(fill=tk.X)
        self.ai_new_btn = ms.button(
            ai_btn_row,
            text="NEW SPRITE (AGY)",
            modern_text="New Sprite (AGY)",
            command=self.action_generate_ai_sprite,
            role="primary",
            icon="sparkles",
            height=30,
            retro_size=8,
            padx=8,
            pady=4,
        )
        self.ai_new_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.ai_anim_btn = ms.button(
            ai_btn_row,
            text="ANIMATE (AGY)",
            modern_text="Animate (AGY)",
            command=self.action_generate_ai_animation,
            role="success",
            icon="sparkles",
            height=30,
            retro_size=8,
            padx=8,
            pady=4,
        )
        self.ai_anim_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.anim_status_lbl = ms.label(
            tab,
            "Ready — draw keyframes or generate smooth animation cycles.",
            surface="surface_alt",
            muted=ms.is_modern,
            retro_fg_key="cyan",
            anchor="w",
            padx=8,
            pady=6,
            wraplength=355,
        )
        self.anim_status_lbl.pack(fill=tk.X, pady=(4, 0))

        self.hw_status_lbl = ms.label(
            tab,
            "",
            surface="surface",
            muted=ms.is_modern,
            retro_fg_key="success",
            anchor="w",
            wraplength=355,
        )
        self.hw_status_lbl.pack(fill=tk.X, pady=(4, 0))

    def _build_import_tab(self, stack: tk.Widget) -> None:
        ms = self.ms
        tab = ms.frame(stack, surface="surface")
        self.right_tabs["import"] = tab

        # Load / Paste Actions
        src_outer, src_body = ms.card(
            tab,
            title="Load or Paste Sprite Image",
            subtitle="Auto-snaps faded AI images to nearest hardware palette.",
            padding=10,
            retro_pad=(8, 6),
        )
        src_outer.pack(fill=tk.X, pady=(0, 8))

        btn_r = ms.frame(src_body, surface="surface")
        btn_r.pack(fill=tk.X)
        self.import_file_btn = ms.button(
            btn_r,
            text="LOAD IMAGE FILE...",
            modern_text="Load Image...",
            command=self.action_import_image_file,
            role="primary",
            icon="folder",
            height=32,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.import_file_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        self.paste_img_btn = ms.button(
            btn_r,
            text="PASTE (CTRL+V)",
            modern_text="Paste Clipboard",
            command=self.action_paste_clipboard_image,
            role="info",
            variant="subtle" if ms.is_modern else "filled",
            height=32,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.paste_img_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # AI Tidy-Up & Hardware Quantizer Controls
        tidy_outer, tidy_body = ms.card(tab, title="AI De-Fade & Hardware Quantizer", padding=10, retro_pad=(8, 6))
        tidy_outer.pack(fill=tk.X, pady=(0, 8))

        def _param_row(label_txt: str, var: tk.StringVar, right_lbl: Optional[str] = None, right_var: Optional[tk.StringVar] = None):
            r = ms.frame(tidy_body, surface="surface")
            r.pack(fill=tk.X, pady=3)
            ms.label(r, label_txt, surface="surface", retro_size=8).pack(side=tk.LEFT, padx=(0, 6))
            ms.entry(r, textvariable=var, width=64, height=28).pack(side=tk.LEFT)
            if right_lbl and right_var is not None:
                ms.entry(r, textvariable=right_var, width=64, height=28).pack(side=tk.RIGHT)
                ms.label(r, right_lbl, surface="surface", retro_size=8).pack(side=tk.RIGHT, padx=(8, 6))

        _param_row("BG Tol:", self.bg_tol_var, "Alpha Cut:", self.alpha_cut_var)
        _param_row("De-Fade (0-1):", self.defade_var)

        samp_row = ms.frame(tidy_body, surface="surface")
        samp_row.pack(fill=tk.X, pady=4)
        ms.label(samp_row, "Sampler:", surface="surface", retro_size=8).pack(side=tk.LEFT, padx=(0, 6))
        ms.combobox(
            samp_row,
            variable=self.sample_mode_var,
            values=["dominant", "center", "nearest"],
            width=120,
            height=28,
        ).pack(side=tk.LEFT)

        chk_r = ms.frame(tidy_body, surface="surface")
        chk_r.pack(fill=tk.X, pady=4)
        self._make_toggle(chk_r, "Auto-Crop", self.auto_crop_var).pack(side=tk.LEFT, padx=(0, 10))
        self._make_toggle(chk_r, "Keep Aspect", self.preserve_aspect_var).pack(side=tk.LEFT)

        chk_r2 = ms.frame(tidy_body, surface="surface")
        chk_r2.pack(fill=tk.X, pady=2)
        self._make_toggle(chk_r2, "Lock Active Palette", self.lock_palette_var).pack(side=tk.LEFT)

        # Sheet Slicer
        sh_outer, sh_body = ms.card(tab, title="Sprite Sheet Slicer", padding=10, retro_pad=(8, 6))
        sh_outer.pack(fill=tk.X, pady=(0, 8))
        sh_r = ms.frame(sh_body, surface="surface")
        sh_r.pack(fill=tk.X, pady=(0, 4))
        ms.label(sh_r, "Rows:", surface="surface", retro_size=8).pack(side=tk.LEFT, padx=(0, 4))
        ms.entry(sh_r, textvariable=self.sheet_rows_var, width=52, height=28).pack(side=tk.LEFT, padx=(0, 12))
        ms.label(sh_r, "Cols:", surface="surface", retro_size=8).pack(side=tk.LEFT, padx=(0, 4))
        ms.entry(sh_r, textvariable=self.sheet_cols_var, width=52, height=28).pack(side=tk.LEFT)

        self._make_toggle(sh_body, "Auto-Detect Sprite Islands", self.auto_islands_var).pack(anchor="w", pady=(2, 6))

        self.reconvert_btn = ms.button(
            sh_body,
            text="RE-APPLY TIDY & QUANTIZE",
            modern_text="Re-Convert Loaded Image",
            command=self.action_reconvert_loaded_image,
            role="success",
            icon="refresh",
            height=30,
            retro_size=8,
            padx=10,
            pady=4,
        )
        self.reconvert_btn.pack(fill=tk.X)

        self.import_status_lbl = ms.label(
            tab,
            "Load a PNG/JPG/GIF or press Ctrl+V to paste an image directly from clipboard.",
            surface="surface_alt",
            muted=ms.is_modern,
            retro_fg_key="cyan",
            anchor="w",
            padx=8,
            pady=6,
            wraplength=355,
        )
        self.import_status_lbl.pack(fill=tk.X, pady=(6, 0))

    def _build_export_tab(self, stack: tk.Widget) -> None:
        ms = self.ms
        tab = ms.frame(stack, surface="surface")
        self.right_tabs["export"] = tab

        fmt_row = ms.frame(tab, surface="surface")
        fmt_row.pack(fill=tk.X, pady=(0, 6))
        ms.label(fmt_row, "Format:", surface="surface", bold=True, retro_size=8).pack(side=tk.LEFT, padx=(0, 6))
        self.export_fmt_combo = ms.combobox(
            fmt_row,
            variable=self.export_fmt_var,
            values=[k for k, _ in PLATFORM_SPECS[self.project.platform]["exports"]],
            command=lambda _v: self._refresh_code_preview(),
            width=210,
            height=28,
        )
        self.export_fmt_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)

        code_wrap = ms.frame(tab, surface="surface_alt")
        code_wrap.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        sb = ms.scrollbar(code_wrap)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.code_text = ms.textbox(code_wrap, font_size=8, wrap="none", yscrollcommand=sb.set)
        self.code_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=self.code_text.yview)

        row1 = ms.frame(tab, surface="surface")
        row1.pack(fill=tk.X, pady=(0, 4))
        ms.button(
            row1,
            text="COPY CODE",
            modern_text="Copy Code",
            command=self.action_copy_code,
            role="primary",
            height=30,
            retro_size=8,
            padx=8,
            pady=3,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ms.button(
            row1,
            text="SAVE CODE",
            modern_text="Save .asm/.py",
            command=self.action_save_code_file,
            role="secondary",
            variant="subtle" if ms.is_modern else "filled",
            height=30,
            retro_size=8,
            padx=8,
            pady=3,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))

        row2 = ms.frame(tab, surface="surface")
        row2.pack(fill=tk.X)
        for lbl, mlbl, fn in (
            (".BIN", "Save .bin", self.action_export_binary),
            ("PNG SHEET", "PNG Sheet", self.action_export_png_sheet),
            ("ANIM GIF", "Export GIF", self.action_export_gif),
        ):
            ms.button(
                row2,
                text=lbl,
                modern_text=mlbl,
                command=fn,
                role="secondary",
                variant="subtle" if ms.is_modern else "filled",
                height=28,
                retro_size=8,
                padx=6,
                pady=3,
            ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

    def _build_status_bar(self, win: tk.Toplevel) -> None:
        ms = self.ms
        bar = ms.frame(win, surface="surface", padx=12, pady=5)
        bar.pack(fill=tk.X, side=tk.BOTTOM)
        self.status_lbl = ms.label(
            bar,
            "Ready — Left-Click: Draw | Right-Click: Erase | Ctrl+Z/Y: Undo/Redo | Ctrl+V: Paste Image",
            surface="surface",
            muted=ms.is_modern,
            retro_fg_key="cyan",
            retro_size=8,
            anchor="w",
        )
        self.status_lbl.pack(fill=tk.X)

    def _make_toggle(
        self,
        master: tk.Misc,
        text: str,
        var: Optional[tk.BooleanVar],
        command: Optional[Callable[[], None]] = None,
    ) -> tk.Widget:
        if self.ms.is_modern:
            return StudioCheckbox(master, text=text, variable=var, command=command, bootstyle="primary")
        t = self.retro_theme
        return tk.Checkbutton(
            master,
            text=text.upper(),
            variable=var,
            command=command,
            font=(self.ms.retro_font, 7, "bold"),
            bg=str(t["panel_bg"]),
            fg=str(t["ink"]),
            selectcolor=str(t["editor_bg"]),
            activebackground=str(t["panel_bg"]),
            cursor="hand2",
        )

    def _bind_shortcuts(self, win: tk.Toplevel) -> None:
        win.bind("<Control-z>", lambda _e: self.undo())
        win.bind("<Control-y>", lambda _e: self.redo())
        win.bind("<Control-v>", lambda _e: self.action_paste_clipboard_image())
        win.bind("<space>", lambda e: self._on_space_key(e))
        for tkey, _lbl, shortcut in TOOL_SPECS:
            win.bind(shortcut, lambda e, k=tkey: self._on_tool_key(e, k))

    def _on_tool_key(self, event: tk.Event, tool_key: str) -> None:
        if isinstance(event.widget, (tk.Entry, tk.Text)):
            return
        self.set_tool(tool_key)

    def _on_space_key(self, event: tk.Event) -> None:
        if isinstance(event.widget, (tk.Entry, tk.Text)):
            return
        self.toggle_playback()

    # -------------------------------------------------------------------------
    # Right Panel Tabs & Tool State
    # -------------------------------------------------------------------------

    def switch_right_tab(self, tab_key: str) -> None:
        if tab_key not in self.right_tabs:
            return
        self.active_right_tab = tab_key
        for k, frame in self.right_tabs.items():
            if k == tab_key:
                frame.pack(fill=tk.BOTH, expand=True)
            else:
                frame.pack_forget()
        for k, btn in self.right_tab_btns.items():
            self.ms.set_choice_selected(btn, k == tab_key, active_role="primary", inactive_style="secondary-subtle", pill=True)
        if tab_key == "export":
            self._refresh_code_preview()

    def set_tool(self, tool_key: str) -> None:
        self.active_tool = tool_key
        self._sync_tool_buttons()
        self._set_status(f"Tool: {tool_key.upper()}")

    def _sync_tool_buttons(self) -> None:
        for k, btn in self.tool_buttons.items():
            self.ms.set_choice_selected(btn, k == self.active_tool, active_role="primary", inactive_style="secondary-subtle", pill=False)

    def set_zoom(self, new_zoom: int) -> None:
        self.zoom_px = max(6, min(32, int(new_zoom)))
        self._render_canvas()

    def _set_status(self, msg: str) -> None:
        if self.status_lbl is not None and self.status_lbl.winfo_exists():
            self.status_lbl.configure(text=msg)

    # -------------------------------------------------------------------------
    # Undo / Redo Snapshot Stack
    # -------------------------------------------------------------------------

    def push_undo_state(self) -> None:
        snap = {
            "project": self.project.to_dict(),
            "idx": self.current_frame_idx,
        }
        self._undo_stack.append(snap)
        if len(self._undo_stack) > self.MAX_UNDO:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._sync_undo_buttons()

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append({"project": self.project.to_dict(), "idx": self.current_frame_idx})
        snap = self._undo_stack.pop()
        self.project = SpriteAnimationProject.from_dict(snap["project"])
        self.current_frame_idx = int(snap["idx"])
        self._rebuild_slot_buttons()
        self._refresh_all()
        self._sync_undo_buttons()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append({"project": self.project.to_dict(), "idx": self.current_frame_idx})
        snap = self._redo_stack.pop()
        self.project = SpriteAnimationProject.from_dict(snap["project"])
        self.current_frame_idx = int(snap["idx"])
        self._rebuild_slot_buttons()
        self._refresh_all()
        self._sync_undo_buttons()

    def _sync_undo_buttons(self) -> None:
        if self.undo_btn is not None:
            self.undo_btn.configure(state=tk.NORMAL if self._undo_stack else tk.DISABLED)
        if self.redo_btn is not None:
            self.redo_btn.configure(state=tk.NORMAL if self._redo_stack else tk.DISABLED)

    # -------------------------------------------------------------------------
    # Mode / Size / Preset Switching
    # -------------------------------------------------------------------------

    def _on_name_changed(self) -> None:
        if self.name_var:
            clean = self.name_var.get().strip().replace(" ", "_") or "c64_logo"
            self.project.name = clean
            if self.active_right_tab == "export":
                self._refresh_code_preview()

    def _on_mode_change(self, new_mode: str) -> None:
        spec = PLATFORM_SPECS[self.project.platform]
        if new_mode not in spec["modes"]:
            return
        self.push_undo_state()
        self.project.mode = new_mode
        new_frames = []
        for f in self.project.frames:
            nf = MultiPlatformSpriteFrame(
                platform=self.project.platform,
                mode=new_mode,
                width=self.project.width,
                height=self.project.height,
                name=f.name,
                grid=[list(r) for r in f.grid],
            )
            new_frames.append(nf)
        self.project.frames = new_frames
        self.active_slot = 2 if (self.project.platform == "c64" and new_mode in ("multicolor", "overlay")) else 1
        self._rebuild_slot_buttons()
        self._rebuild_palette_swatches()
        self._refresh_all()

    def _on_size_change(self, size_str: str) -> None:
        if "x" not in size_str:
            return
        try:
            w, h = [int(p) for p in size_str.lower().split("x", 1)]
        except ValueError:
            return
        self.push_undo_state()
        self.project.width = w
        self.project.height = h
        self.project.frames = [
            MultiPlatformSpriteFrame(
                platform=self.project.platform,
                mode=self.project.mode,
                width=w,
                height=h,
                name=f.name,
                color_slots=list(f.color_slots),
                grid=f.grid,
            )
            for f in self.project.frames
        ]
        self._refresh_all()

    def _on_preset_selected(self, preset_name: str) -> None:
        self.push_undo_state()
        if preset_name == "Commodore Logo":
            f = _legacy_sprite_to_frame(create_commodore_logo_sprite(), name="c64_logo")
            self.project = SpriteAnimationProject(name="c64_logo", platform="c64", mode="multicolor", width=24, height=21, frames=[f])
            self.active_slot = 2
        else:
            self.current_frame.clear(0)
            self._refresh_all()
            return
        self.current_frame_idx = 0
        if self.name_var:
            self.name_var.set(self.project.name)
        self._sync_platform_combos()
        self._rebuild_slot_buttons()
        self._rebuild_palette_swatches()
        self._refresh_all()
        self._set_status(f"Loaded preset: {preset_name}")

    def _sync_platform_combos(self) -> None:
        spec = PLATFORM_SPECS["c64"]
        if self.mode_var:
            self.mode_var.set(self.project.mode)
        if self.size_var:
            self.size_var.set(f"{self.project.width}x{self.project.height}")

        def _update_combo(cb: Any, vals: List[str], var: Optional[tk.StringVar], fn: Callable[[str], None]) -> None:
            if hasattr(cb, "set_values"):
                cb.set_values(vals)
                if var:
                    cb.set(var.get(), notify=False)
            elif hasattr(cb, "__getitem__"):
                menu = cb["menu"]
                menu.delete(0, tk.END)
                for v in vals:
                    menu.add_command(label=v, command=lambda val=v: (var.set(val) if var else None, fn(val)))

        _update_combo(self.mode_combo, list(spec["modes"].keys()), self.mode_var, self._on_mode_change)
        _update_combo(self.size_combo, [f"{w}x{h}" for w, h in spec["sizes"]], self.size_var, self._on_size_change)
        export_keys = [k for k, _ in spec["exports"]]
        if self.export_fmt_var and self.export_fmt_var.get() not in export_keys:
            self.export_fmt_var.set(export_keys[0])
        _update_combo(
            self.export_fmt_combo,
            export_keys,
            self.export_fmt_var,
            lambda _v: self._refresh_code_preview(),
        )

    # -------------------------------------------------------------------------
    # Color Slots & Hardware Palette Swatches
    # -------------------------------------------------------------------------

    def _slot_labels_for_current(self) -> List[Tuple[int, str]]:
        m = self.project.mode
        if m == "hires":
            return [(0, "0: Trans/BG"), (1, "1: Sprite ($D027)")]
        if m == "overlay":
            return [(0, "0: Trans"), (1, "1: MC1 ($D025)"), (2, "2: Main ($D027)"), (3, "3: MC2 ($D026)"), (4, "4: Outline ($D028)")]
        return [(0, "0: Trans/BG"), (1, "1: MC1 ($D025)"), (2, "2: Main ($D027)"), (3, "3: MC2 ($D026)")]

    def _rebuild_slot_buttons(self) -> None:
        if self.slots_container is None:
            return
        for child in list(self.slots_container.winfo_children()):
            child.destroy()
        self.slot_buttons.clear()

        f = self.current_frame
        pal = get_platform_palette(self.project.platform)
        slots = self._slot_labels_for_current()

        for slot_val, lbl in slots:
            if slot_val == 0:
                swatch_hex = f.bg_hex()
            else:
                swatch_hex = f.pixel_hex(slot_val) or pal[slot_val % len(pal)]["hex"]
            r, g, b = hex_to_rgb(swatch_hex)
            fg_col = "#000000" if (r * 0.299 + g * 0.587 + b * 0.114) > 135 else "#FFFFFF"
            is_sel = slot_val == self.active_slot
            btn = tk.Button(
                self.slots_container,
                text=f"{'▶ ' if is_sel else '  '}{lbl}",
                command=lambda sv=slot_val: self.select_slot(sv),
                bg=swatch_hex,
                fg=fg_col,
                activebackground=swatch_hex,
                activeforeground=fg_col,
                font=(self.ms.ui_font, 8, "bold"),
                relief=tk.SOLID if is_sel else tk.FLAT,
                bd=2 if is_sel else 0,
                anchor="w",
                padx=8,
                pady=3,
                cursor="hand2",
            )
            btn.pack(fill=tk.X, pady=1)
            self.slot_buttons.append(btn)

    def select_slot(self, slot_val: int) -> None:
        self.active_slot = int(slot_val)
        if self.active_tool == "eraser" and slot_val > 0:
            self.set_tool("pen")
        self._rebuild_slot_buttons()

    def _rebuild_palette_swatches(self) -> None:
        if self.palette_container is None:
            return
        for child in list(self.palette_container.winfo_children()):
            child.destroy()
        self.palette_buttons.clear()

        pal = get_platform_palette("c64")
        shown = pal
        cols = 8

        grid_f = self.ms.frame(self.palette_container, surface="surface")
        grid_f.pack(fill=tk.X)
        for c in range(cols):
            grid_f.columnconfigure(c, weight=1)

        for idx, entry in enumerate(shown):
            cid = int(entry["id"])
            hx = str(entry["hex"])
            r, g, b = hex_to_rgb(hx)
            fg_col = "#000000" if (r * 0.299 + g * 0.587 + b * 0.114) > 135 else "#FFFFFF"
            sw = tk.Button(
                grid_f,
                text=f"{cid:X}" if len(pal) <= 16 else "",
                command=lambda color_id=cid: self.on_palette_swatch_click(color_id),
                bg=hx,
                fg=fg_col,
                activebackground=hx,
                activeforeground=fg_col,
                font=(self.ms.code_font, 7, "bold"),
                relief=tk.FLAT,
                width=3,
                height=1,
                cursor="hand2",
            )
            sw.grid(row=idx // cols, column=idx % cols, sticky="ew", padx=1, pady=1)
            self.palette_buttons.append(sw)

    def on_palette_swatch_click(self, color_id: int) -> None:
        # Assign chosen C64 hardware color to the active slot across all frames (consistent sprite palette!)
        self.push_undo_state()
        slot_idx = max(0, self.active_slot)
        for frame in self.project.frames:
            while len(frame.color_slots) <= slot_idx:
                frame.color_slots.append(1)
            frame.color_slots[slot_idx] = color_id
        self._rebuild_slot_buttons()
        self._refresh_all()

    # -------------------------------------------------------------------------
    # Canvas Rendering & Mouse Painting
    # -------------------------------------------------------------------------

    def _canvas_origin_and_cell(self) -> Tuple[int, int, int, int]:
        f = self.current_frame
        cw = max(1, self.canvas.winfo_width() if self.canvas else 500)
        ch = max(1, self.canvas.winfo_height() if self.canvas else 420)
        cell_h = self.zoom_px
        cell_w = self.zoom_px * f.step_x
        logical_w = f.width // f.step_x
        total_w = logical_w * cell_w
        total_h = f.height * cell_h
        ox = max(8, (cw - total_w) // 2)
        oy = max(8, (ch - total_h) // 2)
        return ox, oy, cell_w, cell_h

    def _event_to_grid(self, event: tk.Event) -> Optional[Tuple[int, int]]:
        f = self.current_frame
        ox, oy, cell_w, cell_h = self._canvas_origin_and_cell()
        lx = (event.x - ox) // cell_w
        y = (event.y - oy) // cell_h
        x = lx * f.step_x
        if 0 <= x < f.width and 0 <= y < f.height:
            return (x, y)
        return None

    def _render_canvas(self, preview_overlay: Optional[List[Tuple[int, int]]] = None) -> None:
        if self.canvas is None or not self.canvas.winfo_exists():
            return
        c = self.canvas
        c.delete("all")
        f = self.current_frame
        ox, oy, cell_w, cell_h = self._canvas_origin_and_cell()
        logical_w = f.width // f.step_x
        show_grid = bool(self.show_grid_var.get()) if self.show_grid_var else True
        onion = bool(self.onion_skin_var.get()) if self.onion_skin_var else False
        prev_frame = (
            self.project.frames[self.current_frame_idx - 1]
            if onion and self.current_frame_idx > 0
            else None
        )
        grid_col = "#2A3142" if self.ms.is_modern else "#463B8C"
        bg_a = "#181C24" if self.ms.is_modern else "#1A1342"
        bg_b = "#202530" if self.ms.is_modern else "#221A52"

        # Draw pixel cells
        for y in range(f.height):
            y0 = oy + y * cell_h
            y1 = y0 + cell_h
            for lx in range(logical_w):
                x = lx * f.step_x
                x0 = ox + lx * cell_w
                x1 = x0 + cell_w
                val = f.get_pixel(x, y)
                hx = f.pixel_hex(val)
                if hx is not None:
                    fill = hx
                else:
                    fill = bg_a if (lx + y) % 2 == 0 else bg_b
                    if prev_frame is not None and prev_frame.get_pixel(x, y) > 0:
                        # Subtle tinted onion-skin ghost of previous frame
                        fill = "#3A4E6C"
                c.create_rectangle(
                    x0, y0, x1, y1,
                    fill=fill,
                    outline=grid_col if show_grid else "",
                    width=1 if show_grid else 0,
                )

        # Draw 24x21 meta-sprite tile borders for C64 multi-tile sprites
        if f.width > 24 or f.height > 21:
            for gx in range(24, f.width, 24):
                px_x = ox + (gx // f.step_x) * cell_w
                c.create_line(px_x, oy, px_x, oy + f.height * cell_h, fill="#38BDF8", width=2)
            for gy in range(21, f.height, 21):
                px_y = oy + gy * cell_h
                c.create_line(ox, px_y, ox + logical_w * cell_w, px_y, fill="#38BDF8", width=2)

        # Shape preview overlay
        if preview_overlay:
            ov_col = f.pixel_hex(self.active_slot) or "#38BDF8"
            for px, py in preview_overlay:
                lx = px // f.step_x
                x0 = ox + lx * cell_w
                y0 = oy + py * cell_h
                c.create_rectangle(x0, y0, x0 + cell_w, y0 + cell_h, fill=ov_col, outline="#FFFFFF", width=1)

        # Hover cursor highlight
        if self._hover_pos is not None:
            hx_pos, hy_pos = self._hover_pos
            lx = hx_pos // f.step_x
            x0 = ox + lx * cell_w
            y0 = oy + hy_pos * cell_h
            c.create_rectangle(x0, y0, x0 + cell_w, y0 + cell_h, outline="#FACC15", width=2)

    def _apply_mirrored_pixel(self, x: int, y: int, val: int) -> None:
        f = self.current_frame
        f.set_pixel(x, y, val)
        mx = bool(self.mirror_x_var.get()) if self.mirror_x_var else False
        my = bool(self.mirror_y_var.get()) if self.mirror_y_var else False
        mir_x = f.width - f.step_x - (x // f.step_x) * f.step_x
        mir_y = f.height - 1 - y
        if mx:
            f.set_pixel(mir_x, y, val)
        if my:
            f.set_pixel(x, mir_y, val)
        if mx and my:
            f.set_pixel(mir_x, mir_y, val)

    def _on_canvas_press(self, event: tk.Event, button: int) -> None:
        pos = self._event_to_grid(event)
        if pos is None:
            return
        x, y = pos
        f = self.current_frame
        self._drag_active = True
        self._drag_button = button

        if button == 3:
            self.push_undo_state()
            self._apply_mirrored_pixel(x, y, 0)
            self._refresh_after_draw()
            return

        if self.active_tool == "dropper":
            picked = f.get_pixel(x, y)
            self.select_slot(picked)
            self.set_tool("pen")
            self._set_status(f"Picked slot {picked} at ({x}, {y})")
            return

        if self.active_tool == "fill":
            self.push_undo_state()
            f.flood_fill(x, y, self.active_slot)
            self._refresh_after_draw()
            return

        if self.active_tool in ("line", "rect", "ellipse"):
            self._shape_start = (x, y)
            return

        self.push_undo_state()
        draw_val = 0 if self.active_tool == "eraser" else self.active_slot
        self._apply_mirrored_pixel(x, y, draw_val)
        self._refresh_after_draw()

    def _on_canvas_drag(self, event: tk.Event, button: int) -> None:
        if not self._drag_active:
            return
        pos = self._event_to_grid(event)
        if pos is None:
            return
        x, y = pos
        self._hover_pos = pos
        if button == 3:
            self._apply_mirrored_pixel(x, y, 0)
            self._refresh_after_draw()
            return
        if self.active_tool in ("pen", "eraser"):
            draw_val = 0 if self.active_tool == "eraser" else self.active_slot
            self._apply_mirrored_pixel(x, y, draw_val)
            self._refresh_after_draw()
        elif self.active_tool in ("line", "rect", "ellipse") and self._shape_start is not None:
            tmp = self.current_frame.clone()
            tmp.clear(0)
            sx, sy = self._shape_start
            filled = bool(self.filled_shape_var.get()) if self.filled_shape_var else False
            if self.active_tool == "line":
                tmp.draw_line(sx, sy, x, y, 1)
            elif self.active_tool == "rect":
                tmp.draw_rect(sx, sy, x, y, 1, filled=filled)
            else:
                tmp.draw_ellipse(sx, sy, x, y, 1, filled=filled)
            pts = [
                (px, py)
                for py in range(tmp.height)
                for px in range(0, tmp.width, tmp.step_x)
                if tmp.get_pixel(px, py) > 0
            ]
            self._render_canvas(preview_overlay=pts)

    def _on_canvas_release(self, event: tk.Event, button: int) -> None:
        if not self._drag_active:
            return
        self._drag_active = False
        if button == 1 and self.active_tool in ("line", "rect", "ellipse") and self._shape_start is not None:
            pos = self._event_to_grid(event) or self._hover_pos or self._shape_start
            sx, sy = self._shape_start
            ex, ey = pos
            self._shape_start = None
            self.push_undo_state()
            filled = bool(self.filled_shape_var.get()) if self.filled_shape_var else False
            if self.active_tool == "line":
                self.current_frame.draw_line(sx, sy, ex, ey, self.active_slot)
            elif self.active_tool == "rect":
                self.current_frame.draw_rect(sx, sy, ex, ey, self.active_slot, filled=filled)
            else:
                self.current_frame.draw_ellipse(sx, sy, ex, ey, self.active_slot, filled=filled)
            self._refresh_after_draw()

    def _on_canvas_hover(self, event: tk.Event) -> None:
        pos = self._event_to_grid(event)
        if pos != self._hover_pos:
            self._hover_pos = pos
            if not self._drag_active:
                self._render_canvas()
            if pos is not None:
                val = self.current_frame.get_pixel(pos[0], pos[1])
                self._set_status(
                    f"Pos ({pos[0]}, {pos[1]}) | Slot {val} | {self.project.platform.upper()} {self.project.mode} | "
                    f"Frame {self.current_frame_idx + 1}/{len(self.project.frames)}"
                )

    def _on_canvas_leave(self, _event: tk.Event) -> None:
        self._hover_pos = None
        self._render_canvas()

    def _refresh_after_draw(self) -> None:
        self._render_canvas()
        self._render_preview_frame(self.current_frame_idx)
        self._rebuild_filmstrip()
        if self.active_right_tab == "export":
            self._refresh_code_preview()

    def _refresh_all(self) -> None:
        f = self.current_frame
        byte_len = len(f.to_binary())
        if self.frame_info_lbl is not None and self.frame_info_lbl.winfo_exists():
            self.frame_info_lbl.configure(
                text=f"Frame {self.current_frame_idx + 1} / {len(self.project.frames)} — "
                f"{f.width}x{f.height} ({byte_len}B/frame, {byte_len * len(self.project.frames)}B total)"
            )
        self._render_canvas()
        self._render_preview_frame(self.current_frame_idx)
        self._rebuild_filmstrip()
        self._refresh_code_preview()
        self._sync_undo_buttons()

    # -------------------------------------------------------------------------
    # Transforms & Cleanup Actions
    # -------------------------------------------------------------------------

    def action_shift(self, dx: int, dy: int) -> None:
        self.push_undo_state()
        self.current_frame.shift(dx, dy, wrap=False)
        self._refresh_all()

    def action_flip_h(self) -> None:
        self.push_undo_state()
        self.current_frame.flip_horizontal()
        self._refresh_all()

    def action_flip_v(self) -> None:
        self.push_undo_state()
        self.current_frame.flip_vertical()
        self._refresh_all()

    def action_rotate_90(self) -> None:
        self.push_undo_state()
        self.current_frame.rotate_90_cw()
        self._refresh_all()

    def action_auto_center(self) -> None:
        self.push_undo_state()
        self.current_frame.auto_center()
        self._refresh_all()

    def action_tidy_frame(self) -> None:
        self.push_undo_state()
        removed = self.current_frame.tidy_isolated_pixels()
        self._refresh_all()
        self._set_status(f"Tidy Up removed {removed} isolated stray pixel(s).")

    def action_invert(self) -> None:
        self.push_undo_state()
        self.current_frame.invert()
        self._refresh_all()

    def action_clear_frame(self) -> None:
        self.push_undo_state()
        self.current_frame.clear(0)
        self._refresh_all()

    # -------------------------------------------------------------------------
    # Timeline & Live Animation Playback
    # -------------------------------------------------------------------------

    def select_frame(self, idx: int) -> None:
        self.current_frame_idx = max(0, min(len(self.project.frames) - 1, idx))
        self._rebuild_slot_buttons()
        self._refresh_all()

    def action_add_frame(self) -> None:
        self.push_undo_state()
        new_f = MultiPlatformSpriteFrame(
            platform=self.project.platform,
            mode=self.project.mode,
            width=self.project.width,
            height=self.project.height,
            name=f"frame_{len(self.project.frames)}",
            color_slots=list(self.current_frame.color_slots),
        )
        self.project.frames.insert(self.current_frame_idx + 1, new_f)
        self.current_frame_idx += 1
        self._refresh_all()

    def action_duplicate_frame(self) -> None:
        self.push_undo_state()
        dup = self.current_frame.clone(new_name=f"frame_{len(self.project.frames)}")
        self.project.frames.insert(self.current_frame_idx + 1, dup)
        self.current_frame_idx += 1
        self._refresh_all()

    def action_delete_frame(self) -> None:
        if len(self.project.frames) <= 1:
            self.action_clear_frame()
            return
        self.push_undo_state()
        self.project.frames.pop(self.current_frame_idx)
        self.current_frame_idx = min(self.current_frame_idx, len(self.project.frames) - 1)
        self._refresh_all()

    def action_move_frame(self, delta: int) -> None:
        new_idx = self.current_frame_idx + delta
        if not (0 <= new_idx < len(self.project.frames)):
            return
        self.push_undo_state()
        fr = self.project.frames.pop(self.current_frame_idx)
        self.project.frames.insert(new_idx, fr)
        self.current_frame_idx = new_idx
        self._refresh_all()

    def _rebuild_filmstrip(self) -> None:
        if self.filmstrip_inner is None or not self.filmstrip_inner.winfo_exists():
            return
        for child in list(self.filmstrip_inner.winfo_children()):
            child.destroy()
        self._thumb_photos.clear()
        self._thumb_buttons.clear()

        for idx in range(min(len(self.project.frames), 14)):
            pil_im = self.project.render_frame_pil(idx, scale=2, transparent_bg=False)
            pil_im.thumbnail((48, 42), Image.Resampling.NEAREST)
            photo = ImageTk.PhotoImage(pil_im, master=self.win)
            self._thumb_photos.append(photo)
            is_cur = idx == self.current_frame_idx
            border_c = (
                self.ms.palette.primary if (self.ms.is_modern and self.ms.palette) else str(self.retro_theme["accent_bright"])
            )
            btn = tk.Button(
                self.filmstrip_inner,
                image=photo,
                text=f"#{idx + 1}",
                compound=tk.TOP,
                command=lambda i=idx: self.select_frame(i),
                bg=self.ms.surface,
                fg=self.ms.role_fg("ink"),
                font=(self.ms.code_font, 7, "bold"),
                relief=tk.SOLID if is_cur else tk.FLAT,
                bd=2 if is_cur else 0,
                highlightthickness=2 if is_cur else 0,
                highlightbackground=border_c,
                padx=3,
                pady=2,
                cursor="hand2",
            )
            btn.pack(side=tk.LEFT, padx=3)
            self._thumb_buttons.append(btn)

    def _on_fps_change(self, val: str) -> None:
        try:
            self.project.fps = max(1, min(30, int(val)))
        except ValueError:
            pass

    def toggle_playback(self) -> None:
        if self._playing:
            self._stop_playback()
        else:
            self._playing = True
            if self.play_btn is not None:
                self.play_btn.configure(text="Pause" if self.ms.is_modern else "⏸ PAUSE")
            self._tick_playback(self.current_frame_idx)

    def _stop_playback(self) -> None:
        self._playing = False
        if self._play_after_id is not None and self.win is not None and self.win.winfo_exists():
            try:
                self.win.after_cancel(self._play_after_id)
            except tk.TclError:
                pass
        self._play_after_id = None
        if self.play_btn is not None and self.play_btn.winfo_exists():
            self.play_btn.configure(text="Play" if self.ms.is_modern else "▶ PLAY")

    def _tick_playback(self, frame_idx: int) -> None:
        if not self._playing or self.win is None or not self.win.winfo_exists():
            return
        idx = frame_idx % max(1, len(self.project.frames))
        self._render_preview_frame(idx)
        delay_ms = max(40, int(1000 / max(1, self.project.fps)))
        self._play_after_id = self.win.after(delay_ms, lambda: self._tick_playback(idx + 1))

    def _render_preview_frame(self, frame_idx: int) -> None:
        if self.preview_canvas is None or not self.preview_canvas.winfo_exists():
            return
        pil_im = self.project.render_frame_pil(frame_idx, scale=5, transparent_bg=False)
        pil_im.thumbnail((320, 150), Image.Resampling.NEAREST)
        self._preview_photo = ImageTk.PhotoImage(pil_im, master=self.win)
        self.preview_canvas.delete("all")
        cw = max(160, self.preview_canvas.winfo_width() or 350)
        ch = max(120, self.preview_canvas.winfo_height() or 170)
        self.preview_canvas.create_image(cw // 2, ch // 2, image=self._preview_photo, anchor="center")

    # -------------------------------------------------------------------------
    # Animation Generators (Procedural, Tweening, AI)
    # -------------------------------------------------------------------------

    def action_generate_motion_cycle(self) -> None:
        preset = (self.motion_preset_var.get() if self.motion_preset_var else "hover_bob").strip()
        try:
            n_frames = max(2, min(16, int(self.motion_frames_var.get() if self.motion_frames_var else "4")))
        except ValueError:
            n_frames = 4
        try:
            intensity = max(0.2, min(3.0, float(self.motion_intensity_var.get() if self.motion_intensity_var else "1.0")))
        except ValueError:
            intensity = 1.0

        self.push_undo_state()
        frames = generate_motion_cycle(self.current_frame, preset=preset, num_frames=n_frames, intensity=intensity)
        self.project.frames = frames
        self.current_frame_idx = 0
        self._refresh_all()
        msg = f"✓ Generated {len(frames)}-frame '{preset}' cycle."
        if self.anim_status_lbl:
            self.anim_status_lbl.configure(text=msg)
        self._set_status(msg)

    def action_tween_next_frame(self) -> None:
        if len(self.project.frames) < 2:
            msg = "Add at least 2 keyframes first to generate smooth in-betweens."
            if self.anim_status_lbl:
                self.anim_status_lbl.configure(text=msg)
            self._set_status(msg)
            return
        try:
            n_tw = max(1, min(12, int(self.tween_count_var.get() if self.tween_count_var else "2")))
        except ValueError:
            n_tw = 2
        idx_a = self.current_frame_idx
        idx_b = (idx_a + 1) % len(self.project.frames)
        self.push_undo_state()
        tweens = tween_keyframes(self.project.frames[idx_a], self.project.frames[idx_b], num_inbetweens=n_tw)
        for offset, tf in enumerate(tweens):
            self.project.frames.insert(idx_a + 1 + offset, tf)
        self._refresh_all()
        msg = f"✓ Inserted {len(tweens)} smooth tween frame(s) between #{idx_a + 1} and #{idx_b + 1}."
        if self.anim_status_lbl:
            self.anim_status_lbl.configure(text=msg)
        self._set_status(msg)

    def _studio_ai_config(self) -> Tuple[Optional[Any], str, str, str]:
        """Read C64U Studio's active AGY / Claude CLI connector, provider, model, and effort."""
        agy = getattr(self.parent, "agy", None)
        if hasattr(self.parent, "_active_provider"):
            prov = str(self.parent._active_provider() or "agy")
        else:
            prov = str(getattr(agy, "provider", "agy") or "agy")
        model = (
            self.parent.agy_model_var.get().strip()
            if hasattr(self.parent, "agy_model_var") and self.parent.agy_model_var is not None
            else str(getattr(agy, "model", "") or "")
        )
        effort = (
            self.parent.agy_effort_var.get().strip()
            if hasattr(self.parent, "agy_effort_var") and self.parent.agy_effort_var is not None
            else str(getattr(agy, "effort", "") or "")
        )
        return agy, prov, model, effort

    def _ai_engine_subtitle(self) -> str:
        agy, prov, model, _effort = self._studio_ai_config()
        label = "Claude Code" if prov == "claude" else "Antigravity (AGY)"
        if agy is None:
            return "Procedural fallback (connect AGY in C64U Studio)"
        model_part = f" • {model}" if model else ""
        return f"Powered by C64U Studio's {label}{model_part}"

    def _run_agy_sprite_generation(self, *, from_scratch: bool) -> None:
        prompt = (self.ai_prompt_var.get() if self.ai_prompt_var else "retro arcade spaceship").strip()
        if not prompt:
            prompt = "retro arcade spaceship" if from_scratch else "smooth walk cycle"
        try:
            n_frames = max(1 if from_scratch else 2, min(12, int(self.motion_frames_var.get() if self.motion_frames_var else "4")))
        except ValueError:
            n_frames = 4

        agy, prov, model, effort = self._studio_ai_config()
        base_clone = self.current_frame.clone()
        prov_tag = "Claude" if prov == "claude" else "AGY"

        def _set_ai_busy(busy: bool) -> None:
            st = tk.DISABLED if busy else tk.NORMAL
            for btn in (getattr(self, "ai_new_btn", None), self.ai_anim_btn):
                if btn is not None and btn.winfo_exists():
                    btn.configure(state=st)

        def _update_live_status(msg: str) -> None:
            def _apply() -> None:
                if self.anim_status_lbl is not None and self.anim_status_lbl.winfo_exists():
                    self.anim_status_lbl.configure(text=msg)
                self._set_status(msg)

            if getattr(self.parent, "_in_mainloop", False) and self.win is not None and self.win.winfo_exists():
                self.win.after(0, _apply)
            else:
                _apply()

        _set_ai_busy(True)
        action_verb = "Creating sprite" if from_scratch else "Animating frames"
        _update_live_status(f"▶ {prov_tag}: {action_verb} ({n_frames}f)...")

        def _worker() -> None:
            frames, note = generate_ai_animation_frames(
                base_clone,
                prompt=prompt,
                num_frames=n_frames,
                agy=agy,
                from_scratch=from_scratch,
                model=model,
                effort=effort,
                provider=prov,
                on_status=_update_live_status,
            )

            def _done() -> None:
                _set_ai_busy(False)
                if frames:
                    self.push_undo_state()
                    self.project.frames = frames
                    self.current_frame_idx = 0
                    if from_scratch and frames[0].name and frames[0].name != "frame_0":
                        self.project.name = frames[0].name
                        if self.name_var is not None:
                            self.name_var.set(self.project.name)
                    self._rebuild_slot_buttons()
                    self._rebuild_palette_swatches()
                    self._refresh_all()
                if self.anim_status_lbl is not None and self.anim_status_lbl.winfo_exists():
                    self.anim_status_lbl.configure(text=note)
                self._set_status(note)
                if hasattr(self.parent, "_write_log"):
                    try:
                        self.parent._write_log(f"[Sprite Studio] {note}")
                    except Exception:
                        pass

            if getattr(self.parent, "_in_mainloop", False) and self.win is not None and self.win.winfo_exists():
                self.win.after(0, _done)
            else:
                _done()

        if getattr(self.parent, "_in_mainloop", False):
            threading.Thread(target=_worker, daemon=True).start()
        else:
            _worker()

    def action_generate_ai_sprite(self) -> None:
        """Prompt C64U Studio's AGY engine to design a brand-new C64 sprite / animation from scratch."""
        self._run_agy_sprite_generation(from_scratch=True)

    def action_generate_ai_animation(self) -> None:
        """Prompt C64U Studio's AGY engine to generate animation frames continuing the current sprite."""
        self._run_agy_sprite_generation(from_scratch=False)

    # -------------------------------------------------------------------------
    # Image / Clipboard Import & AI Tidy-Up
    # -------------------------------------------------------------------------

    def import_image_bytes(self, raw_bytes: bytes, source_label: str = "image") -> int:
        self._loaded_source_image_bytes = raw_bytes
        try:
            bg_tol = float(self.bg_tol_var.get() if self.bg_tol_var else "38")
        except ValueError:
            bg_tol = 38.0
        try:
            alpha_cut = int(self.alpha_cut_var.get() if self.alpha_cut_var else "128")
        except ValueError:
            alpha_cut = 128
        try:
            defade = float(self.defade_var.get() if self.defade_var else "0.65")
        except ValueError:
            defade = 0.65
        try:
            rows = max(1, int(self.sheet_rows_var.get() if self.sheet_rows_var else "1"))
            cols = max(1, int(self.sheet_cols_var.get() if self.sheet_cols_var else "1"))
        except ValueError:
            rows, cols = 1, 1

        sample_mode = (self.sample_mode_var.get() if self.sample_mode_var else "dominant").strip()
        auto_crop = bool(self.auto_crop_var.get()) if self.auto_crop_var else True
        keep_aspect = bool(self.preserve_aspect_var.get()) if self.preserve_aspect_var else True
        islands = bool(self.auto_islands_var.get()) if self.auto_islands_var else False
        locked = list(self.current_frame.color_slots) if (self.lock_palette_var and self.lock_palette_var.get()) else None

        frames = import_image_to_frames(
            raw_bytes,
            platform=self.project.platform,
            mode=self.project.mode,
            target_w=self.project.width,
            target_h=self.project.height,
            bg_tolerance=bg_tol,
            alpha_cutoff=alpha_cut,
            defade_strength=defade,
            sample_mode=sample_mode,
            preserve_aspect=keep_aspect,
            auto_crop=auto_crop,
            sheet_rows=rows,
            sheet_cols=cols,
            auto_detect_islands=islands,
            locked_slots=locked,
        )
        if not frames:
            return 0
        self.push_undo_state()
        self.project.frames = frames
        self.current_frame_idx = 0
        self._rebuild_slot_buttons()
        self._refresh_all()
        msg = f"✓ Imported & tidied {len(frames)} frame(s) from {source_label} → {self.project.platform.upper()} ({self.project.mode})."
        if self.import_status_lbl:
            self.import_status_lbl.configure(text=msg)
        self._set_status(msg)
        return len(frames)

    def action_import_image_file(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.win,
            title="Load Sprite Image or Sprite Sheet",
            filetypes=[
                ("Image Files", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"),
                ("All Files", "*.*"),
            ],
        )
        if not chosen:
            return
        try:
            self.import_image_bytes(Path(chosen).read_bytes(), source_label=Path(chosen).name)
        except Exception as exc:
            msg = f"✗ Image import failed: {exc}"
            if self.import_status_lbl:
                self.import_status_lbl.configure(text=msg)
            self._set_status(msg)

    def action_paste_clipboard_image(self) -> None:
        try:
            from PIL import ImageGrab

            grabbed = ImageGrab.grabclipboard()
        except Exception as exc:
            msg = f"✗ Clipboard image read unavailable: {exc}"
            if self.import_status_lbl:
                self.import_status_lbl.configure(text=msg)
            self._set_status(msg)
            return

        if isinstance(grabbed, list) and grabbed:
            first = Path(str(grabbed[0]))
            if first.is_file():
                self.import_image_bytes(first.read_bytes(), source_label=first.name)
                return
        if isinstance(grabbed, Image.Image):
            buf = io.BytesIO()
            grabbed.save(buf, format="PNG")
            self.import_image_bytes(buf.getvalue(), source_label="clipboard")
            return
        msg = "Clipboard does not currently contain an image — copy an image first or use Load Image."
        if self.import_status_lbl:
            self.import_status_lbl.configure(text=msg)
        self._set_status(msg)

    def action_reconvert_loaded_image(self) -> None:
        if not self._loaded_source_image_bytes:
            self.action_import_image_file()
            return
        self.import_image_bytes(self._loaded_source_image_bytes, source_label="re-quantized image")

    # -------------------------------------------------------------------------
    # Code Export, Project Save/Open, Direct Studio & C64U Hardware Integration
    # -------------------------------------------------------------------------

    def _refresh_code_preview(self) -> None:
        if self.code_text is None or not self.code_text.winfo_exists():
            return
        fmt = self.export_fmt_var.get() if self.export_fmt_var else "auto"
        code = self.project.export_code(fmt)
        self.code_text.configure(state="normal")
        self.code_text.delete("1.0", tk.END)
        self.code_text.insert("1.0", code)
        self.code_text.configure(state="disabled")

    def action_copy_code(self) -> None:
        fmt = self.export_fmt_var.get() if self.export_fmt_var else "auto"
        code = self.project.export_code(fmt)
        if self.win is not None:
            try:
                self.win.clipboard_clear()
                self.win.clipboard_append(code)
            except tk.TclError:
                pass
        copy_to_clipboard(code)
        self._set_status(f"✓ Copied {len(code.splitlines())} lines ({fmt}) to clipboard.")

    def action_send_to_studio_editor(self) -> None:
        fmt = self.export_fmt_var.get() if self.export_fmt_var else "auto"
        code = self.project.export_code(fmt)
        is_py = fmt == "c64_python_bank"
        ext = ".py" if is_py else ".asm"
        lang = "py" if is_py else "asm"
        suggested = f"{self.project.name}{ext}"
        if self.on_send_to_editor is not None:
            self.on_send_to_editor(code, lang, suggested)
            self._set_status(f"✓ Sent {suggested} directly to C64U Studio editor!")
        else:
            self.action_copy_code()

    def action_save_code_file(self) -> None:
        fmt = self.export_fmt_var.get() if self.export_fmt_var else "auto"
        ext = ".py" if fmt == "c64_python_bank" else ".asm"
        chosen = filedialog.asksaveasfilename(
            parent=self.win,
            title="Save Generated Sprite Code",
            initialfile=f"{self.project.name}{ext}",
            defaultextension=ext,
        )
        if chosen:
            Path(chosen).write_text(self.project.export_code(fmt), encoding="utf-8")
            self._set_status(f"✓ Saved {Path(chosen).name}")

    def action_export_binary(self) -> None:
        chosen = filedialog.asksaveasfilename(
            parent=self.win,
            title="Export Raw Sprite Binary",
            initialfile=f"{self.project.name}.bin",
            defaultextension=".bin",
            filetypes=[("Binary Sprite", "*.bin *.spr"), ("All Files", "*.*")],
        )
        if chosen:
            raw = self.project.to_binary()
            Path(chosen).write_bytes(raw)
            self._set_status(f"✓ Exported {len(raw)} bytes to {Path(chosen).name}")

    def action_export_png_sheet(self) -> None:
        chosen = filedialog.asksaveasfilename(
            parent=self.win,
            title="Export PNG Sprite Sheet",
            initialfile=f"{self.project.name}_sheet.png",
            defaultextension=".png",
            filetypes=[("PNG Image", "*.png")],
        )
        if chosen:
            Path(chosen).write_bytes(self.project.to_png_sheet_bytes(scale=4))
            self._set_status(f"✓ Exported PNG sprite sheet to {Path(chosen).name}")

    def action_export_gif(self) -> None:
        chosen = filedialog.asksaveasfilename(
            parent=self.win,
            title="Export Animated GIF",
            initialfile=f"{self.project.name}.gif",
            defaultextension=".gif",
            filetypes=[("Animated GIF", "*.gif")],
        )
        if chosen:
            Path(chosen).write_bytes(self.project.to_animated_gif_bytes(scale=6))
            self._set_status(f"✓ Exported Animated GIF to {Path(chosen).name}")

    def action_save_project_json(self) -> None:
        chosen = filedialog.asksaveasfilename(
            parent=self.win,
            title="Save Sprite Studio Project (.json)",
            initialfile=f"{self.project.name}.sprite.json",
            defaultextension=".json",
            filetypes=[("Sprite Project JSON", "*.json")],
        )
        if chosen:
            Path(chosen).write_text(json.dumps(self.project.to_dict(), indent=2), encoding="utf-8")
            self._set_status(f"✓ Saved project: {Path(chosen).name}")

    def action_open_project_json(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.win,
            title="Open Sprite Studio Project (.json)",
            filetypes=[("Sprite Project JSON", "*.json"), ("All Files", "*.*")],
        )
        if not chosen:
            return
        try:
            data = json.loads(Path(chosen).read_text(encoding="utf-8"))
            self.push_undo_state()
            self.project = SpriteAnimationProject.from_dict(data)
            self.current_frame_idx = 0
            if self.name_var:
                self.name_var.set(self.project.name)
            self._sync_platform_combos()
            self._rebuild_slot_buttons()
            self._rebuild_palette_swatches()
            self._refresh_all()
            self._set_status(f"✓ Loaded project: {Path(chosen).name} ({len(self.project.frames)} frames)")
        except Exception as exc:
            self._set_status(f"✗ Failed to open project: {exc}")

    def action_run_on_c64u(self) -> None:
        """Compile a runnable VIC-II animation PRG and deploy straight to the configured C64U via DMA."""
        asm_source = self.project.export_code("c64_runnable_prg_asm")
        self._set_status("Building runnable C64 sprite preview & sending via DMA...")

        def _worker() -> None:
            try:
                with tempfile.TemporaryDirectory(prefix="c64u_spr_dma_") as td:
                    asm_p = Path(td) / "sprite_preview.asm"
                    prg_p = Path(td) / "sprite_preview.prg"
                    asm_p.write_text(asm_source, encoding="utf-8")
                    comp = CrossCompiler()
                    res = comp.compile(asm_p, output_prg=prg_p, assembler="kickass")
                    if not res.success or not prg_p.exists():
                        msg = f"✗ KickAssembler error: {res.error_message or res.stderr or res.stdout}"
                    else:
                        client = getattr(self.parent, "client", None)
                        if client is None:
                            from .client import C64UClient
                            client = C64UClient()
                        dma_res = client.run_prg(prg_p)
                        msg = f"✓ Deployed {prg_p.stat().st_size}B sprite preview to C64U ({client.host}): {dma_res}"
            except Exception as exc:
                msg = f"✗ C64U DMA failed: {exc}"

            def _done() -> None:
                self._set_status(msg)
                if self.hw_status_lbl and self.hw_status_lbl.winfo_exists():
                    self.hw_status_lbl.configure(text=msg)

            if getattr(self.parent, "_in_mainloop", False) and self.win is not None and self.win.winfo_exists():
                self.win.after(0, _done)
            else:
                _done()

        if getattr(self.parent, "_in_mainloop", False):
            threading.Thread(target=_worker, daemon=True).start()
        else:
            _worker()

    def action_preview_c64sim(self) -> None:
        """Compile runnable C64 sprite preview PRG, run in headless `c64sim`, and render in Preview canvas."""
        asm_source = self.project.export_code("c64_runnable_prg_asm")
        self._set_status("Compiling & rendering sprite animation in headless c64sim...")

        def _worker() -> None:
            sim_img_bytes: Optional[bytes] = None
            try:
                with tempfile.TemporaryDirectory(prefix="c64u_spr_sim_") as td:
                    asm_p = Path(td) / "sprite_preview.asm"
                    prg_p = Path(td) / "sprite_preview.prg"
                    png_p = Path(td) / "sim_out.png"
                    asm_p.write_text(asm_source, encoding="utf-8")
                    comp = CrossCompiler()
                    res = comp.compile(asm_p, output_prg=prg_p, assembler="kickass")
                    if not res.success or not prg_p.exists():
                        msg = f"✗ KickAssembler error: {res.error_message or res.stderr or res.stdout}"
                    else:
                        sim_script = tools_root() / "tools" / "c64sim" / "c64sim.py"
                        proc = subprocess.run(
                            [sys.executable, str(sim_script), str(prg_p), "--frames", "40", "--scale", "2", "--out", str(png_p)],
                            cwd=tools_root(),
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        if proc.returncode == 0 and png_p.exists():
                            sim_img_bytes = png_p.read_bytes()
                            msg = f"✓ Rendered {prg_p.stat().st_size}B PRG in headless VIC-II c64sim!"
                        else:
                            msg = f"✗ c64sim failed: {(proc.stderr or proc.stdout).strip()}"
            except Exception as exc:
                msg = f"✗ c64sim preview error: {exc}"

            def _done() -> None:
                self._set_status(msg)
                if self.hw_status_lbl and self.hw_status_lbl.winfo_exists():
                    self.hw_status_lbl.configure(text=msg)
                if sim_img_bytes and self.preview_canvas is not None and self.preview_canvas.winfo_exists():
                    self._stop_playback()
                    self.switch_right_tab("animate")
                    im = Image.open(io.BytesIO(sim_img_bytes))
                    im.thumbnail((340, 160), Image.Resampling.NEAREST)
                    self._sim_photo = ImageTk.PhotoImage(im, master=self.win)
                    self.preview_canvas.delete("all")
                    cw = max(160, self.preview_canvas.winfo_width() or 350)
                    ch = max(120, self.preview_canvas.winfo_height() or 170)
                    self.preview_canvas.create_image(cw // 2, ch // 2, image=self._sim_photo, anchor="center")

            if getattr(self.parent, "_in_mainloop", False) and self.win is not None and self.win.winfo_exists():
                self.win.after(0, _done)
            else:
                _done()

        if getattr(self.parent, "_in_mainloop", False):
            threading.Thread(target=_worker, daemon=True).start()
        else:
            _worker()

    # -------------------------------------------------------------------------
    # Game Sprite Auto-Finder, Multi-Frame Loader & Round-Trip Code Re-Inserter
    # -------------------------------------------------------------------------

    def _sync_reinsert_buttons(self) -> None:
        has_link = self.active_source_group is not None
        state = tk.NORMAL if has_link else tk.DISABLED
        if self.reinsert_btn is not None and self.reinsert_btn.winfo_exists():
            self.reinsert_btn.configure(state=state)
        if self.reinsert_tab_btn is not None and self.reinsert_tab_btn.winfo_exists():
            self.reinsert_tab_btn.configure(state=state)
        if self.linked_source_lbl is not None and self.linked_source_lbl.winfo_exists():
            if self.active_source_group is not None:
                g = self.active_source_group
                self.linked_source_lbl.configure(
                    text=f"Linked: {g.name} ({len(self.project.frames)} frame{'s' if len(self.project.frames) != 1 else ''}) — {g.source_label()}"
                )
            else:
                self.linked_source_lbl.configure(
                    text="No game sprite loaded yet. Click Auto-Find to discover sprites."
                )

    def action_scan_game_sprites(self, folder: Optional[Path] = None) -> List[DiscoveredSpriteGroup]:
        """Auto-discover all single sprites & multi-frame animations in the current game or folder."""
        self.switch_right_tab("game")
        if folder is not None:
            self._last_scan_folder = folder
            groups = scan_game_sprites(project_dir=folder)
        elif self.on_scan_game_sprites is not None:
            groups = self.on_scan_game_sprites()
        elif self._last_scan_folder is not None:
            groups = scan_game_sprites(project_dir=self._last_scan_folder)
        else:
            groups = scan_game_sprites(project_dir=Path.cwd())

        self.discovered_groups = list(groups)
        self._render_discovered_groups()
        total_frames = sum(g.frame_count for g in self.discovered_groups)
        msg = (
            f"✓ Found {len(self.discovered_groups)} sprite group(s) ({total_frames} total frames). Click any group to load."
            if self.discovered_groups
            else "No 64-byte sprites found in current editor/project. Use 'Scan Folder...' to pick a game folder."
        )
        if self.game_status_lbl is not None and self.game_status_lbl.winfo_exists():
            self.game_status_lbl.configure(text=msg)
        self._set_status(msg)
        return self.discovered_groups

    def action_scan_folder_dialog(self) -> None:
        init_dir = str(self._last_scan_folder or Path.cwd())
        chosen = filedialog.askdirectory(
            parent=self.win,
            title="Select C64 Game Folder to Scan for Sprites",
            initialdir=init_dir,
        )
        if chosen:
            self.action_scan_game_sprites(folder=Path(chosen))

    def _render_discovered_groups(self) -> None:
        if self.game_groups_inner is None or not self.game_groups_inner.winfo_exists():
            return
        for child in list(self.game_groups_inner.winfo_children()):
            child.destroy()
        self._group_thumb_photos.clear()
        self._group_card_widgets.clear()

        ms = self.ms
        if not self.discovered_groups:
            ms.label(
                self.game_groups_inner,
                "No sprites discovered yet.",
                surface="surface_alt",
                muted=ms.is_modern,
                anchor="w",
                padx=8,
                pady=12,
            ).pack(fill=tk.X)
            return

        for idx, grp in enumerate(self.discovered_groups):
            is_active = (
                self.active_source_group is not None
                and self.active_source_group.group_id == grp.group_id
                and self.active_source_group.file_path == grp.file_path
            )
            row = ms.frame(self.game_groups_inner, surface="surface", padx=8, pady=6)
            row.pack(fill=tk.X, pady=3)
            self._group_card_widgets.append(row)

            # Render live thumbnail of frame 0
            tmp_proj = SpriteAnimationProject(
                name=grp.name,
                platform="c64",
                mode=grp.mode,
                width=grp.width,
                height=grp.height,
                frames=grp.frames[:1],
            )
            im = tmp_proj.render_frame_pil(0, scale=2, transparent_bg=False)
            im.thumbnail((48, 42), Image.Resampling.NEAREST)
            photo = ImageTk.PhotoImage(im, master=self.win)
            self._group_thumb_photos.append(photo)

            thumb_lbl = tk.Label(row, image=photo, bg=ms.surface, bd=0, cursor="hand2")
            thumb_lbl.pack(side=tk.LEFT, padx=(0, 8))

            info = ms.frame(row, surface="surface")
            info.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

            title_txt = f"{'● ' if is_active else ''}{grp.name}"
            mode_short = "MC" if grp.mode == "multicolor" else "HR"
            sub_txt = f"{grp.frame_count} frame{'s' if grp.frame_count != 1 else ''} • {mode_short} • {grp.source_label()}"

            lbl_name = ms.label(
                info,
                title_txt,
                surface="surface",
                bold=True,
                retro_fg_key="accent_bright" if is_active else "ink",
                anchor="w",
            )
            lbl_name.pack(fill=tk.X)
            lbl_sub = ms.label(
                info,
                sub_txt,
                surface="surface",
                muted=ms.is_modern,
                retro_fg_key="cyan",
                retro_size=7,
                anchor="w",
            )
            lbl_sub.pack(fill=tk.X)

            load_btn = ms.button(
                row,
                text="LOAD",
                modern_text="Edit",
                command=lambda g=grp: self.load_discovered_group(g),
                role="primary" if not is_active else "success",
                variant="subtle" if ms.is_modern else "filled",
                height=26,
                retro_size=8,
                padx=8,
                pady=2,
            )
            load_btn.pack(side=tk.RIGHT, padx=(6, 0))

            for w in (row, thumb_lbl, info, lbl_name, lbl_sub):
                w.bind("<Double-Button-1>", lambda _e, g=grp: self.load_discovered_group(g))

    def load_discovered_group(self, group: DiscoveredSpriteGroup) -> None:
        """Load all frames of a discovered game sprite/animation group into the editor for adjustment."""
        self.push_undo_state()
        self.active_source_group = group
        cloned_frames = [f.clone() for f in group.frames]
        self.project = SpriteAnimationProject(
            name=group.name,
            platform="c64",
            mode=group.mode,
            width=group.width,
            height=group.height,
            fps=8,
            frames=cloned_frames,
        )
        self.current_frame_idx = 0
        self.active_slot = 2 if group.mode == "multicolor" else 1
        if self.name_var:
            self.name_var.set(self.project.name)
        # Auto-enable onion-skinning when loading multi-frame animations for smooth editing
        if self.onion_skin_var is not None and len(cloned_frames) > 1:
            self.onion_skin_var.set(True)
        self._sync_platform_combos()
        self._rebuild_slot_buttons()
        self._rebuild_palette_swatches()
        self._sync_reinsert_buttons()
        self._render_discovered_groups()
        self._refresh_all()
        msg = (
            f"✓ Loaded '{group.name}' ({len(cloned_frames)} frame{'s' if len(cloned_frames) != 1 else ''}, "
            f"{group.mode}) from {group.source_label()}. Adjust & click 'Re-Insert Code'."
        )
        if self.game_status_lbl is not None and self.game_status_lbl.winfo_exists():
            self.game_status_lbl.configure(text=msg)
        self._set_status(msg)

    def action_reinsert_into_code(self) -> Tuple[bool, str]:
        """Re-insert the adjusted sprite frames back into their exact source code location."""
        grp = self.active_source_group
        if grp is None:
            msg = "No game sprite group is currently linked. Use 'Find in Game' to load one first."
            self._set_status(msg)
            return False, msg

        frames = [f.clone() for f in self.project.frames]
        if self.on_reinsert_sprite_group is not None:
            ok, msg = self.on_reinsert_sprite_group(grp, frames)
        elif grp.file_path is not None and grp.file_path.is_file():
            try:
                orig_text = grp.file_path.read_bytes().decode("utf-8")
                res = reinsert_sprite_group_detailed(orig_text, grp, frames)
                grp.file_path.write_bytes(res.updated_text.encode("utf-8"))
                ok = True
                loc = f"L{res.start_line}" if res.start_line == res.end_line else f"L{res.start_line}-L{res.end_line}"
                suffix = f" ({res.note})" if res.note else ""
                msg = (
                    f"✓ Re-inserted {res.frames_written} frame(s) of '{grp.name}' into "
                    f"{grp.file_path.name} at {loc} ({res.bytes_changed} byte{'s' if res.bytes_changed != 1 else ''} changed){suffix}."
                )
            except Exception as exc:
                ok = False
                msg = f"✗ Re-insert failed: {exc}"
        else:
            ok = False
            msg = "Cannot re-insert: no editor callback or file path available."

        if ok:
            # Re-scan so offsets stay fresh for subsequent edits & re-insertions
            refreshed = self.action_scan_game_sprites(
                folder=self._last_scan_folder if grp.source_kind == "file" and self.on_scan_game_sprites is None else None
            )
            matched = next(
                (
                    g
                    for g in refreshed
                    if g.name == grp.name and g.file_path == grp.file_path and g.format_kind == grp.format_kind
                ),
                None,
            )
            if matched is None and grp.frame_spans and grp.frame_spans[0].base_address is not None:
                anchor_addr = grp.frame_spans[0].base_address
                matched = next(
                    (
                        g
                        for g in refreshed
                        if g.format_kind == grp.format_kind
                        and g.file_path == grp.file_path
                        and any(sp.base_address == anchor_addr for sp in g.frame_spans)
                    ),
                    None,
                )
            if matched is not None:
                self.active_source_group = matched
            self._sync_reinsert_buttons()
            self._render_discovered_groups()

        if self.game_status_lbl is not None and self.game_status_lbl.winfo_exists():
            self.game_status_lbl.configure(text=msg)
        self._set_status(msg)
        return ok, msg
