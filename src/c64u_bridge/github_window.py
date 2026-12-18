"""
User-Friendly GitHub Upload & Git Assistant Window for C64U Studio.

Designed to make Git and GitHub effortless and non-intimidating for Commodore 64
developers:
- Plain-English status headlines ("3 files ready to save & upload")
- Automatic C64 `.gitignore` and `.env` password protection
- 1-click "Create New GitHub Repo & Upload" (via `gh`) OR paste any GitHub URL
- File checklist with live green/red diff preview
- Auto-suggested commit messages + quick preset buttons
- Safe "Get Latest Changes (Pull)", "Save Locally Only", and "Undo Last Unpushed Save"
- Adapts automatically to ModernTtk or Classic Retro C64 Studio themes
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING, Callable, Dict, List, Optional

from .github_sync import (
    GitActionResult,
    GitEnvironmentStatus,
    GitFileChange,
    GitHubSyncManager,
    GitRepoStatus,
    find_studio_root,
    is_studio_protected_folder,
    suggest_commit_message,
)
from .project import find_manifest
from .ide_tools_windows import _make_btn, _palette_for_parent
from .modern_ui import HAS_MODERNTTK, StudioScrollbar

if TYPE_CHECKING:
    from .c64_studio import C64StudioApp


class GitHubSyncWindow:
    """Approachable, plain-English GitHub Sync & Upload Assistant for C64U Studio."""

    def __init__(self, parent: "C64StudioApp", manager: Optional[GitHubSyncManager] = None) -> None:
        self.parent = parent
        self.manager = manager or GitHubSyncManager()
        self.win: Optional[tk.Toplevel] = None
        self.current_folder: Path = self._infer_initial_folder()
        self.env_status: GitEnvironmentStatus = GitEnvironmentStatus()
        self.repo_status: GitRepoStatus = GitRepoStatus(folder=self.current_folder)
        self.active_tab: str = "upload"
        self._busy: bool = False
        self._file_vars: Dict[str, tk.BooleanVar] = {}
        self._displayed_changes: List[GitFileChange] = []

    def _infer_initial_folder(self) -> Path:
        loaded = getattr(self.parent, "loaded_file", None)
        if loaded is not None:
            p = Path(loaded).resolve()
            folder = p.parent if p.is_file() else p
            if folder.is_dir() and not is_studio_protected_folder(folder):
                manifest = find_manifest(p)
                if manifest is not None and not is_studio_protected_folder(manifest.parent):
                    return manifest.parent.resolve()
                return folder
        studio_root = find_studio_root()
        if studio_root is not None:
            game_dev = studio_root / "game_dev"
            if game_dev.is_dir():
                return game_dev.resolve()
        return Path.cwd().resolve()

    def show(self, folder: Optional[Path] = None) -> tk.Toplevel:
        if folder is not None and Path(folder).exists():
            p = Path(folder).resolve()
            self.current_folder = p.parent if p.is_file() else p
        else:
            self.current_folder = self._infer_initial_folder()

        if self.win is not None and self.win.winfo_exists():
            self.refresh()
            self.win.lift()
            self.win.focus_set()
            return self.win

        pal = _palette_for_parent(self.parent)
        modern = self.parent.is_modern_ui() and HAS_MODERNTTK
        win = tk.Toplevel(self.parent.root)
        win.title("C64U Studio — GitHub Sync & Upload Assistant")
        win.geometry("1040x700")
        win.configure(bg=pal["bg"])
        self.win = win

        # -------------------------------------------------------------------
        # 1. Friendly Header & Folder Bar
        # -------------------------------------------------------------------
        hdr = tk.Frame(win, bg=pal["surface"], padx=14, pady=10)
        hdr.pack(fill=tk.X)

        title_row = tk.Frame(hdr, bg=pal["surface"])
        title_row.pack(fill=tk.X)

        tk.Label(
            title_row,
            text="GitHub Sync & Upload Assistant",
            font=(pal["ui_font"], 12, "bold"),
            bg=pal["surface"],
            fg=pal["accent"],
            anchor="w",
        ).pack(side=tk.LEFT)

        self.env_lbl = tk.Label(
            title_row,
            text="Checking Git & GitHub...",
            font=(pal["ui_font"], 8),
            bg=pal["surface"],
            fg=pal["muted"],
            anchor="e",
        )
        self.env_lbl.pack(side=tk.RIGHT)

        folder_row = tk.Frame(hdr, bg=pal["surface"])
        folder_row.pack(fill=tk.X, pady=(6, 0))

        self.folder_lbl = tk.Label(
            folder_row,
            text=f"Project Folder: {self.current_folder}",
            font=(pal["font"], 8),
            bg=pal["surface"],
            fg=pal["fg"],
            anchor="w",
        )
        self.folder_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.btn_open_github = _make_btn(
            folder_row, "Open on GitHub", self.action_open_on_github, pal, modern=modern
        )
        self.btn_open_github.pack(side=tk.RIGHT, padx=(6, 0))
        _make_btn(folder_row, "Refresh", self.refresh, pal, modern=modern).pack(side=tk.RIGHT, padx=(6, 0))
        _make_btn(folder_row, "Choose Folder...", self.action_choose_folder, pal, modern=modern).pack(side=tk.RIGHT)

        # Plain-English Status Headline Strip
        self.headline_lbl = tk.Label(
            win,
            text="Inspecting your project...",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface_alt"],
            fg=pal["fg"],
            anchor="w",
            padx=14,
            pady=7,
        )
        self.headline_lbl.pack(fill=tk.X, padx=10, pady=(8, 4))

        # -------------------------------------------------------------------
        # 2. Friendly 3-Tab Navigation Bar
        # -------------------------------------------------------------------
        nav = tk.Frame(win, bg=pal["bg"], padx=10, pady=2)
        nav.pack(fill=tk.X)

        self._nav_buttons: Dict[str, tk.Widget] = {}
        for tid, label in (
            ("upload", "1. Save & Upload"),
            ("setup", "2. Setup & Connect GitHub"),
            ("history", "3. Recent Saves & Branches"),
        ):
            btn = _make_btn(nav, label, lambda k=tid: self.switch_tab(k), pal, modern=modern)
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self._nav_buttons[tid] = btn

        self.branch_pill_lbl = tk.Label(
            nav,
            text="",
            font=(pal["font"], 8, "bold"),
            bg=pal["bg"],
            fg=pal["success"],
            anchor="e",
        )
        self.branch_pill_lbl.pack(side=tk.RIGHT)

        # Main Tab Stack
        self.tab_stack = tk.Frame(win, bg=pal["bg"], padx=10, pady=6)
        self.tab_stack.pack(fill=tk.BOTH, expand=True)

        self._build_upload_tab(pal, modern)
        self._build_setup_tab(pal, modern)
        self._build_history_tab(pal, modern)

        # -------------------------------------------------------------------
        # 3. Calm Plain-English Result & Guidance Banner (Bottom)
        # -------------------------------------------------------------------
        self.feedback_frame = tk.Frame(win, bg=pal["surface"], padx=12, pady=8)
        self.feedback_frame.pack(fill=tk.X, side=tk.BOTTOM, padx=10, pady=(0, 10))

        self.feedback_title = tk.Label(
            self.feedback_frame,
            text="Tip: Everything here is safe — we never force-push or erase your code.",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["accent"],
            anchor="w",
        )
        self.feedback_title.pack(fill=tk.X)

        self.feedback_body = tk.Label(
            self.feedback_frame,
            text="Pick the files you want to include, write a quick note about what changed, and click 'Save & Upload to GitHub'.",
            font=(pal["ui_font"], 8),
            bg=pal["surface"],
            fg=pal["muted"],
            anchor="w",
            justify=tk.LEFT,
            wraplength=980,
        )
        self.feedback_body.pack(fill=tk.X, pady=(2, 0))

        win.bind("<Escape>", lambda _e: win.destroy())
        self.refresh(auto_select_tab=True)
        return win

    # -----------------------------------------------------------------------
    # Tab 1: Save & Upload
    # -----------------------------------------------------------------------

    def _build_upload_tab(self, pal: Dict[str, str], modern: bool) -> None:
        self.pane_upload = tk.Frame(self.tab_stack, bg=pal["bg"])

        # Top split: File Checklist (left) + Live Changes Preview (right)
        split = tk.PanedWindow(self.pane_upload, orient=tk.HORIZONTAL, bg=pal["bg"], sashwidth=5, bd=0)
        split.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        left = tk.Frame(split, bg=pal["surface"], padx=8, pady=8)
        right = tk.Frame(split, bg=pal["surface"], padx=8, pady=8)
        split.add(left, minsize=340, width=410)
        split.add(right, minsize=400, width=560)

        l_hdr = tk.Frame(left, bg=pal["surface"])
        l_hdr.pack(fill=tk.X, pady=(0, 4))
        tk.Label(
            l_hdr,
            text="Files Changed in Project:",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["fg"],
        ).pack(side=tk.LEFT)
        _make_btn(l_hdr, "None", lambda: self._set_all_files_checked(False), pal, modern=modern).pack(side=tk.RIGHT, padx=(4, 0))
        _make_btn(l_hdr, "All", lambda: self._set_all_files_checked(True), pal, modern=modern).pack(side=tk.RIGHT)

        self.secret_warn_lbl = tk.Label(
            left,
            text="",
            font=(pal["ui_font"], 8),
            bg=pal["surface"],
            fg=pal["warning"],
            anchor="w",
            wraplength=380,
            justify=tk.LEFT,
        )

        # Scrollable checklist canvas
        chk_wrap = tk.Frame(left, bg=pal["editor_bg"])
        chk_wrap.pack(fill=tk.BOTH, expand=True)
        chk_scroll = StudioScrollbar(chk_wrap, orient="vertical") if modern else tk.Scrollbar(chk_wrap, orient="vertical")
        chk_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.files_canvas = tk.Canvas(
            chk_wrap,
            bg=pal["editor_bg"],
            highlightthickness=0,
            bd=0,
            yscrollcommand=chk_scroll.set,
        )
        self.files_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        chk_scroll.config(command=self.files_canvas.yview)
        self.files_inner = tk.Frame(self.files_canvas, bg=pal["editor_bg"])
        self._files_win_id = self.files_canvas.create_window((0, 0), window=self.files_inner, anchor="nw")
        self.files_inner.bind(
            "<Configure>",
            lambda _e: self.files_canvas.configure(scrollregion=self.files_canvas.bbox("all")),
        )

        # Right: Diff Preview
        self.diff_hdr_lbl = tk.Label(
            right,
            text="Click any file on the left to preview what changed:",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["fg"],
            anchor="w",
        )
        self.diff_hdr_lbl.pack(fill=tk.X, pady=(0, 4))

        diff_wrap = tk.Frame(right, bg=pal["editor_bg"])
        diff_wrap.pack(fill=tk.BOTH, expand=True)
        d_scroll = StudioScrollbar(diff_wrap, orient="vertical") if modern else tk.Scrollbar(diff_wrap, orient="vertical")
        d_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.diff_text = tk.Text(
            diff_wrap,
            font=(pal["font"], 8),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            bd=0,
            padx=8,
            pady=6,
            wrap="none",
            yscrollcommand=d_scroll.set,
        )
        self.diff_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        d_scroll.config(command=self.diff_text.yview)
        self.diff_text.tag_configure("add", foreground=pal["success"])
        self.diff_text.tag_configure("del", foreground=pal["danger"])
        self.diff_text.tag_configure("hunk", foreground=pal["accent"])
        self.diff_text.configure(state="disabled")

        # Bottom Action Card: Commit Message + 1-Click Upload
        card = tk.Frame(self.pane_upload, bg=pal["surface"], padx=12, pady=10)
        card.pack(fill=tk.X)

        msg_row = tk.Frame(card, bg=pal["surface"])
        msg_row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            msg_row,
            text="What did you change? (short note):",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["fg"],
        ).pack(side=tk.LEFT)

        for chip_lbl, chip_val in (
            ("Auto-Suggest", None),
            ("Save progress", "Save progress"),
            ("Fix bug", "Fix bug"),
            ("New feature", "Add new feature"),
        ):
            _make_btn(
                msg_row,
                chip_lbl,
                lambda v=chip_val: self._fill_commit_msg(v),
                pal,
                modern=modern,
            ).pack(side=tk.RIGHT, padx=(4, 0))

        self.commit_msg_var = tk.StringVar(master=self.win, value="")
        self.commit_msg_entry = tk.Entry(
            card,
            textvariable=self.commit_msg_var,
            font=(pal["ui_font"], 10),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            insertbackground=pal["fg"],
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=pal["accent"],
        )
        self.commit_msg_entry.pack(fill=tk.X, ipady=6, pady=(0, 8))
        self.commit_msg_entry.bind("<Return>", lambda _e: self.action_save_and_upload(push=True))

        btn_row = tk.Frame(card, bg=pal["surface"])
        btn_row.pack(fill=tk.X)

        self.btn_upload = _make_btn(
            btn_row,
            "⬆ Save & Upload to GitHub",
            lambda: self.action_save_and_upload(push=True),
            pal,
            success=True,
            modern=modern,
        )
        self.btn_upload.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_save_local = _make_btn(
            btn_row,
            "Save Locally Only",
            lambda: self.action_save_and_upload(push=False),
            pal,
            modern=modern,
        )
        self.btn_save_local.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_pull = _make_btn(
            btn_row,
            "⬇ Get Latest Changes (Pull)",
            self.action_pull_latest,
            pal,
            accent=True,
            modern=modern,
        )
        self.btn_pull.pack(side=tk.LEFT)

        self.save_open_tabs_var = tk.BooleanVar(master=self.win, value=True)
        tk.Checkbutton(
            btn_row,
            text="Save open editor tabs first",
            variable=self.save_open_tabs_var,
            font=(pal["ui_font"], 8),
            bg=pal["surface"],
            fg=pal["muted"],
            selectcolor=pal["editor_bg"],
            activebackground=pal["surface"],
        ).pack(side=tk.RIGHT)

    # -----------------------------------------------------------------------
    # Tab 2: Guided Setup & Connect GitHub
    # -----------------------------------------------------------------------

    def _build_setup_tab(self, pal: Dict[str, str], modern: bool) -> None:
        self.pane_setup = tk.Frame(self.tab_stack, bg=pal["bg"])

        # Card A: Your Name & Email (Author Identity)
        card_id = tk.Frame(self.pane_setup, bg=pal["surface"], padx=14, pady=10)
        card_id.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            card_id,
            text="Step 1 — Your Name & Email (shown on your GitHub commits)",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["accent"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        id_row = tk.Frame(card_id, bg=pal["surface"])
        id_row.pack(fill=tk.X)
        tk.Label(id_row, text="Name:", font=(pal["ui_font"], 8), bg=pal["surface"], fg=pal["fg"]).pack(side=tk.LEFT)
        self.author_name_var = tk.StringVar(master=self.win, value="")
        tk.Entry(
            id_row, textvariable=self.author_name_var, width=24,
            font=(pal["font"], 9), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(4, 12), ipady=3)

        tk.Label(id_row, text="Email:", font=(pal["ui_font"], 8), bg=pal["surface"], fg=pal["fg"]).pack(side=tk.LEFT)
        self.author_email_var = tk.StringVar(master=self.win, value="")
        tk.Entry(
            id_row, textvariable=self.author_email_var, width=30,
            font=(pal["font"], 9), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(4, 10), ipady=3)

        _make_btn(id_row, "Save Identity", self.action_save_identity, pal, accent=True, modern=modern).pack(side=tk.LEFT)

        # Card B: Option 1 — Create Brand-New GitHub Repo
        card_new = tk.Frame(self.pane_setup, bg=pal["surface"], padx=14, pady=10)
        card_new.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            card_new,
            text="Step 2A — Create a Brand-New GitHub Repository (easiest with GitHub CLI)",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["success"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        new_row = tk.Frame(card_new, bg=pal["surface"])
        new_row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(new_row, text="Repo Name:", font=(pal["ui_font"], 8), bg=pal["surface"], fg=pal["fg"]).pack(side=tk.LEFT)
        self.new_repo_name_var = tk.StringVar(master=self.win, value=self.current_folder.name)
        tk.Entry(
            new_row, textvariable=self.new_repo_name_var, width=24,
            font=(pal["font"], 9), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(4, 12), ipady=3)

        tk.Label(new_row, text="Description:", font=(pal["ui_font"], 8), bg=pal["surface"], fg=pal["fg"]).pack(side=tk.LEFT)
        self.new_repo_desc_var = tk.StringVar(master=self.win, value="Commodore 64 project built with C64U Studio")
        tk.Entry(
            new_row, textvariable=self.new_repo_desc_var, width=36,
            font=(pal["ui_font"], 9), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(4, 10), ipady=3, fill=tk.X, expand=True)

        new_row2 = tk.Frame(card_new, bg=pal["surface"])
        new_row2.pack(fill=tk.X)
        self.new_repo_private_var = tk.BooleanVar(master=self.win, value=False)
        tk.Checkbutton(
            new_row2,
            text="Make repository Private (only visible to you)",
            variable=self.new_repo_private_var,
            font=(pal["ui_font"], 8),
            bg=pal["surface"],
            fg=pal["fg"],
            selectcolor=pal["editor_bg"],
            activebackground=pal["surface"],
        ).pack(side=tk.LEFT)

        _make_btn(
            new_row2,
            "Create GitHub Repo & Upload",
            self.action_create_github_repo,
            pal,
            success=True,
            modern=modern,
        ).pack(side=tk.RIGHT)
        _make_btn(
            new_row2,
            "Sign In to GitHub (gh)",
            self.action_launch_gh_login,
            pal,
            modern=modern,
        ).pack(side=tk.RIGHT, padx=(0, 8))

        # Card C: Option 2 — Connect Existing GitHub Repo URL
        card_url = tk.Frame(self.pane_setup, bg=pal["surface"], padx=14, pady=10)
        card_url.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            card_url,
            text="Step 2B — Or Connect an Existing GitHub Repository URL",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["accent"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 4))
        tk.Label(
            card_url,
            text="Paste a GitHub link like https://github.com/yourname/my-c64-game (or just yourname/my-c64-game):",
            font=(pal["ui_font"], 8),
            bg=pal["surface"],
            fg=pal["muted"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        url_row = tk.Frame(card_url, bg=pal["surface"])
        url_row.pack(fill=tk.X)
        self.remote_url_var = tk.StringVar(master=self.win, value="")
        tk.Entry(
            url_row, textvariable=self.remote_url_var,
            font=(pal["font"], 9), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8), ipady=4)
        _make_btn(url_row, "Connect Repository", self.action_connect_remote, pal, accent=True, modern=modern).pack(side=tk.LEFT)

        # Card D: Safety & C64 .gitignore
        card_safe = tk.Frame(self.pane_setup, bg=pal["surface"], padx=14, pady=10)
        card_safe.pack(fill=tk.X)
        tk.Label(
            card_safe,
            text="Safety Helpers — Keep Passwords & Temporary Files Private",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["fg"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))
        safe_row = tk.Frame(card_safe, bg=pal["surface"])
        safe_row.pack(fill=tk.X)
        _make_btn(safe_row, "Start Git in This Folder", self.action_init_repo, pal, modern=modern).pack(side=tk.LEFT, padx=(0, 8))
        _make_btn(safe_row, "Create Safe C64 .gitignore", self.action_create_gitignore, pal, modern=modern).pack(side=tk.LEFT)
        self.gitignore_status_lbl = tk.Label(
            safe_row,
            text="",
            font=(pal["ui_font"], 8),
            bg=pal["surface"],
            fg=pal["muted"],
            anchor="w",
        )
        self.gitignore_status_lbl.pack(side=tk.LEFT, padx=(12, 0))

    # -----------------------------------------------------------------------
    # Tab 3: Recent Saves (History) & Safe Experiment Branches
    # -----------------------------------------------------------------------

    def _build_history_tab(self, pal: Dict[str, str], modern: bool) -> None:
        self.pane_history = tk.Frame(self.tab_stack, bg=pal["bg"])

        # Top: Safe Branch Switcher
        br_card = tk.Frame(self.pane_history, bg=pal["surface"], padx=12, pady=10)
        br_card.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            br_card,
            text="Branches — Try new ideas safely without breaking your main code",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["accent"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        br_row = tk.Frame(br_card, bg=pal["surface"])
        br_row.pack(fill=tk.X)
        tk.Label(br_row, text="Switch to:", font=(pal["ui_font"], 8), bg=pal["surface"], fg=pal["fg"]).pack(side=tk.LEFT)
        self.branch_select_var = tk.StringVar(master=self.win, value="main")
        self.branch_menu = tk.OptionMenu(br_row, self.branch_select_var, "main")
        self.branch_menu.configure(
            font=(pal["font"], 8), bg=pal["editor_bg"], fg=pal["editor_fg"],
            relief=tk.FLAT, highlightthickness=0,
        )
        self.branch_menu.pack(side=tk.LEFT, padx=(4, 6))
        _make_btn(br_row, "Switch Branch", self.action_switch_branch, pal, modern=modern).pack(side=tk.LEFT, padx=(0, 16))

        tk.Label(br_row, text="New Experiment:", font=(pal["ui_font"], 8), bg=pal["surface"], fg=pal["fg"]).pack(side=tk.LEFT)
        self.new_branch_var = tk.StringVar(master=self.win, value="")
        tk.Entry(
            br_row, textvariable=self.new_branch_var, width=22,
            font=(pal["font"], 9), bg=pal["editor_bg"], fg=pal["editor_fg"], relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(4, 6), ipady=3)
        _make_btn(br_row, "Create & Switch", self.action_create_branch, pal, accent=True, modern=modern).pack(side=tk.LEFT)

        # Bottom: Recent Saves List + Safe Undo
        hist_card = tk.Frame(self.pane_history, bg=pal["surface"], padx=12, pady=10)
        hist_card.pack(fill=tk.BOTH, expand=True)

        h_hdr = tk.Frame(hist_card, bg=pal["surface"])
        h_hdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            h_hdr,
            text="Recent Saves (Commit History):",
            font=(pal["ui_font"], 9, "bold"),
            bg=pal["surface"],
            fg=pal["fg"],
        ).pack(side=tk.LEFT)
        self.btn_undo_commit = _make_btn(
            h_hdr,
            "Undo Last Unpushed Save (Keep My Edits)",
            self.action_undo_last_commit,
            pal,
            danger=True,
            modern=modern,
        )
        self.btn_undo_commit.pack(side=tk.RIGHT)

        self.history_listbox = tk.Listbox(
            hist_card,
            font=(pal["font"], 9),
            bg=pal["editor_bg"],
            fg=pal["editor_fg"],
            selectbackground=pal["select_bg"],
            bd=0,
            highlightthickness=0,
            activestyle="none",
        )
        self.history_listbox.pack(fill=tk.BOTH, expand=True)

    # -----------------------------------------------------------------------
    # Navigation, Refresh & Async Helpers
    # -----------------------------------------------------------------------

    def switch_tab(self, tab_id: str) -> None:
        self.active_tab = tab_id
        for p in (self.pane_upload, self.pane_setup, self.pane_history):
            p.pack_forget()
        target = {
            "upload": self.pane_upload,
            "setup": self.pane_setup,
            "history": self.pane_history,
        }.get(tab_id, self.pane_upload)
        target.pack(fill=tk.BOTH, expand=True)

    def _set_feedback(self, title: str, body: str, *, ok: Optional[bool] = None) -> None:
        if self.win is None or not self.win.winfo_exists():
            return
        pal = _palette_for_parent(self.parent)
        color = pal["accent"] if ok is None else (pal["success"] if ok else pal["danger"])
        self.feedback_title.configure(text=title, fg=color)
        self.feedback_body.configure(text=body)

    def _apply_result(self, res: GitActionResult) -> None:
        msg = res.message
        if res.friendly_hint:
            msg = f"{msg}  {res.friendly_hint}"
        self._set_feedback(res.title, msg, ok=res.ok)
        if hasattr(self.parent, "_write_log"):
            mark = "✓" if res.ok else "!"
            self.parent._write_log(f"{mark} GitHub Sync: {res.title} — {res.message}")
        if hasattr(self.parent, "notify"):
            self.parent.notify(res.title.upper(), severity="information" if res.ok else "warning")
        self.refresh()

    def _run_bg(self, fn: Callable[[], GitActionResult], *, busy_msg: str) -> None:
        if self._busy:
            return
        self._busy = True
        self._set_feedback("Working...", busy_msg, ok=None)

        def _worker() -> None:
            res = fn()
            if self.win is not None and self.win.winfo_exists():
                self.win.after(0, lambda: self._finish_bg(res))
            else:
                self._busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_bg(self, res: GitActionResult) -> None:
        self._busy = False
        self._apply_result(res)

    def refresh(self, *, auto_select_tab: bool = False) -> GitRepoStatus:
        self.env_status = self.manager.detect_environment(self.current_folder)
        self.repo_status = self.manager.inspect_repo(self.current_folder)

        if self.win is None or not self.win.winfo_exists():
            return self.repo_status

        pal = _palette_for_parent(self.parent)
        st = self.repo_status
        env = self.env_status

        self.env_lbl.configure(text=env.friendly_summary())
        shown_dir = st.root_dir or self.current_folder
        self.folder_lbl.configure(text=f"Program Folder: {shown_dir}")
        self.headline_lbl.configure(
            text=st.friendly_headline(),
            fg=pal["warning"] if st.is_studio_protected else pal["fg"],
        )
        self.btn_open_github.configure(state=tk.NORMAL if st.web_url else tk.DISABLED)
        if st.is_studio_protected:
            pill_txt = "Studio Protected — Pick a C64 Program Folder"
            pill_fg = pal["warning"]
        elif st.is_repo:
            pill_txt = f"Branch: {st.branch}  |  {st.repo_slug}"
            pill_fg = pal["success"]
        else:
            pill_txt = "Program not connected to Git yet"
            pill_fg = pal["muted"]
        self.branch_pill_lbl.configure(text=pill_txt, fg=pill_fg)

        # Sync identity & remote inputs
        if not self.author_name_var.get().strip() and env.user_name:
            self.author_name_var.set(env.user_name)
        if not self.author_email_var.get().strip() and env.user_email:
            self.author_email_var.set(env.user_email)
        if st.remote_url and not self.remote_url_var.get().strip():
            self.remote_url_var.set(st.remote_url)
        if not st.is_studio_protected:
            self.new_repo_name_var.set(shown_dir.name)
        else:
            self.new_repo_name_var.set("")
        self.gitignore_status_lbl.configure(
            text=(
                "Protected: select a C64 program folder first"
                if st.is_studio_protected
                else ("✓ Safe .gitignore already present" if st.has_gitignore else "No .gitignore yet (recommended)")
            )
        )

        if st.is_studio_protected:
            self._set_feedback(
                "C64U Studio Folder Protected",
                "GitHub Sync only tracks the C64 programs and games you build inside C64U Studio — never C64U Studio itself. "
                "Open a game/program file or click 'Choose Folder...' above to pick your program's folder.",
                ok=False,
            )
        elif st.ignored_enclosing_studio_repo and not st.is_repo:
            self._set_feedback(
                f"Dedicated Git Repo for '{shown_dir.name}'",
                "C64U Studio's own repository is safely ignored here. Initializing Git in this folder will create a "
                "standalone repository that tracks ONLY your C64 program.",
                ok=None,
            )

        # Populate file checklist
        for child in self.files_inner.winfo_children():
            child.destroy()
        self._file_vars.clear()
        self._displayed_changes = list(st.changes)

        if st.has_uncommitted_env:
            self.secret_warn_lbl.configure(
                text="Security tip: .env / secret files are unchecked by default so your C64U password stays private."
            )
            self.secret_warn_lbl.pack(fill=tk.X, pady=(0, 4), before=self.files_canvas.master)
        else:
            self.secret_warn_lbl.pack_forget()

        if not st.changes:
            empty_msg = (
                "C64U Studio's own folder is protected. Click 'Choose Folder...' above to open one of your C64 program folders."
                if st.is_studio_protected
                else "No edited files right now — your working folder is clean!"
            )
            tk.Label(
                self.files_inner,
                text=empty_msg,
                font=(pal["ui_font"], 9),
                bg=pal["editor_bg"],
                fg=pal["warning"] if st.is_studio_protected else pal["success"],
                padx=10,
                pady=12,
                anchor="w",
                wraplength=360,
                justify=tk.LEFT,
            ).pack(fill=tk.X)
            self._set_diff_text(
                "Choose a C64 game or program folder to inspect and publish your code."
                if st.is_studio_protected
                else "All tracked files match your latest save."
            )
        else:
            for ch in st.changes:
                var = tk.BooleanVar(master=self.win, value=not ch.is_secret_risk)
                self._file_vars[ch.path] = var
                row = tk.Frame(self.files_inner, bg=pal["editor_bg"])
                row.pack(fill=tk.X, padx=4, pady=1)

                chk = tk.Checkbutton(
                    row,
                    variable=var,
                    bg=pal["editor_bg"],
                    activebackground=pal["editor_bg"],
                    selectcolor=pal["surface"],
                    fg=pal["fg"],
                    highlightthickness=0,
                    bd=0,
                )
                chk.pack(side=tk.LEFT)

                badge_col = (
                    pal["warning"] if ch.is_secret_risk
                    else (pal["success"] if ch.friendly_status == "New file"
                          else (pal["danger"] if ch.friendly_status == "Deleted" else pal["accent"]))
                )
                lbl = tk.Label(
                    row,
                    text=f"[{ch.friendly_status:<8s}]  {ch.path}",
                    font=(pal["font"], 8),
                    bg=pal["editor_bg"],
                    fg=badge_col,
                    anchor="w",
                    cursor="hand2",
                )
                lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
                lbl.bind("<Button-1>", lambda _e, p=ch.path: self._preview_file_diff(p))

            # Auto-preview first safe file
            first = st.safe_changes[0] if st.safe_changes else st.changes[0]
            self._preview_file_diff(first.path)

        # Suggest commit message if entry is empty
        if not self.commit_msg_var.get().strip() and st.safe_changes:
            self.commit_msg_var.set(suggest_commit_message(st.safe_changes))

        # Populate commit history
        self.history_listbox.delete(0, tk.END)
        for cm in st.recent_commits:
            self.history_listbox.insert(
                tk.END, f"{cm.short_hash}  •  {cm.relative_time:<14s}  •  {cm.author:<14s}  •  {cm.message}"
            )
        can_undo = bool(st.is_repo and len(st.recent_commits) > 1 and (not st.has_upstream or st.ahead > 0))
        self.btn_undo_commit.configure(state=tk.NORMAL if can_undo else tk.DISABLED)

        # Populate branch switcher
        menu = self.branch_menu["menu"]
        menu.delete(0, tk.END)
        for br in st.branches or [st.branch]:
            menu.add_command(label=br, command=lambda b=br: self.branch_select_var.set(b))
        self.branch_select_var.set(st.branch)

        if auto_select_tab:
            self.switch_tab("upload" if (st.is_repo and st.has_remote) else "setup")

        return st

    def _set_all_files_checked(self, checked: bool) -> None:
        for path, var in self._file_vars.items():
            # Never auto-check secret files via "All"
            ch = next((c for c in self._displayed_changes if c.path == path), None)
            if checked and ch is not None and ch.is_secret_risk:
                var.set(False)
            else:
                var.set(checked)

    def _set_diff_text(self, text: str) -> None:
        self.diff_text.configure(state="normal")
        self.diff_text.delete("1.0", tk.END)
        for line in text.splitlines():
            tag = None
            if line.startswith("+") and not line.startswith("+++"):
                tag = "add"
            elif line.startswith("-") and not line.startswith("---"):
                tag = "del"
            elif line.startswith("@@"):
                tag = "hunk"
            if tag:
                self.diff_text.insert(tk.END, line + "\n", tag)
            else:
                self.diff_text.insert(tk.END, line + "\n")
        self.diff_text.configure(state="disabled")

    def _preview_file_diff(self, rel_path: str) -> None:
        self.diff_hdr_lbl.configure(text=f"Changes Preview — {rel_path}")
        diff = self.manager.get_file_diff(self.current_folder, rel_path)
        self._set_diff_text(diff)

    def _fill_commit_msg(self, preset: Optional[str]) -> None:
        if preset is None:
            self.commit_msg_var.set(suggest_commit_message(self.repo_status.safe_changes))
        else:
            self.commit_msg_var.set(preset)

    # -----------------------------------------------------------------------
    # User Actions
    # -----------------------------------------------------------------------

    def action_choose_folder(self) -> None:
        start_dir = self.current_folder
        studio_root = find_studio_root()
        if studio_root is not None and start_dir == studio_root and (studio_root / "game_dev").is_dir():
            start_dir = studio_root / "game_dev"
        chosen = filedialog.askdirectory(
            initialdir=str(start_dir),
            title="Choose Your C64 Program / Game Folder for GitHub",
        )
        if chosen:
            self.current_folder = Path(chosen).resolve()
            self.remote_url_var.set("")
            self.refresh(auto_select_tab=True)

    def action_open_on_github(self) -> None:
        if self.repo_status.web_url:
            webbrowser.open(self.repo_status.web_url)

    def action_save_identity(self) -> GitActionResult:
        res = self.manager.configure_identity(
            self.current_folder,
            self.author_name_var.get(),
            self.author_email_var.get(),
            scope="local" if self.repo_status.is_repo else "global",
        )
        self._apply_result(res)
        return res

    def action_init_repo(self) -> GitActionResult:
        res = self.manager.init_repository(self.current_folder, create_gitignore=True)
        self._apply_result(res)
        return res

    def action_create_gitignore(self) -> None:
        target = self.repo_status.root_dir or self.current_folder
        if is_studio_protected_folder(target):
            self._set_feedback(
                "C64U Studio Folder Protected",
                "Cannot create or modify .gitignore inside C64U Studio itself. Choose one of your C64 program folders first.",
                ok=False,
            )
            return
        gi = self.manager.ensure_c64_gitignore(target)
        self._set_feedback(
            "Safe C64 .gitignore Ready",
            f"Protected .env secrets and temporary build files in {gi.name}.",
            ok=True,
        )
        self.refresh()

    def action_connect_remote(self) -> GitActionResult:
        res = self.manager.connect_remote(
            self.current_folder,
            self.remote_url_var.get(),
            default_owner=self.env_status.gh_username,
        )
        self._apply_result(res)
        if res.ok:
            self.switch_tab("upload")
        return res

    def action_create_github_repo(self) -> None:
        name = self.new_repo_name_var.get().strip()
        desc = self.new_repo_desc_var.get().strip()
        private = bool(self.new_repo_private_var.get())

        def _task() -> GitActionResult:
            # Ensure author identity is set if user filled it in
            if self.author_name_var.get().strip() and self.author_email_var.get().strip() and not self.env_status.has_identity:
                self.manager.configure_identity(
                    self.current_folder,
                    self.author_name_var.get(),
                    self.author_email_var.get(),
                    scope="local" if self.repo_status.is_repo else "global",
                )
            res = self.manager.create_github_repo_via_gh(
                self.current_folder, name, private=private, description=desc
            )
            if not res.ok:
                return res
            # Immediately do the initial save & upload!
            up = self.manager.save_and_upload(
                self.current_folder,
                "Initial commit from C64U Studio",
                push=True,
            )
            if up.ok:
                return GitActionResult(
                    ok=True,
                    title="Created Repo & Uploaded Your Code!",
                    message=up.message,
                    friendly_hint="Click 'Open on GitHub' above to view your live repository!",
                    web_url=res.web_url or up.web_url,
                )
            return res

        self._run_bg(_task, busy_msg=f"Creating GitHub repository '{name}' and uploading your project...")

    def action_launch_gh_login(self) -> None:
        if not shutil.which(self.manager.gh_bin):
            self._set_feedback(
                "GitHub CLI (gh) Not Installed",
                "Install GitHub CLI from https://cli.github.com (free & official), or simply paste your GitHub repository URL in Step 2B below.",
                ok=False,
            )
            return
        try:
            if sys.platform.startswith("win"):
                subprocess.Popen(["cmd", "/k", "gh auth login"])
            elif sys.platform == "darwin":
                subprocess.Popen(["osascript", "-e", 'tell app "Terminal" to do script "gh auth login"'])
            else:
                term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal") or shutil.which("xterm")
                if term:
                    subprocess.Popen([term, "-e", "gh auth login"])
            self._set_feedback(
                "Sign-In Window Opened",
                "Follow the quick browser prompt in your terminal to sign in to GitHub, then click Refresh here!",
                ok=True,
            )
        except Exception:
            self._set_feedback(
                "Run `gh auth login` in Terminal",
                "Open a terminal and run `gh auth login` once — it signs you in through your web browser in 10 seconds.",
                ok=None,
            )

    def action_save_and_upload(self, *, push: bool = True, synchronous: bool = False) -> Optional[GitActionResult]:
        # Optionally save dirty open Studio tabs first so user's latest code is uploaded!
        if self.save_open_tabs_var.get() and hasattr(self.parent, "_get_dirty_tabs"):
            try:
                if self.parent._get_dirty_tabs():
                    self.parent.action_save_all_files()
                    self.repo_status = self.manager.inspect_repo(self.current_folder)
            except Exception:
                pass

        selected = [p for p, v in self._file_vars.items() if v.get()] if self._file_vars else None
        msg = self.commit_msg_var.get().strip() or suggest_commit_message(self.repo_status.safe_changes)

        def _task() -> GitActionResult:
            # Auto-apply typed identity if Git doesn't have one yet
            if (
                not self.env_status.has_identity
                and self.author_name_var.get().strip()
                and self.author_email_var.get().strip()
            ):
                self.manager.configure_identity(
                    self.current_folder,
                    self.author_name_var.get(),
                    self.author_email_var.get(),
                    scope="local",
                )
            res = self.manager.save_and_upload(
                self.current_folder,
                msg,
                files=selected,
                push=push,
            )
            if res.ok and self.win is not None and self.win.winfo_exists():
                self.commit_msg_var.set("")
            return res

        if synchronous:
            res = _task()
            self._apply_result(res)
            return res

        self._run_bg(
            _task,
            busy_msg="Saving your changes and uploading to GitHub..." if push else "Saving your changes locally...",
        )
        return None

    def action_pull_latest(self, *, synchronous: bool = False) -> Optional[GitActionResult]:
        if synchronous:
            res = self.manager.pull_latest(self.current_folder)
            self._apply_result(res)
            return res
        self._run_bg(
            lambda: self.manager.pull_latest(self.current_folder),
            busy_msg="Downloading latest updates from GitHub safely...",
        )
        return None

    def action_switch_branch(self) -> GitActionResult:
        res = self.manager.switch_branch(self.current_folder, self.branch_select_var.get())
        self._apply_result(res)
        return res

    def action_create_branch(self) -> GitActionResult:
        name = self.new_branch_var.get().strip()
        res = self.manager.create_and_switch_branch(self.current_folder, name)
        if res.ok:
            self.new_branch_var.set("")
        self._apply_result(res)
        return res

    def action_undo_last_commit(self) -> GitActionResult:
        res = self.manager.undo_last_unpushed_commit(self.current_folder)
        self._apply_result(res)
        return res
