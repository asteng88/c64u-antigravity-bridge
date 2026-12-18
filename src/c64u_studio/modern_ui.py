"""
ModernTtk UI Layer & Settings Modal for C64U Studio.

Provides:
- Safe ModernTtk import (installed package or local ``p:/ModernTtk`` sibling checkout).
- UI mode constants (``"modern"`` default vs. ``"retro"`` classic C64 CRT mode).
- ModernTtk theme palette -> Studio code-editor / syntax-highlighting palette bridge.
- Thin subclasses of ModernTtk widgets (``StudioButton``, ``StudioBadge``, ``StudioSwitch``,
  ``StudioCheckbox``, ``StudioCombobox``, ``StudioEntry``, ``StudioSearchBar``,
  ``StudioScrollbar``, ``StudioSegmentedButton``) so all existing Studio actions and
  tests work identically while rendering 4x supersampled ModernTtk controls.
- ``StudioSettingsModal`` for live switching between Modern Mode and Retro Mode,
  ModernTtk theme selection, dark/light toggle, motion preference, and AI defaults.
"""

from __future__ import annotations

import os
import sys
import tkinter as tk
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .platform_ui import default_ui_font


def _import_modernttk():
    # In frozen standalone builds, prefer the bundled vendored copy first so the
    # packaged app is 100% deterministic and self-contained.
    if getattr(sys, "frozen", False):
        try:
            from ._vendor import modernttk as _mtk
            return _mtk
        except ImportError:
            pass
        try:
            import modernttk as _mtk
            return _mtk
        except ImportError:
            return None

    # 1. Explicit developer override via MODERNTTK_PATH
    env_path = os.getenv("MODERNTTK_PATH", "").strip()
    if env_path:
        cand = Path(env_path)
        if (cand / "modernttk" / "__init__.py").is_file():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            try:
                import modernttk as _mtk
                return _mtk
            except ImportError:
                pass

    # 2. Externally installed modernttk package (if explicitly installed in the venv)
    try:
        import modernttk as _mtk
        return _mtk
    except ImportError:
        pass

    # 3. Local sibling developer checkout (../ModernTtk)
    candidates = [
        Path(__file__).resolve().parents[3] / "ModernTtk",
        Path("p:/ModernTtk") if os.name == "nt" else None,
    ]
    for cand in candidates:
        if cand and (cand / "modernttk" / "__init__.py").is_file():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            try:
                import modernttk as _mtk
                return _mtk
            except ImportError:
                continue

    # 4. Bundled vendored ModernTtk shipped inside every C64U Studio distribution
    try:
        from ._vendor import modernttk as _mtk
        return _mtk
    except ImportError:
        pass

    vendor_root = Path(__file__).resolve().parent / "_vendor"
    if (vendor_root / "modernttk" / "__init__.py").is_file():
        s = str(vendor_root)
        if s not in sys.path:
            sys.path.insert(0, s)
        try:
            import modernttk as _mtk
            return _mtk
        except ImportError:
            pass

    return None


mtk = _import_modernttk()
HAS_MODERNTTK: bool = mtk is not None

UI_MODE_MODERN = "modern"
UI_MODE_RETRO = "retro"
DEFAULT_UI_MODE = UI_MODE_MODERN if HAS_MODERNTTK else UI_MODE_RETRO
DEFAULT_MODERN_THEME = "fluent_dark"

MODERN_THEMES: Tuple[str, ...] = (
    "fluent_dark",
    "fluent_light",
    "darkly",
    "cyborg",
    "dracula",
    "cosmo",
    "minty",
    "rccp_blue",
    "rccp_teal",
    "rccp_fuchsia",
)

_IGNORED_TK_KWARGS = frozenset(
    {
        "font",
        "fg",
        "foreground",
        "bg",
        "background",
        "activebackground",
        "activeforeground",
        "selectcolor",
        "selectbackground",
        "selectforeground",
        "insertbackground",
        "highlightbackground",
        "highlightcolor",
        "highlightthickness",
        "relief",
        "bd",
        "borderwidth",
        "anchor",
        "padx",
        "pady",
        "overrelief",
    }
)


def normalize_ui_mode(value: Optional[str]) -> str:
    raw = (value or "").strip().lower()
    if raw in ("retro", "classic", "c64"):
        return UI_MODE_RETRO
    if raw in ("modern", "modernttk", "fluent"):
        return UI_MODE_MODERN if HAS_MODERNTTK else UI_MODE_RETRO
    return DEFAULT_UI_MODE


def normalize_modern_theme(value: Optional[str]) -> str:
    raw = (value or "").strip().lower()
    if raw in MODERN_THEMES:
        return raw
    return DEFAULT_MODERN_THEME


def pick_modern_code_font() -> str:
    """Return a clean crisp monospace font family for Modern Mode code editors."""
    if os.name == "nt":
        return "Cascadia Code"
    if sys.platform == "darwin":
        return "Menlo"
    return "DejaVu Sans Mono"


def modern_palette_to_studio_theme(palette: Any) -> Dict[str, object]:
    """Build a Studio theme dict derived from a live ModernTtk ``ThemePalette``."""
    is_dark = getattr(palette, "mode", "dark") == "dark"
    code_font = pick_modern_code_font()
    return {
        "border_idle": palette.bg,
        "paper": palette.bg,
        "ink": palette.fg,
        "accent": palette.primary,
        "accent_bright": palette.info if is_dark else palette.primary,
        "panel_bg": palette.surface,
        "panel_fg": palette.fg,
        "editor_bg": palette.input_bg if is_dark else palette.surface,
        "editor_fg": palette.fg,
        "gutter_bg": palette.surface_alt,
        "gutter_fg": palette.fg_muted,
        "input_bg": palette.input_bg,
        "input_fg": palette.input_fg,
        "button_bg": palette.primary,
        "button_fg": palette.role_text("primary"),
        "button_active_bg": getattr(palette, "primary_hover", palette.role_hover("primary") if hasattr(palette, "role_hover") else palette.primary),
        "button_active_fg": palette.role_text("primary"),
        "danger": palette.danger,
        "success": palette.success,
        "warning": palette.warning,
        "cyan": palette.info,
        "purple": "#c084fc" if is_dark else "#7c3aed",
        "comment": palette.fg_muted,
        "font_family": code_font,
        "ui_font_family": palette.font_family,
        "is_dark": is_dark,
        "border": palette.border,
        "surface_alt": palette.surface_alt,
    }


def apply_modern_theme(root: tk.Misc, theme_name: str) -> Dict[str, object]:
    """Activate a ModernTtk theme on ``root`` and return the matching Studio palette dict."""
    norm = normalize_modern_theme(theme_name)
    if mtk is not None:
        mtk.set_theme(norm, root=root)
        return modern_palette_to_studio_theme(mtk.ThemeManager.instance().palette)
    return {}


# ---------------------------------------------------------------------------
# ModernTtk Widget Subclasses with Full C64 Studio Compatibility
# ---------------------------------------------------------------------------

if HAS_MODERNTTK:

    class StudioButton(mtk.Button):
        """ModernTtk rounded/pill button that absorbs legacy retro Tk configure kwargs safely."""

        def __init__(self, *args, min_width: Optional[int] = None, **kwargs) -> None:
            self._min_px_width: Optional[int] = int(min_width) if min_width is not None else None
            super().__init__(*args, **kwargs)

        def _compute_width(self, raw_width: Optional[int]) -> int:
            w = super()._compute_width(raw_width)
            if self._min_px_width is not None:
                return max(w, self._min_px_width)
            return w

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            if "min_width" in kwargs:
                mw = kwargs.pop("min_width")
                self._min_px_width = int(mw) if mw is not None else None
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioBadge(mtk.Badge):
        """ModernTtk semantic pill badge supporting `.cget('text')`, `.configure(text=...)`, and jitter-free `min_width`."""

        def __init__(self, *args, min_width: Optional[int] = None, **kwargs) -> None:
            self._min_px_width: Optional[int] = int(min_width) if min_width is not None else None
            super().__init__(*args, **kwargs)
            if self._min_px_width is not None:
                cur_w = int(self["width"])
                if cur_w < self._min_px_width:
                    tk.Canvas.configure(self, width=self._min_px_width)
                    self._last_draw_sig = None
                    self._redraw()

        def set_text(self, text: str, bootstyle: Optional[str] = None) -> None:
            new_role = bootstyle.split("-")[0] if bootstyle else self._role
            if text == self._text and new_role == self._role:
                return
            self._text = text
            self._role = new_role
            needed = self._font.measure(text) + self._padx * 2
            if self._min_px_width is not None:
                # Never shrink below min_width; only grow in 24px steps to prevent horizontal jitter
                cur_w = max(self._min_px_width, int(self["width"]))
                target_w = cur_w if needed <= cur_w else (((needed + 23) // 24) * 24)
            else:
                target_w = needed
            if int(self["width"]) != target_w:
                tk.Canvas.configure(self, width=target_w)
            self._last_draw_sig = None
            self._redraw()

        def cget(self, key: str):  # type: ignore[override]
            if key == "text":
                return self._text
            return super().cget(key)

        def __getitem__(self, key: str):
            return self.cget(key)

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            new_text = kwargs.pop("text", None)
            new_style = kwargs.pop("bootstyle", None)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if new_text is not None:
                self.set_text(str(new_text), bootstyle=new_style)
            elif new_style is not None:
                self.set_text(self._text, bootstyle=new_style)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioSwitch(mtk.Switch):
        """ModernTtk animated pill toggle switch with `.invoke()` and safe legacy kwargs."""

        def invoke(self) -> None:
            self.toggle()

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioCheckbox(mtk.Checkbox):
        """ModernTtk animated rounded checkbox with `.invoke()` and safe legacy kwargs."""

        def invoke(self) -> None:
            self.toggle()

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioRadioButton(mtk.RadioButton):
        """ModernTtk animated rounded radio button with `.invoke()` and safe legacy kwargs."""

        def invoke(self) -> None:
            self.select()

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class _ComboboxMenuProxy:
        """
        Emulates `tk.OptionMenu["menu"]` on top of `ModernCombobox` so callers and tests
        using `menu.delete(0, "end")`, `menu.add_command(label=..., command=...)`,
        `menu.index("end")`, and `menu.entrycget(i, "label")` drive the ModernCombobox seamlessly.
        """

        def __init__(self, combo: "StudioCombobox"):
            self._combo = combo
            self._labels: List[str] = list(combo._values)
            self._commands: Dict[str, Callable[[], None]] = {}

        def delete(self, first: Any, last: Any = None) -> None:
            self._labels.clear()
            self._commands.clear()
            self._combo.set_values([])

        def add_command(self, *, label: str = "", command: Optional[Callable[[], None]] = None, **_kw: Any) -> None:
            lbl = str(label)
            self._labels.append(lbl)
            if command is not None:
                self._commands[lbl] = command
            self._combo.set_values(self._labels)

        def index(self, idx: Any) -> Optional[int]:
            if idx == "end":
                return (len(self._labels) - 1) if self._labels else None
            return int(idx)

        def entrycget(self, idx: int, option: str) -> Any:
            if option == "label" and 0 <= idx < len(self._labels):
                return self._labels[idx]
            return ""

        def invoke_label(self, label: str) -> None:
            cb = self._commands.get(label)
            if cb is not None:
                cb()

    class StudioCombobox(mtk.Combobox):
        """ModernTtk rounded dropdown selector with OptionMenu `["menu"]` compatibility."""

        def __init__(
            self,
            master: Optional[tk.Misc] = None,
            values: Sequence[str] = (),
            textvariable: Optional[tk.StringVar] = None,
            command: Optional[Callable[[str], None]] = None,
            width: int = 180,
            height: int = 32,
            bootstyle: str = "primary",
            **kwargs,
        ) -> None:
            self._external_command = command
            self._menu_proxy: Optional[_ComboboxMenuProxy] = None
            super().__init__(
                master,
                values=list(values),
                textvariable=textvariable,
                command=self._on_pick,
                width=width,
                height=height,
                bootstyle=bootstyle,
                state="readonly",
                **kwargs,
            )
            self._menu_proxy = _ComboboxMenuProxy(self)

        def _on_pick(self, val: str) -> None:
            if self._menu_proxy is not None:
                self._menu_proxy.invoke_label(val)
            if self._external_command is not None:
                self._external_command(val)

        def cget(self, key: str):  # type: ignore[override]
            if key == "menu":
                return self._menu_proxy
            return super().cget(key)

        def __getitem__(self, key: str):
            if key == "menu":
                return self._menu_proxy
            return super().__getitem__(key)

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    def _attach_external_var_sync(widget: Any, ext_var: Optional[tk.StringVar]) -> None:
        """Bidirectionally sync an external StringVar with a ModernEntry without leaking placeholders."""
        if ext_var is None:
            return
        widget._ext_var = ext_var
        widget._syncing_ext = False
        init_val = ext_var.get()
        if init_val:
            widget.set(init_val)

        def _from_inner(*_a: Any) -> None:
            if widget._syncing_ext:
                return
            widget._syncing_ext = True
            try:
                val = "" if getattr(widget, "_showing_placeholder", False) else widget._var.get()
                if ext_var.get() != val:
                    ext_var.set(val)
            finally:
                widget._syncing_ext = False

        def _from_ext(*_a: Any) -> None:
            if widget._syncing_ext:
                return
            widget._syncing_ext = True
            try:
                val = ext_var.get()
                if widget.get() != val:
                    widget.set(val)
            finally:
                widget._syncing_ext = False

        widget._var.trace_add("write", _from_inner)
        trace_id = ext_var.trace_add("write", _from_ext)

        def _cleanup(e: tk.Event) -> None:
            if e.widget is widget:
                try:
                    ext_var.trace_remove("write", trace_id)
                except tk.TclError:
                    pass

        widget.bind("<Destroy>", _cleanup, add="+")

    class StudioEntry(mtk.Entry):
        """ModernTtk rounded entry forwarding `<Return>`/`<KeyRelease>`, focus helpers, and safe StringVar sync."""

        def __init__(self, master: Optional[tk.Misc] = None, *, textvariable: Optional[tk.StringVar] = None, **kwargs) -> None:
            super().__init__(master, **kwargs)
            _attach_external_var_sync(self, textvariable)

        def bind(self, sequence=None, func=None, add=None):  # type: ignore[override]
            if sequence in ("<Return>", "<KeyRelease>", "<Key>", "<Control-a>"):
                return self._entry.bind(sequence, func, add=add)
            return super().bind(sequence, func, add=add)

        def focus_set(self) -> None:
            self._entry.focus_set()

        def selection_range(self, start, end) -> None:
            self._entry.selection_range(start, end)

        def icursor(self, idx) -> None:
            self._entry.icursor(idx)

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioPasswordEntry(mtk.PasswordEntry):
        """ModernTtk rounded password input with eye-toggle visibility and placeholder-safe StringVar sync."""

        def __init__(self, master: Optional[tk.Misc] = None, *, textvariable: Optional[tk.StringVar] = None, **kwargs) -> None:
            super().__init__(master, **kwargs)
            _attach_external_var_sync(self, textvariable)

        def bind(self, sequence=None, func=None, add=None):  # type: ignore[override]
            if sequence in ("<Return>", "<KeyRelease>", "<Key>", "<Control-a>"):
                return self._entry.bind(sequence, func, add=add)
            return super().bind(sequence, func, add=add)

        def focus_set(self) -> None:
            self._entry.focus_set()

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioSearchBar(mtk.SearchBar):
        """ModernTtk SearchBar synced to an external StringVar and forwarding `<Return>`."""

        def __init__(
            self,
            master: Optional[tk.Misc] = None,
            textvariable: Optional[tk.StringVar] = None,
            placeholder: str = "Search...",
            width: int = 200,
            height: int = 32,
            on_search: Optional[Callable[[str], None]] = None,
            **kwargs,
        ) -> None:
            super().__init__(
                master,
                placeholder=placeholder,
                width=width,
                height=height,
                on_search=on_search,
                **kwargs,
            )
            self._ext_var = textvariable
            if textvariable is not None:
                self._syncing = False

                def _from_inner(*_a):
                    if self._syncing:
                        return
                    self._syncing = True
                    try:
                        val = "" if self._showing_placeholder else self._var.get()
                        if textvariable.get() != val:
                            textvariable.set(val)
                    finally:
                        self._syncing = False

                def _from_ext(*_a):
                    if self._syncing:
                        return
                    self._syncing = True
                    try:
                        val = textvariable.get()
                        if self.get() != val:
                            self.set(val)
                    finally:
                        self._syncing = False

                self._var.trace_add("write", _from_inner)
                self._ext_trace = textvariable.trace_add("write", _from_ext)
                self.bind("<Destroy>", self._cleanup_ext_trace, add="+")

        def _cleanup_ext_trace(self, e: tk.Event) -> None:
            if e.widget is self and self._ext_var is not None and getattr(self, "_ext_trace", None):
                try:
                    self._ext_var.trace_remove("write", self._ext_trace)
                except tk.TclError:
                    pass

        def bind(self, sequence=None, func=None, add=None):  # type: ignore[override]
            if sequence in ("<Return>", "<KeyRelease>", "<Key>"):
                return self._entry.bind(sequence, func, add=add)
            return super().bind(sequence, func, add=add)

        def focus_set(self) -> None:
            self._entry.focus_set()

        def selection_range(self, start, end) -> None:
            self._entry.selection_range(start, end)

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioScrollbar(mtk.Scrollbar):
        """ModernTtk rounded pill scrollbar supporting post-construction `.config(command=...)`."""

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            if "command" in kwargs:
                self._command = kwargs.pop("command")
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioSegmentedButton(mtk.SegmentedButton):
        """ModernTtk pill segmented switcher supporting safe legacy configure absorption."""

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

    class StudioMenuButton(mtk.MenuButton):
        """Sleek borderless-when-idle Fluent top-menu bar trigger with attached floating `mtk.Menu`."""

        def __init__(
            self,
            master: Optional[tk.Misc] = None,
            text: str = "File",
            menu: Optional[Any] = None,
            bootstyle: str = "secondary-outline",
            width: Optional[int] = None,
            height: int = 30,
            **kwargs,
        ) -> None:
            p = mtk.ThemeManager.instance().palette
            f = mtk.widgets.buttons.get_cached_font(p.font_family, p.font_size, weight="normal", root=master)
            calc_w = width if width is not None else max(62, f.measure(text) + 34)
            super().__init__(
                master,
                text=text,
                menu=menu,
                bootstyle=bootstyle,
                width=calc_w,
                height=height,
                **kwargs,
            )

        def invoke(self) -> None:
            if self._state != "disabled" and self._menu is not None:
                self._menu.show_under(self, on_close=lambda: self._redraw() if self.winfo_exists() else None)
                self._redraw()

        def configure(self, cnf=None, **kwargs):  # type: ignore[override]
            if cnf:
                if isinstance(cnf, str):
                    return self.cget(cnf)
                kwargs.update(cnf)
            for k in list(kwargs.keys()):
                if k in _IGNORED_TK_KWARGS:
                    kwargs.pop(k, None)
            if kwargs:
                super().configure(**kwargs)

        config = configure

        def _redraw(self) -> None:
            if not self.winfo_exists():
                return
            p = self.palette
            parent_bg = self._resolve_parent_bg()
            tk.Canvas.configure(self, bg=parent_bg)
            self.delete("all")

            w = max(self.winfo_width(), int(self["width"]))
            h = max(self.winfo_height(), int(self["height"]))
            r = p.radius_sm

            is_open = bool(self._menu and getattr(self._menu, "is_open", False))
            if is_open or self._is_hovered:
                fill_col = p.role_subtle_bg("primary") if is_open else p.surface_hover
                border_col = p.primary if is_open else p.border
                bw = 1
                fg_col = p.primary if is_open else p.fg
                self._bg_img = mtk.utils.create_rounded_rect_image(
                    w, h, r, fill_hex=fill_col, border_hex=border_col, border_width=bw, bg_hex=parent_bg
                )
                self.create_image(0, 0, image=self._bg_img, anchor="nw")
            else:
                fg_col = p.fg

            self.create_text(
                10,
                h // 2,
                text=self._text,
                fill=p.fg_subtle if self._state == "disabled" else fg_col,
                font=self._font,
                anchor="w",
            )
            chev_name = "chevron_up" if is_open else "chevron_down"
            chev_col = p.primary if is_open else (p.fg if self._is_hovered else p.fg_muted)
            self._chev_img = mtk.icons.create_icon_image(chev_name, size=12, color=chev_col)
            self.create_image(w - 11, h // 2, image=self._chev_img, anchor="center")

    class StudioCloseButton(tk.Canvas):
        """Pixel-exact circular ModernTtk close (`×`) icon button aligned to tab pill height."""

        def __init__(
            self,
            master: Optional[tk.Misc] = None,
            command: Optional[Callable[[], None]] = None,
            size: int = 26,
            surface_role: str = "surface_alt",
            **kwargs,
        ) -> None:
            self._command = command
            self._size = int(size)
            self._surface_role = surface_role
            self._hovered = False
            self._bg_img: Any = None
            self._icon_img: Any = None
            p = mtk.ThemeManager.instance().palette
            bg_hex = getattr(p, surface_role, p.surface_alt)
            super().__init__(
                master,
                width=self._size,
                height=self._size,
                bg=bg_hex,
                bd=0,
                highlightthickness=0,
                cursor="hand2",
                **kwargs,
            )
            self.bind("<Enter>", self._on_enter)
            self.bind("<Leave>", self._on_leave)
            self.bind("<ButtonRelease-1>", self._on_click)
            self._redraw()

        def _on_enter(self, _e: tk.Event) -> None:
            self._hovered = True
            self._redraw()

        def _on_leave(self, _e: tk.Event) -> None:
            self._hovered = False
            self._redraw()

        def _on_click(self, e: tk.Event) -> None:
            if 0 <= e.x <= self._size and 0 <= e.y <= self._size:
                self.invoke()

        def invoke(self) -> None:
            if self._command is not None:
                self._command()

        def cget(self, key: str):  # type: ignore[override]
            if key == "text":
                return "×"
            return super().cget(key)

        def __getitem__(self, key: str):
            return self.cget(key)

        def _redraw(self) -> None:
            if not self.winfo_exists():
                return
            p = mtk.ThemeManager.instance().palette
            bg_hex = getattr(p, self._surface_role, p.surface_alt)
            tk.Canvas.configure(self, bg=bg_hex)
            self.delete("all")
            s = self._size
            if self._hovered:
                pad = 2
                d = s - pad * 2
                self._bg_img = mtk.utils.create_rounded_rect_image(
                    d,
                    d,
                    d // 2,
                    fill_hex=p.role_subtle_bg("danger"),
                    border_hex=p.danger,
                    border_width=1,
                    bg_hex=bg_hex,
                )
                self.create_image(pad, pad, image=self._bg_img, anchor="nw")
                icon_col = p.danger
            else:
                icon_col = p.fg_muted
            self._icon_img = mtk.icons.create_icon_image("close", size=11, color=icon_col)
            self.create_image(s // 2, s // 2, image=self._icon_img, anchor="center")
else:
    class StudioButton(tk.Button):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("bootstyle", "icon", "height", "min_width", "radius", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioBadge(tk.Label):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("bootstyle", "height", "min_width", "radius", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioSwitch(tk.Checkbutton):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("bootstyle", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioCheckbox(tk.Checkbutton):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("bootstyle", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioRadioButton(tk.Radiobutton):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("bootstyle", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioCombobox(tk.Entry):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("values", "bootstyle", "height", "on_select", "command", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioEntry(tk.Entry):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("placeholder", "bootstyle", "height", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioPasswordEntry(tk.Entry):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("placeholder", "bootstyle", "height", "surface_role"):
                kwargs.pop(k, None)
            kwargs.setdefault("show", "*")
            super().__init__(master, **kwargs)

    class StudioSearchBar(tk.Entry):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("placeholder", "bootstyle", "height", "on_search", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioScrollbar(tk.Scrollbar):  # type: ignore[no-redef]
        pass

    class StudioSegmentedButton(tk.Frame):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            self._values = list(kwargs.pop("values", ()))
            self._val = kwargs.pop("default", self._values[0] if self._values else "")
            self._cmd = kwargs.pop("command", None)
            for k in ("pill", "bootstyle", "height", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

        def get(self) -> str:
            return str(self._val)

        def set(self, val: str, notify: bool = True) -> None:
            self._val = val
            if notify and self._cmd:
                self._cmd(val)

    class StudioMenuButton(tk.Menubutton):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("bootstyle", "icon", "height", "surface_role"):
                kwargs.pop(k, None)
            super().__init__(master, **kwargs)

    class StudioCloseButton(tk.Button):  # type: ignore[no-redef]
        def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
            for k in ("size", "surface_role"):
                kwargs.pop(k, None)
            kwargs.setdefault("text", "×")
            super().__init__(master, **kwargs)


_KEEP_UPPER_TOKENS = frozenset(
    {
        "C64", "C64U", "PRG", "TAP", "D64", "CRT", "SID", "ASM", "PY", "C", "FTP",
        "DMA", "CPU", "ZIP", "AGY", "CLAUDE", "CLI", "AI", "LAN", "SD", "SIM",
        "MFU", "1MHZ", "6510", "6502", "RAM", "OSCAR64", "BUILD.PY", "HYPER.TAP",
        "HYPERLOAD", ".C", ".PY", ".ASM", ".SID", ".TAP", ".D64", ".CRT", "ISO",
        "BAS", "BASIC", "PBASIC", ".BAS", ".PBAS", "V2", "PETSCII", "IDE", "GITHUB", "GIT",
    }
)


def parse_menu_label_and_shortcut(raw_text: str) -> Tuple[str, str]:
    """Convert a padded retro menu label like ``'EXPORT .CRT  [⇧F7]'`` into ``('Export .CRT', 'Shift+F7')``."""
    import re

    txt = raw_text.strip()
    accel = ""
    m = re.search(r"\[([^\]]+)\]\s*$", txt)
    if m:
        raw_acc = m.group(1).strip()
        txt = txt[: m.start()].strip()
        accel = (
            raw_acc.replace("⇧", "Shift+")
            .replace("^", "Ctrl+")
            .replace("++", "+")
        )
    txt = txt.lstrip("▶").strip()
    words: List[str] = []
    for tok in txt.split():
        bare = tok.strip("().,:/")
        if bare.upper() in _KEEP_UPPER_TOKENS:
            if bare.upper() == "1MHZ":
                words.append(tok.replace(bare, "1 MHz"))
            elif bare.upper() == "BUILD.PY":
                words.append(tok.replace(bare, "build.py"))
            else:
                words.append(tok.upper())
        elif tok in ("→", "&", "/", "+", "-"):
            words.append(tok)
        elif "/" in tok:
            subparts = [
                part.upper() if part.strip("().,:").upper() in _KEEP_UPPER_TOKENS else part.capitalize()
                for part in tok.split("/")
            ]
            words.append("/".join(subparts))
        else:
            words.append(tok.capitalize())
    return " ".join(words), accel


MENU_ITEM_ICONS: Dict[str, str] = {
    "btn-open": "folder",
    "btn-new-file": "plus",
    "btn-new-c": "code",
    "btn-new-py": "code",
    "btn-new-asm": "code",
    "btn-new-basic": "code",
    "btn-new-sid": "music",
    "btn-save": "save",
    "btn-save-all": "save",
    "btn-github-sync": "upload",
    "btn-close-tab": "file",
    "btn-export-tap": "download",
    "btn-export-hyperload": "zap",
    "btn-export-d64": "download",
    "btn-export-crt": "download",
    "quick-btn-run": "play",
    "btn-build": "wrench",
    "btn-build-options": "sliders",
    "btn-build-tap": "download",
    "btn-build-hypertap": "zap",
    "btn-build-d64": "download",
    "btn-build-crt": "download",
    "btn-build-all": "layers",
    "btn-package-release": "upload",
    "btn-compile-sid": "music",
    "btn-py-to-asm-menu": "code",
    "btn-pbasic-convert": "code",
    "btn-basic-renumber": "sliders",
    "btn-ide-debugger": "bug",
    "btn-branch-viewer": "layers",
    "btn-asm-advisor": "zap",
    "btn-load-prg": "upload",
    "btn-validation-rep": "check",
    "btn-refresh": "refresh",
    "btn-send-c64u": "play",
    "btn-ftp-deploy": "upload",
    "btn-ftp-server": "upload",
    "btn-play-sid": "music",
    "quick-btn-reset": "refresh",
    "btn-pause-cpu": "cpu",
    "btn-resume-cpu": "play",
    "btn-screen-dump": "monitor",
    "btn-c64u-reboot": "zap",
    "btn-gd-game": "rocket",
    "btn-gd-made-for-u": "sparkles",
    "btn-gd-ai-gen": "sparkles",
    "btn-sprite-studio": "layers",
    "btn-find-sprites": "search",
    "btn-gd-sprites": "layers",
    "btn-gd-tileset": "layers",
    "btn-gd-isotiles": "layers",
    "btn-gd-koala": "monitor",
    "btn-gd-song": "music",
    "btn-gd-levels": "sliders",
    "btn-gd-build": "wrench",
    "btn-gd-c64sim": "monitor",
    "btn-gd-check": "check",
    "btn-gd-check-1mhz": "check",
    "btn-gd-sim": "music",
    "btn-presets": "sparkles",
    "btn-user-manual": "book_text",
    "btn-check-updates": "cloud_download",
    "btn-help": "info",
    "btn-settings": "settings",
    "btn-agy-setup": "settings",
    "btn-agy-prompt": "bot",
    "btn-kickass-ver": "refresh",
    "btn-quit": "zap",
}

MENU_SEPARATORS_BEFORE = frozenset(
    {
        "btn-save",
        "btn-export-tap",
        "btn-build-options",
        "btn-compile-sid",
        "btn-play-sid",
        "btn-screen-dump",
        "btn-gd-sprites",
        "btn-gd-c64sim",
        "btn-settings",
        "btn-kickass-ver",
    }
)


class NotebookTabHandle:
    """
    Lightweight proxy stored in `app.tab_buttons[tab_id]` when using `mtk.Notebook(variant="pills")`.
    Allows existing code and tests to read/update tab text (`cget("text")`, `configure(text=...)`)
    and click tabs (`invoke()`).
    """

    def __init__(self, notebook: Any, frame: tk.Widget, tab_id: str, on_invoke: Callable[[str], None]):
        self._notebook = notebook
        self._frame = frame
        self._tab_id = tab_id
        self._on_invoke = on_invoke

    def cget(self, key: str) -> Any:
        if key == "text":
            return str(self._notebook.tab(self._frame, "text"))
        return ""

    def __getitem__(self, key: str) -> Any:
        return self.cget(key)

    def configure(self, cnf=None, **kwargs) -> None:
        if isinstance(cnf, dict):
            kwargs.update(cnf)
        if "text" in kwargs:
            self._notebook.tab(self._frame, text=str(kwargs["text"]))
        if "badge" in kwargs:
            self._notebook.tab(self._frame, badge=kwargs["badge"])

    config = configure

    def invoke(self) -> None:
        self._on_invoke(self._tab_id)

    def winfo_exists(self) -> int:
        return int(self._notebook.winfo_exists())


class SegmentItemHandle:
    """
    Lightweight proxy stored in `app.lang_buttons[code]` / `app.btn_lang_sid` when the
    top language selector is rendered as a `ModernSegmentedButton(pill=True)`.
    """

    def __init__(self, seg: Any, label: str, on_invoke: Callable[[], None]):
        self._seg = seg
        self._label = label
        self._on_invoke = on_invoke

    def cget(self, key: str) -> Any:
        if key == "text":
            return self._label
        return ""

    def configure(self, *_args, **_kwargs) -> None:
        pass

    config = configure

    def invoke(self) -> None:
        self._seg.set(self._label, notify=False)
        self._on_invoke()

    def winfo_exists(self) -> int:
        return int(self._seg.winfo_exists())


class _RetroChoiceProxy:
    """Thin `.set(val, notify=True)` / `.get()` proxy for Retro C64 Settings controls."""

    def __init__(
        self,
        var: tk.StringVar,
        command: Optional[Callable[[str], None]] = None,
        widget: Optional[tk.Widget] = None,
    ) -> None:
        self._var = var
        self._command = command
        self.widget = widget

    def get(self) -> str:
        return self._var.get()

    def set(self, value: str, notify: bool = True) -> None:
        self._var.set(value)
        if notify and self._command is not None:
            self._command(value)


def is_modern_ui(parent: Any) -> bool:
    """Return True when ``parent`` is currently running in Modern Mode with ModernTtk available."""
    return bool(HAS_MODERNTTK and getattr(parent, "ui_mode", UI_MODE_RETRO) == UI_MODE_MODERN)


class ModalStyle:
    """
    Dual-style popup builder that renders either sleek ModernTtk Fluent surfaces
    (when Studio is in Modern Mode) or authentic Commodore 64 CRT styling
    (when Studio is in Retro Mode).
    """

    def __init__(self, parent: Any, retro_theme: Dict[str, Any]) -> None:
        self.parent = parent
        self.retro_theme = retro_theme
        self.is_modern = is_modern_ui(parent)
        self.palette = mtk.ThemeManager.instance().palette if self.is_modern else None
        self.retro_font = str(retro_theme.get("font_family", "Courier New"))
        self.code_font = pick_modern_code_font() if self.is_modern else self.retro_font
        self.ui_font = (
            getattr(self.palette, "font_family", default_ui_font())
            if self.is_modern and self.palette is not None
            else self.retro_font
        )

    @property
    def bg(self) -> str:
        if self.is_modern and self.palette is not None:
            return self.palette.bg
        return str(self.retro_theme["paper"])

    @property
    def surface(self) -> str:
        if self.is_modern and self.palette is not None:
            return self.palette.surface
        return str(self.retro_theme["panel_bg"])

    @property
    def surface_alt(self) -> str:
        if self.is_modern and self.palette is not None:
            return self.palette.surface_alt
        return str(self.retro_theme["editor_bg"])

    def role_fg(self, role: str) -> str:
        if self.is_modern and self.palette is not None:
            p = self.palette
            return {
                "primary": p.primary,
                "accent": p.primary,
                "accent_bright": p.fg,
                "success": p.success,
                "warning": p.warning,
                "danger": p.danger,
                "info": p.info,
                "cyan": p.info,
                "muted": p.fg_muted,
                "ink": p.fg,
            }.get(role, p.fg)
        t = self.retro_theme
        return str(t.get(role, t.get("ink", "#FFFFFF")))

    def configure_window(
        self,
        dlg: tk.Toplevel,
        *,
        title: str,
        geometry: str,
        retro_border_key: str = "border_idle",
        minsize: Optional[Tuple[int, int]] = None,
        transient: bool = True,
    ) -> None:
        if hasattr(self.parent, "_apply_application_icon"):
            self.parent._apply_application_icon(dlg)
        dlg.title(title)
        dlg.geometry(geometry)
        if minsize:
            dlg.minsize(minsize[0], minsize[1])
        if transient:
            dlg.transient(self.parent.root)
        if self.is_modern and self.palette is not None:
            dlg.configure(bg=self.palette.bg, highlightthickness=0)
        else:
            t = self.retro_theme
            dlg.configure(
                bg=str(t["paper"]),
                highlightthickness=6,
                highlightbackground=str(t.get(retro_border_key, t["border_idle"])),
            )

    def header(
        self,
        master: tk.Misc,
        *,
        modern_title: str,
        retro_title: str,
        badge: Optional[str] = None,
        badge_style: str = "primary-subtle",
        retro_fg_key: str = "accent",
        retro_size: int = 10,
    ) -> tk.Widget:
        """Create and pack the modal title header, returning the primary title label."""
        if self.is_modern and self.palette is not None:
            hdr = mtk.Frame(master, surface_role="bg")
            hdr.pack(fill=tk.X, padx=18, pady=(16, 10))
            lbl = mtk.Label(
                hdr,
                text=modern_title,
                surface_role="bg",
                bold=True,
                font_size_delta=3,
            )
            lbl.pack(side=tk.LEFT)
            if badge:
                StudioBadge(hdr, text=badge, bootstyle=badge_style).pack(side=tk.RIGHT)
            return lbl
        t = self.retro_theme
        lbl = tk.Label(
            master,
            text=retro_title,
            font=(self.retro_font, retro_size, "bold"),
            bg=str(t["panel_bg"]),
            fg=str(t.get(retro_fg_key, t["accent"])),
            pady=8,
        )
        lbl.pack(fill=tk.X, padx=14, pady=(14, 8))
        return lbl

    def frame(
        self,
        master: tk.Misc,
        *,
        surface: str = "bg",
        padx: int = 0,
        pady: int = 0,
    ) -> tk.Widget:
        if self.is_modern:
            return mtk.Frame(master, surface_role=surface, padx=padx, pady=pady)
        t = self.retro_theme
        bg_map = {
            "bg": str(t["paper"]),
            "surface": str(t["panel_bg"]),
            "surface_alt": str(t["editor_bg"]),
        }
        return tk.Frame(master, bg=bg_map.get(surface, str(t["paper"])), padx=padx, pady=pady)

    def card(
        self,
        master: tk.Misc,
        *,
        title: Optional[str] = None,
        subtitle: Optional[str] = None,
        padding: int = 12,
        retro_pad: Tuple[int, int] = (12, 8),
    ) -> Tuple[tk.Widget, tk.Widget]:
        """Create a section card and return ``(outer_widget, body_frame)``."""
        if self.is_modern:
            c = mtk.Card(master, title=title, subtitle=subtitle, padding=padding)
            return c, c.body
        t = self.retro_theme
        c = tk.Frame(
            master,
            bg=str(t["panel_bg"]),
            padx=retro_pad[0],
            pady=retro_pad[1],
            highlightthickness=1,
            highlightbackground=str(t["accent"]),
        )
        if title:
            tk.Label(
                c,
                text=title.upper(),
                font=(self.retro_font, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["accent_bright"]),
                anchor="w",
            ).pack(fill=tk.X, pady=(0, 6))
        return c, c

    def label(
        self,
        master: tk.Misc,
        text: str,
        *,
        surface: str = "bg",
        bold: bool = False,
        muted: bool = False,
        bootstyle: Optional[str] = None,
        retro_fg_key: str = "ink",
        retro_size: int = 8,
        font_size_delta: int = 0,
        justify: str = tk.LEFT,
        anchor: str = "w",
        padx: int = 0,
        pady: int = 0,
        wraplength: int = 0,
    ) -> tk.Label:
        if self.is_modern:
            kw: Dict[str, Any] = {
                "text": text,
                "surface_role": surface,
                "bold": bold,
                "muted": muted,
                "font_size_delta": font_size_delta,
                "justify": justify,
                "anchor": anchor,
            }
            if bootstyle:
                kw["bootstyle"] = bootstyle
            if padx:
                kw["padx"] = padx
            if pady:
                kw["pady"] = pady
            if wraplength:
                kw["wraplength"] = wraplength
            return mtk.Label(master, **kw)
        t = self.retro_theme
        bg_map = {
            "bg": str(t["paper"]),
            "surface": str(t["panel_bg"]),
            "surface_alt": str(t["editor_bg"]),
        }
        kw_r: Dict[str, Any] = {
            "text": text,
            "font": (self.retro_font, retro_size, "bold"),
            "bg": bg_map.get(surface, str(t["paper"])),
            "fg": str(t.get(retro_fg_key, t["ink"])),
            "justify": justify,
            "anchor": anchor,
        }
        if padx:
            kw_r["padx"] = padx
        if pady:
            kw_r["pady"] = pady
        if wraplength:
            kw_r["wraplength"] = wraplength
        return tk.Label(master, **kw_r)

    def button(
        self,
        master: tk.Misc,
        *,
        text: str,
        command: Callable[..., Any],
        modern_text: Optional[str] = None,
        role: str = "secondary",
        variant: str = "filled",
        pill: bool = True,
        icon: Optional[str] = None,
        height: int = 34,
        width: Optional[int] = None,
        retro_bg_key: Optional[str] = None,
        retro_fg: Optional[str] = None,
        retro_size: int = 9,
        padx: int = 12,
        pady: int = 6,
        anchor: str = "center",
    ) -> Any:
        if self.is_modern:
            style_parts = [role]
            if variant and variant != "filled":
                style_parts.append(variant)
            if pill:
                style_parts.append("pill")
            bstyle = "-".join(style_parts)
            kw: Dict[str, Any] = {
                "text": modern_text if modern_text is not None else text,
                "command": command,
                "bootstyle": bstyle,
                "height": height,
                "padx": max(10, padx),
            }
            if icon:
                kw["icon"] = icon
            if width is not None:
                kw["width"] = width
            return StudioButton(master, **kw)

        t = self.retro_theme
        if retro_bg_key:
            bg = str(t.get(retro_bg_key, t["button_bg"]))
            fg = retro_fg if retro_fg is not None else (
                "#000000" if retro_bg_key in ("success", "accent", "warning")
                else ("#FFFFFF" if retro_bg_key == "danger" else str(t["button_fg"]))
            )
        else:
            role_map = {
                "success": (str(t["success"]), "#000000"),
                "danger": (str(t["danger"]), "#FFFFFF"),
                "warning": (str(t["warning"]), "#000000"),
                "primary": (str(t["button_bg"]), str(t["button_fg"])),
                "info": (str(t["accent"]), "#000000"),
                "secondary": (str(t["panel_bg"]), str(t["panel_fg"])),
            }
            bg, fg = role_map.get(role, (str(t["button_bg"]), str(t["button_fg"])))
            if retro_fg is not None:
                fg = retro_fg
        return tk.Button(
            master,
            text=text,
            command=command,
            font=(self.retro_font, retro_size, "bold"),
            bg=bg,
            fg=fg,
            activebackground=str(t["button_active_bg"]),
            activeforeground=str(t["button_active_fg"]),
            relief=tk.FLAT,
            anchor=anchor,
            padx=padx,
            pady=pady,
            cursor="hand2",
        )

    def set_choice_selected(
        self,
        btn: Any,
        selected: bool,
        *,
        active_role: str = "primary",
        inactive_style: str = "secondary-subtle",
        pill: bool = False,
    ) -> None:
        """Toggle a selectable choice/filter button's active state cleanly in either UI mode."""
        if self.is_modern:
            suffix = "-pill" if pill else ""
            btn.configure(bootstyle=f"{active_role}{suffix}" if selected else f"{inactive_style}{suffix}")
        else:
            t = self.retro_theme
            btn.configure(
                bg=str(t["button_active_bg"]) if selected else str(t["editor_bg"]),
                fg=str(t["button_active_fg"]) if selected else str(t["ink"]),
            )

    def entry(
        self,
        master: tk.Misc,
        *,
        textvariable: tk.StringVar,
        placeholder: str = "",
        width: int = 360,
        height: int = 36,
    ) -> Any:
        if self.is_modern:
            return StudioEntry(
                master,
                textvariable=textvariable,
                placeholder=placeholder,
                width=width,
                height=height,
            )
        t = self.retro_theme
        return tk.Entry(
            master,
            textvariable=textvariable,
            font=(self.retro_font, 9, "bold"),
            bg=str(t["input_bg"]),
            fg=str(t["input_fg"]),
            insertbackground=str(t["input_fg"]),
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=str(t["accent"]),
        )

    def combobox(
        self,
        master: tk.Misc,
        *,
        variable: tk.StringVar,
        values: Sequence[str],
        command: Optional[Callable[[str], None]] = None,
        width: int = 220,
        height: int = 32,
    ) -> Any:
        vals = list(values) or [""]
        if self.is_modern:
            return StudioCombobox(
                master,
                values=vals,
                textvariable=variable,
                command=command,
                width=width,
                height=height,
            )
        t = self.retro_theme
        menu = tk.OptionMenu(master, variable, *vals, command=command)
        menu.config(
            font=(self.retro_font, 8, "bold"),
            bg=str(t["button_bg"]),
            fg=str(t["button_fg"]),
            highlightthickness=1,
            highlightbackground=str(t["accent"]),
            relief=tk.FLAT,
            padx=6,
            pady=3,
        )
        return menu

    def radiobutton(
        self,
        master: tk.Misc,
        *,
        text: str,
        variable: tk.Variable,
        value: Any,
        command: Optional[Callable[[], None]] = None,
        bootstyle: str = "primary",
    ) -> Any:
        if self.is_modern:
            return StudioRadioButton(
                master,
                text=text,
                variable=variable,
                value=value,
                command=command,
                bootstyle=bootstyle,
            )
        t = self.retro_theme
        return tk.Radiobutton(
            master,
            text=text,
            variable=variable,
            value=value,
            command=command,
            font=(self.retro_font, 8, "bold"),
            bg=str(t["panel_bg"]),
            fg=str(t["accent_bright"]),
            selectcolor=str(t["editor_bg"]),
            activebackground=str(t["panel_bg"]),
            activeforeground=str(t["cyan"]),
            indicatoron=True,
            cursor="hand2",
        )

    def scrollbar(self, master: tk.Misc, *, command: Optional[Callable[..., Any]] = None) -> Any:
        if self.is_modern:
            return StudioScrollbar(master, orient="vertical", command=command)
        return tk.Scrollbar(master, command=command)

    def listbox(self, master: tk.Misc, *, font_size: int = 9) -> tk.Listbox:
        if self.is_modern and self.palette is not None:
            p = self.palette
            return tk.Listbox(
                master,
                font=(self.code_font, max(9, font_size)),
                bg=p.input_bg,
                fg=p.fg,
                selectbackground=p.primary,
                selectforeground=p.role_text("primary"),
                relief=tk.FLAT,
                bd=0,
                highlightthickness=1,
                highlightbackground=p.border,
                highlightcolor=p.primary,
                activestyle="none",
            )
        t = self.retro_theme
        return tk.Listbox(
            master,
            font=(self.retro_font, font_size, "bold"),
            bg=str(t["editor_bg"]),
            fg=str(t["ink"]),
            selectbackground=str(t["button_bg"]),
            selectforeground=str(t["button_fg"]),
            relief=tk.FLAT,
            highlightthickness=2,
            highlightbackground=str(t["accent"]),
            activestyle="none",
        )

    def textbox(
        self,
        master: tk.Misc,
        *,
        font_size: int = 9,
        wrap: str = "word",
        yscrollcommand: Optional[Callable[..., Any]] = None,
    ) -> tk.Text:
        if self.is_modern and self.palette is not None:
            p = self.palette
            return tk.Text(
                master,
                font=(self.code_font, max(9, font_size)),
                bg=p.input_bg,
                fg=p.fg,
                insertbackground=p.fg,
                selectbackground=p.primary,
                selectforeground=p.role_text("primary"),
                wrap=wrap,
                bd=0,
                highlightthickness=1,
                highlightbackground=p.border,
                highlightcolor=p.primary,
                padx=12,
                pady=10,
                yscrollcommand=yscrollcommand,
            )
        t = self.retro_theme
        return tk.Text(
            master,
            font=(self.retro_font, font_size, "bold"),
            bg=str(t["editor_bg"]),
            fg=str(t["ink"]),
            wrap=wrap,
            bd=0,
            padx=10,
            pady=8,
            yscrollcommand=yscrollcommand,
        )


class PromptInputModal:
    """Dual-style (ModernTtk or Retro C64) modal text prompt replacing `simpledialog.askstring`."""

    def __init__(
        self,
        title: str,
        prompt: str,
        *,
        initial_value: str = "",
        placeholder: str = "",
        confirm_label: str = "Create",
        badge: Optional[str] = None,
    ) -> None:
        self.title = title
        self.prompt = prompt
        self.initial_value = initial_value
        self.placeholder = placeholder
        self.confirm_label = confirm_label
        self.badge = badge
        self.dlg: Optional[tk.Toplevel] = None
        self.value_var: Optional[tk.StringVar] = None
        self.entry_widget: Any = None
        self.ok_btn: Any = None
        self.cancel_btn: Any = None
        self.result: Optional[str] = None

    def show_tk(
        self,
        parent: Any,
        retro_theme: Dict[str, Any],
        callback: Optional[Callable[[Optional[str]], None]] = None,
        *,
        center_fn: Optional[Callable[[tk.Toplevel], None]] = None,
    ) -> tk.Toplevel:
        ms = ModalStyle(parent, retro_theme)
        dlg = tk.Toplevel(parent.root)
        self.dlg = dlg
        ms.configure_window(
            dlg,
            title=self.title if not ms.is_modern else self.title.title(),
            geometry="560x240",
        )
        ms.header(
            dlg,
            modern_title=self.title.title(),
            retro_title=f"[ {self.title.upper()} ]",
            badge=self.badge,
            badge_style="primary-subtle",
        )
        body = ms.frame(dlg, surface="bg")
        body.pack(fill=tk.BOTH, expand=True, padx=18 if ms.is_modern else 14, pady=(0, 8))

        ms.label(
            body,
            self.prompt if ms.is_modern else self.prompt.upper(),
            surface="bg",
            muted=ms.is_modern,
            retro_fg_key="accent_bright",
            retro_size=8,
        ).pack(fill=tk.X, pady=(0, 8))

        self.value_var = tk.StringVar(master=dlg, value=self.initial_value)
        self.entry_widget = ms.entry(
            body,
            textvariable=self.value_var,
            placeholder=self.placeholder or "Enter name...",
            width=500,
            height=36,
        )
        self.entry_widget.pack(fill=tk.X, ipady=0 if ms.is_modern else 5)

        def _confirm(_event=None) -> None:
            val = (self.value_var.get() if self.value_var else "").strip()
            self.result = val or None
            if dlg.winfo_exists():
                dlg.destroy()
            if callback:
                callback(self.result)

        def _cancel(_event=None) -> None:
            self.result = None
            if dlg.winfo_exists():
                dlg.destroy()
            if callback:
                callback(None)

        btn_row = ms.frame(dlg, surface="bg")
        btn_row.pack(fill=tk.X, padx=18 if ms.is_modern else 14, pady=(6, 14))

        self.ok_btn = ms.button(
            btn_row,
            text=f"▶ {self.confirm_label.upper()} [ENTER]",
            modern_text=self.confirm_label,
            command=_confirm,
            role="primary" if ms.is_modern else "success",
            icon="check",
            height=34,
        )
        self.ok_btn.pack(side=tk.RIGHT, padx=(8, 0))

        self.cancel_btn = ms.button(
            btn_row,
            text="CANCEL [ESC]",
            modern_text="Cancel",
            command=_cancel,
            role="secondary" if ms.is_modern else "danger",
            variant="outline" if ms.is_modern else "filled",
            height=34,
        )
        self.cancel_btn.pack(side=tk.RIGHT)

        self.entry_widget.bind("<Return>", _confirm)
        dlg.bind("<Escape>", _cancel)
        if center_fn:
            center_fn(dlg)
        try:
            dlg.grab_set()
            self.entry_widget.focus_set()
        except tk.TclError:
            pass
        return dlg


# ---------------------------------------------------------------------------
# Dual-Style Settings Modal (Modern Mode <-> Retro Mode Switcher + Preferences)
# ---------------------------------------------------------------------------

class StudioSettingsModal:
    """
    C64U Studio Settings dialog that follows the active UI style:
      - In **Modern Mode**: ModernTtk Cards, Pill Switchers, Switches, Checkboxes & Comboboxes.
      - In **Retro Mode**: Classic Commodore 64 border, PETSCII/C64 pixel font & flat retro controls.
    """

    def __init__(self) -> None:
        self.dlg: Optional[tk.Toplevel] = None
        self.mode_switcher: Any = None
        self.theme_combo: Any = None
        self.dark_light_switch: Any = None
        self.motion_switch: Any = None
        self.c64u_host_var: Optional[tk.StringVar] = None
        self.c64u_port_var: Optional[tk.StringVar] = None
        self.c64u_password_var: Optional[tk.StringVar] = None
        self.c64u_host_entry: Any = None
        self.c64u_port_entry: Any = None
        self.c64u_password_entry: Any = None
        self.c64u_test_btn: Any = None
        self.c64u_test_status_lbl: Any = None
        self.agy_mode_switcher: Any = None
        self.chk_auto_apply: Any = None
        self.chk_live_sync: Any = None
        self.chk_editor_ctx: Any = None
        self.apply_btn: Any = None
        self.close_btn: Any = None

    def show_tk(self, parent: Any) -> tk.Toplevel:
        import threading
        from .client import C64UClient, check_firmware_version

        dlg = tk.Toplevel(parent.root)
        self.dlg = dlg
        if hasattr(parent, "_apply_application_icon"):
            parent._apply_application_icon(dlg)
        dlg.transient(parent.root)
        card_hw_ref: Any = None

        cur_host = str(getattr(getattr(parent, "client", None), "host", None) or "c64u.local")
        cur_port = str(getattr(getattr(parent, "client", None), "port", 80) or 80)
        cur_pw = str(getattr(getattr(parent, "client", None), "password", None) or "")
        self.c64u_host_var = tk.StringVar(master=dlg, value=cur_host)
        self.c64u_port_var = tk.StringVar(master=dlg, value=cur_port)
        self.c64u_password_var = tk.StringVar(master=dlg, value=cur_pw)

        def _parse_c64u_inputs() -> Tuple[str, int, str]:
            raw_host = (self.c64u_host_var.get() if self.c64u_host_var else "").strip()
            for prefix in ("http://", "https://"):
                if raw_host.lower().startswith(prefix):
                    raw_host = raw_host[len(prefix):]
            host_clean = raw_host.split("/", 1)[0].strip() or "c64u.local"
            raw_port = (self.c64u_port_var.get() if self.c64u_port_var else "80").strip()
            try:
                port_clean = int(raw_port)
                if not (1 <= port_clean <= 65535):
                    port_clean = 80
            except ValueError:
                port_clean = 80
            pw_clean = (self.c64u_password_var.get() if self.c64u_password_var else "").strip()
            return host_clean, port_clean, pw_clean

        def _run_c64u_test() -> None:
            host_val, port_val, pw_val = _parse_c64u_inputs()
            if self.c64u_test_btn is not None:
                try:
                    self.c64u_test_btn.configure(state=tk.DISABLED)
                except tk.TclError:
                    pass
            if self.c64u_test_status_lbl is not None:
                try:
                    self.c64u_test_status_lbl.configure(text=f"Testing http://{host_val}:{port_val}...")
                except tk.TclError:
                    pass

            def _worker() -> None:
                try:
                    probe = C64UClient(host=host_val, port=port_val, password=pw_val or None, timeout=3.0)
                    info = probe.get_info()
                    fw = check_firmware_version(info)
                    ver = fw.raw_version or "connected"
                    prod = str(info.get("product") or "C64 Ultimate") if isinstance(info, dict) else "C64 Ultimate"
                    ok = True
                    msg = f"✓ Connected — {prod} (Firmware {ver})"
                    if fw.warning_message:
                        msg += f" — {fw.warning_message}"
                except Exception as exc:
                    ok = False
                    err_txt = str(exc).strip()
                    dup_prefix = f"Failed to connect to C64U at http://{host_val}:{port_val}"
                    if err_txt.startswith(dup_prefix):
                        err_txt = err_txt[len(dup_prefix):].lstrip(": ").strip()
                    if len(err_txt) > 96:
                        err_txt = err_txt[:93].rstrip() + "..."
                    msg = f"✗ Unreachable ({host_val}:{port_val})" + (f": {err_txt}" if err_txt else "")

                def _finish() -> None:
                    if not dlg.winfo_exists():
                        return
                    if self.c64u_test_btn is not None:
                        try:
                            self.c64u_test_btn.configure(state=tk.NORMAL)
                        except tk.TclError:
                            pass
                    if self.c64u_test_status_lbl is not None:
                        try:
                            if is_modern_ui(parent):
                                pal = mtk.ThemeManager.instance().palette
                                self.c64u_test_status_lbl.configure(
                                    text=msg,
                                    fg=pal.success if ok else pal.danger,
                                )
                                if card_hw_ref is not None and hasattr(card_hw_ref, "_sync_card_height"):
                                    dlg.update_idletasks()
                                    card_hw_ref._sync_card_height()
                                    dlg.update_idletasks()
                                    if dlg.winfo_reqheight() + 8 > dlg.winfo_height():
                                        new_h = min(dlg.winfo_reqheight() + 8, max(480, dlg.winfo_screenheight() - 90))
                                        dlg.geometry(f"{max(dlg.winfo_width(), 660)}x{new_h}")
                            else:
                                self.c64u_test_status_lbl.configure(
                                    text=msg,
                                    fg=str(t["success"] if ok else t["danger"]),
                                )
                        except tk.TclError:
                            pass

                if getattr(parent, "_in_mainloop", False):
                    parent.root.after(0, _finish)
                else:
                    _finish()

            if getattr(parent, "_in_mainloop", False):
                threading.Thread(target=_worker, daemon=True).start()
            else:
                _worker()

        if is_modern_ui(parent):
            dlg.title("C64U Studio Settings — Hardware, Interface & Workspace")
            p = mtk.ThemeManager.instance().palette
            dlg.configure(bg=p.bg, highlightthickness=0)
            root_frame = mtk.Frame(dlg, surface_role="bg", padx=16, pady=12)
            root_frame.pack(fill=tk.BOTH, expand=True)

            hdr = mtk.Frame(root_frame, surface_role="bg")
            hdr.pack(fill=tk.X, pady=(0, 8))
            mtk.Label(
                hdr,
                text="Studio Settings",
                surface_role="bg",
                bold=True,
                font_size_delta=3,
            ).pack(side=tk.LEFT)
            self._mode_badge = StudioBadge(
                hdr,
                text="MODERN VIEW" if parent.ui_mode == UI_MODE_MODERN else "RETRO C64 MODE",
                bootstyle="primary-subtle" if parent.ui_mode == UI_MODE_MODERN else "warning-subtle",
            )
            self._mode_badge.pack(side=tk.RIGHT)

            # Card 1: C64 Ultimate Hardware Connection (IP, Port, Password & Live Test)
            card_hw = mtk.Card(
                root_frame,
                title="C64 Ultimate Hardware Connection",
                padding=10,
            )
            card_hw_ref = card_hw
            card_hw.pack(fill=tk.X, pady=(0, 8))

            row_host = mtk.Frame(card_hw.body, surface_role="surface")
            row_host.pack(fill=tk.X, pady=(0, 6))
            mtk.Label(row_host, text="IP Address / Host", surface_role="surface", bold=True).pack(
                side=tk.LEFT, padx=(0, 10)
            )
            self.c64u_port_entry = StudioEntry(
                row_host,
                textvariable=self.c64u_port_var,
                placeholder="80",
                width=70,
                height=30,
            )
            self.c64u_port_entry.pack(side=tk.RIGHT)
            mtk.Label(row_host, text="Port", surface_role="surface", muted=True).pack(
                side=tk.RIGHT, padx=(10, 6)
            )
            self.c64u_host_entry = StudioEntry(
                row_host,
                textvariable=self.c64u_host_var,
                placeholder="192.168.1.64 or c64u.local",
                width=270,
                height=30,
            )
            self.c64u_host_entry.pack(side=tk.RIGHT)

            row_pw = mtk.Frame(card_hw.body, surface_role="surface")
            row_pw.pack(fill=tk.X, pady=(0, 6))
            mtk.Label(row_pw, text="Network Password", surface_role="surface", bold=True).pack(
                side=tk.LEFT, padx=(0, 10)
            )
            self.c64u_test_btn = StudioButton(
                row_pw,
                text="Test Connection",
                icon="refresh",
                bootstyle="info-subtle-pill",
                height=30,
                padx=12,
                command=_run_c64u_test,
            )
            self.c64u_test_btn.pack(side=tk.RIGHT, padx=(8, 0))
            self.c64u_password_entry = StudioPasswordEntry(
                row_pw,
                textvariable=self.c64u_password_var,
                placeholder="Optional (leave blank if none)",
                width=230,
                height=30,
            )
            self.c64u_password_entry.pack(side=tk.RIGHT)

            self.c64u_test_status_lbl = mtk.Label(
                card_hw.body,
                text=f"Target: http://{cur_host}:{cur_port}" + (" (password configured)" if cur_pw else " (no password)"),
                surface_role="surface",
                muted=True,
                anchor="w",
                justify="left",
                wraplength=600,
            )
            self.c64u_test_status_lbl.pack(fill=tk.X)

            # Card 2: Interface Mode (Modern vs Retro) & ModernTtk Theme
            card_ui = mtk.Card(
                root_frame,
                title="Appearance & UI Mode",
                padding=10,
            )
            card_ui.pack(fill=tk.X, pady=(0, 8))

            row_mode = mtk.Frame(card_ui.body, surface_role="surface")
            row_mode.pack(fill=tk.X, pady=(0, 6))
            mtk.Label(row_mode, text="Interface Mode", surface_role="surface", bold=True).pack(side=tk.LEFT)

            initial_mode_lbl = "Modern" if parent.ui_mode == UI_MODE_MODERN else "Retro"
            self._selected_ui_mode = parent.ui_mode

            def _on_mode_pick(val: str) -> None:
                self._selected_ui_mode = UI_MODE_RETRO if val.lower() == "retro" else UI_MODE_MODERN
                self._mode_badge.set_text(
                    "MODERN VIEW" if self._selected_ui_mode == UI_MODE_MODERN else "RETRO C64 MODE",
                    bootstyle="primary" if self._selected_ui_mode == UI_MODE_MODERN else "warning",
                )

            self.mode_switcher = StudioSegmentedButton(
                row_mode,
                values=["Modern", "Retro"],
                default=initial_mode_lbl,
                pill=True,
                bootstyle="primary",
                height=30,
                command=_on_mode_pick,
            )
            self.mode_switcher.pack(side=tk.RIGHT)

            row_theme = mtk.Frame(card_ui.body, surface_role="surface")
            row_theme.pack(fill=tk.X, pady=(0, 6))
            mtk.Label(row_theme, text="Modern Theme Palette", surface_role="surface").pack(side=tk.LEFT)
            self._theme_var = tk.StringVar(master=dlg, value=parent.modern_theme)

            def _on_theme_pick(val: str) -> None:
                if val in MODERN_THEMES:
                    parent.set_modern_theme(val, persist=False)

            self.theme_combo = StudioCombobox(
                row_theme,
                values=list(MODERN_THEMES),
                textvariable=self._theme_var,
                width=200,
                height=30,
                command=_on_theme_pick,
            )
            self.theme_combo.pack(side=tk.RIGHT)

            row_switches = mtk.Frame(card_ui.body, surface_role="surface")
            row_switches.pack(fill=tk.X, pady=(2, 0))

            self._dark_var = tk.BooleanVar(
                master=dlg,
                value=(mtk.ThemeManager.instance().palette.mode == "dark"),
            )

            def _on_dark_toggle() -> None:
                target = "fluent_dark" if self._dark_var.get() else "fluent_light"
                self._theme_var.set(target)
                self.theme_combo.set(target, notify=False)
                parent.set_modern_theme(target, persist=False)

            self.dark_light_switch = StudioSwitch(
                row_switches,
                text="Dark Mode",
                variable=self._dark_var,
                bootstyle="primary",
                command=_on_dark_toggle,
            )
            self.dark_light_switch.pack(side=tk.LEFT, padx=(0, 24))

            self._motion_var = tk.BooleanVar(
                master=dlg,
                value=(mtk.get_motion_mode() != "none"),
            )
            self.motion_switch = StudioSwitch(
                row_switches,
                text="Smooth Animations",
                variable=self._motion_var,
                bootstyle="info",
                command=lambda: mtk.set_motion_mode("smooth" if self._motion_var.get() else "none"),
            )
            self.motion_switch.pack(side=tk.LEFT)

            # Card 3: AI & Editor Defaults
            card_ai = mtk.Card(
                root_frame,
                title="AI & Editor Preferences",
                padding=10,
            )
            card_ai.pack(fill=tk.X, pady=(0, 8))

            row_agy = mtk.Frame(card_ai.body, surface_role="surface")
            row_agy.pack(fill=tk.X, pady=(0, 6))
            mtk.Label(row_agy, text="Default AI Edit Mode", surface_role="surface", bold=True).pack(side=tk.LEFT)
            cur_exec = parent.agy_mode_var.get().strip() if hasattr(parent, "agy_mode_var") else "auto"
            if cur_exec not in ("auto", "accept-edits", "plan"):
                cur_exec = "auto"
            self._selected_agy_mode = cur_exec

            def _on_agy_mode_pick(val: str) -> None:
                self._selected_agy_mode = val

            self.agy_mode_switcher = StudioSegmentedButton(
                row_agy,
                values=["auto", "accept-edits", "plan"],
                default=cur_exec,
                pill=True,
                bootstyle="info",
                height=30,
                command=_on_agy_mode_pick,
            )
            self.agy_mode_switcher.pack(side=tk.RIGHT)

            row_chks = mtk.Frame(card_ai.body, surface_role="surface")
            row_chks.pack(fill=tk.X, pady=(2, 0))
            self.chk_auto_apply = StudioCheckbox(
                row_chks,
                text="Auto-Apply Code",
                variable=parent.agy_auto_apply_var,
                bootstyle="success",
            )
            self.chk_auto_apply.pack(side=tk.LEFT, padx=(0, 16))

            self.chk_live_sync = StudioCheckbox(
                row_chks,
                text="Live CLI Sync",
                variable=parent.agy_watch_cli_var,
                bootstyle="primary",
            )
            self.chk_live_sync.pack(side=tk.LEFT, padx=(0, 16))

            self.chk_editor_ctx = StudioCheckbox(
                row_chks,
                text="Send Editor Context",
                variable=parent.agy_include_ctx_var,
                bootstyle="info",
            )
            self.chk_editor_ctx.pack(side=tk.LEFT)

            # Footer Pill Buttons (packed directly below Card 3 so there is no dead void)
            footer = mtk.Frame(root_frame, surface_role="bg")
            footer.pack(fill=tk.X, pady=(4, 0))

            def _apply_and_close() -> None:
                chosen_host, chosen_port, chosen_pw = _parse_c64u_inputs()
                chosen_theme = normalize_modern_theme(self._theme_var.get())
                chosen_mode = self._selected_ui_mode
                chosen_agy_mode = self._selected_agy_mode
                if hasattr(parent, "agy_mode_var"):
                    parent.agy_mode_var.set(chosen_agy_mode)
                if dlg.winfo_exists():
                    dlg.destroy()
                if hasattr(parent, "set_c64u_connection"):
                    parent.set_c64u_connection(chosen_host, chosen_port, chosen_pw, persist=True, check_now=True)
                parent.set_modern_theme(chosen_theme, persist=True)
                parent.set_ui_mode(chosen_mode, persist=True)

            self.apply_btn = StudioButton(
                footer,
                text="Apply & Save",
                icon="check",
                bootstyle="primary-pill",
                height=34,
                command=_apply_and_close,
            )
            self.apply_btn.pack(side=tk.RIGHT, padx=(8, 0))

            self.close_btn = StudioButton(
                footer,
                text="Cancel",
                bootstyle="secondary-outline-pill",
                height=34,
                command=dlg.destroy,
            )
            self.close_btn.pack(side=tk.RIGHT)

            # Tighten card header spacing and sync exact canvas heights before auto-sizing
            dlg.update_idletasks()
            for card_widget in (card_hw, card_ui, card_ai):
                hdr_f = getattr(card_widget, "_header_frame", None)
                if hdr_f is not None:
                    try:
                        hdr_f.pack_configure(pady=(0, 6))
                    except tk.TclError:
                        pass
            dlg.update_idletasks()
            for card_widget in (card_hw, card_ui, card_ai):
                if hasattr(card_widget, "_sync_card_height"):
                    card_widget._sync_card_height()
        else:
            # Authentic Retro C64 Mode Settings Dialog
            retro_t = getattr(parent, "_retro_theme_dict", None)
            if callable(retro_t):
                t = retro_t()
            else:
                t = {
                    "border_idle": "#6C5EB5",
                    "paper": "#352879",
                    "ink": "#FFFFFF",
                    "accent": "#70A4B2",
                    "accent_bright": "#B8C76F",
                    "panel_bg": "#241B58",
                    "panel_fg": "#A8A0E8",
                    "editor_bg": "#1A1342",
                    "input_bg": "#1A1342",
                    "input_fg": "#FFFFFF",
                    "button_bg": "#50459B",
                    "button_fg": "#FFFFFF",
                    "button_active_bg": "#70A4B2",
                    "button_active_fg": "#000000",
                    "success": "#588D43",
                    "danger": "#9F4E44",
                    "warning": "#B8C76F",
                    "cyan": "#70A4B2",
                    "font_family": "Courier New",
                }
            font_fam = str(t["font_family"])
            dlg.title("C64U STUDIO SETTINGS // HARDWARE, INTERFACE & WORKSPACE")
            dlg.configure(bg=str(t["paper"]), highlightthickness=6, highlightbackground=str(t["border_idle"]))

            tk.Label(
                dlg,
                text="[ C64U STUDIO SETTINGS — HARDWARE, INTERFACE & WORKSPACE ]",
                font=(font_fam, 10, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["accent"]),
                pady=8,
            ).pack(fill=tk.X, padx=14, pady=(12, 8))

            # Card 1: C64 Ultimate Hardware Connection
            card_hw = tk.Frame(
                dlg,
                bg=str(t["panel_bg"]),
                padx=12,
                pady=8,
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
            )
            card_hw.pack(fill=tk.X, padx=14, pady=(0, 8))
            tk.Label(
                card_hw,
                text="1. C64 ULTIMATE HARDWARE CONNECTION:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["accent_bright"]),
                anchor="w",
            ).pack(fill=tk.X, pady=(0, 6))

            row_host = tk.Frame(card_hw, bg=str(t["panel_bg"]))
            row_host.pack(fill=tk.X, pady=(0, 6))
            tk.Label(
                row_host,
                text="IP / HOST:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
            ).pack(side=tk.LEFT, padx=(0, 8))
            self.c64u_host_entry = tk.Entry(
                row_host,
                textvariable=self.c64u_host_var,
                font=(font_fam, 9, "bold"),
                bg=str(t.get("input_bg", t["editor_bg"])),
                fg=str(t.get("input_fg", t["ink"])),
                insertbackground=str(t.get("input_fg", t["ink"])),
                relief=tk.FLAT,
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
                width=26,
            )
            self.c64u_host_entry.pack(side=tk.LEFT, ipady=3, padx=(0, 12))

            tk.Label(
                row_host,
                text="PORT:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
            ).pack(side=tk.LEFT, padx=(0, 6))
            self.c64u_port_entry = tk.Entry(
                row_host,
                textvariable=self.c64u_port_var,
                font=(font_fam, 9, "bold"),
                bg=str(t.get("input_bg", t["editor_bg"])),
                fg=str(t.get("input_fg", t["ink"])),
                insertbackground=str(t.get("input_fg", t["ink"])),
                relief=tk.FLAT,
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
                width=7,
            )
            self.c64u_port_entry.pack(side=tk.LEFT, ipady=3)

            row_pw = tk.Frame(card_hw, bg=str(t["panel_bg"]))
            row_pw.pack(fill=tk.X, pady=(0, 6))
            tk.Label(
                row_pw,
                text="PASSWORD:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
            ).pack(side=tk.LEFT, padx=(0, 8))
            self.c64u_password_entry = tk.Entry(
                row_pw,
                textvariable=self.c64u_password_var,
                show="*",
                font=(font_fam, 9, "bold"),
                bg=str(t.get("input_bg", t["editor_bg"])),
                fg=str(t.get("input_fg", t["ink"])),
                insertbackground=str(t.get("input_fg", t["ink"])),
                relief=tk.FLAT,
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
                width=20,
            )
            self.c64u_password_entry.pack(side=tk.LEFT, ipady=3, padx=(0, 8))

            show_pw_var = tk.BooleanVar(master=dlg, value=False)

            def _toggle_retro_pw() -> None:
                self.c64u_password_entry.configure(show="" if show_pw_var.get() else "*")

            tk.Checkbutton(
                row_pw,
                text="SHOW",
                variable=show_pw_var,
                command=_toggle_retro_pw,
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
                selectcolor=str(t["editor_bg"]),
                activebackground=str(t["panel_bg"]),
                cursor="hand2",
            ).pack(side=tk.LEFT, padx=(0, 10))

            self.c64u_test_btn = tk.Button(
                row_pw,
                text="TEST CONNECTION",
                command=_run_c64u_test,
                font=(font_fam, 8, "bold"),
                bg=str(t["button_bg"]),
                fg=str(t["button_fg"]),
                relief=tk.FLAT,
                padx=10,
                pady=4,
                cursor="hand2",
            )
            self.c64u_test_btn.pack(side=tk.RIGHT)

            self.c64u_test_status_lbl = tk.Label(
                card_hw,
                text=f"TARGET: http://{cur_host}:{cur_port}" + (" (PASSWORD SET)" if cur_pw else " (NO PASSWORD)"),
                font=(font_fam, 8, "bold"),
                bg=str(t["editor_bg"]),
                fg=str(t["cyan"]),
                anchor="w",
                justify="left",
                wraplength=590,
                padx=8,
                pady=4,
            )
            self.c64u_test_status_lbl.pack(fill=tk.X)

            # Card 2: Appearance & UI Mode
            card_ui = tk.Frame(
                dlg,
                bg=str(t["panel_bg"]),
                padx=12,
                pady=8,
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
            )
            card_ui.pack(fill=tk.X, padx=14, pady=(0, 8))
            tk.Label(
                card_ui,
                text="2. APPEARANCE & UI MODE:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["accent_bright"]),
                anchor="w",
            ).pack(fill=tk.X, pady=(0, 6))

            row_mode = tk.Frame(card_ui, bg=str(t["panel_bg"]))
            row_mode.pack(fill=tk.X, pady=(0, 6))
            tk.Label(
                row_mode,
                text="INTERFACE MODE:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
            ).pack(side=tk.LEFT, padx=(0, 10))

            self._selected_ui_mode = parent.ui_mode
            mode_var = tk.StringVar(master=dlg, value="Retro" if parent.ui_mode == UI_MODE_RETRO else "Modern")
            mode_btns: Dict[str, tk.Button] = {}

            def _sync_retro_mode_btns() -> None:
                cur = mode_var.get()
                for lbl, b in mode_btns.items():
                    is_act = lbl.lower() == cur.lower()
                    b.configure(
                        bg=str(t["button_active_bg"]) if is_act else str(t["editor_bg"]),
                        fg=str(t["button_active_fg"]) if is_act else str(t["ink"]),
                    )

            def _on_retro_mode_pick(val: str) -> None:
                self._selected_ui_mode = UI_MODE_RETRO if val.lower() == "retro" else UI_MODE_MODERN
                mode_var.set("Retro" if self._selected_ui_mode == UI_MODE_RETRO else "Modern")
                _sync_retro_mode_btns()

            for lbl in ("Modern", "Retro"):
                rb = tk.Button(
                    row_mode,
                    text=f"[ {lbl.upper()} ]",
                    command=lambda v=lbl: _on_retro_mode_pick(v),
                    font=(font_fam, 8, "bold"),
                    relief=tk.FLAT,
                    padx=10,
                    pady=4,
                    cursor="hand2",
                )
                rb.pack(side=tk.LEFT, padx=(0, 6))
                mode_btns[lbl] = rb
            _sync_retro_mode_btns()
            self.mode_switcher = _RetroChoiceProxy(mode_var, _on_retro_mode_pick, row_mode)

            row_theme = tk.Frame(card_ui, bg=str(t["panel_bg"]))
            row_theme.pack(fill=tk.X, pady=(0, 6))
            tk.Label(
                row_theme,
                text="MODERN PALETTE:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
            ).pack(side=tk.LEFT, padx=(0, 10))
            self._theme_var = tk.StringVar(master=dlg, value=parent.modern_theme)

            def _on_retro_theme_pick(val: str) -> None:
                if val in MODERN_THEMES:
                    parent.set_modern_theme(val, persist=False)

            theme_menu = tk.OptionMenu(row_theme, self._theme_var, *MODERN_THEMES, command=_on_retro_theme_pick)
            theme_menu.config(
                font=(font_fam, 8, "bold"),
                bg=str(t["button_bg"]),
                fg=str(t["button_fg"]),
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
                relief=tk.FLAT,
                padx=8,
                pady=3,
            )
            theme_menu.pack(side=tk.LEFT)
            self.theme_combo = _RetroChoiceProxy(self._theme_var, _on_retro_theme_pick, theme_menu)

            row_sw = tk.Frame(card_ui, bg=str(t["panel_bg"]))
            row_sw.pack(fill=tk.X, pady=(2, 0))
            self._dark_var = tk.BooleanVar(
                master=dlg,
                value=(mtk.ThemeManager.instance().palette.mode == "dark") if HAS_MODERNTTK else True,
            )

            def _on_retro_dark_toggle() -> None:
                target = "fluent_dark" if self._dark_var.get() else "fluent_light"
                self._theme_var.set(target)
                parent.set_modern_theme(target, persist=False)

            self.dark_light_switch = tk.Checkbutton(
                row_sw,
                text="DARK MODE",
                variable=self._dark_var,
                command=_on_retro_dark_toggle,
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
                selectcolor=str(t["editor_bg"]),
                activebackground=str(t["panel_bg"]),
                activeforeground=str(t["accent_bright"]),
                cursor="hand2",
            )
            self.dark_light_switch.pack(side=tk.LEFT, padx=(0, 18))

            self._motion_var = tk.BooleanVar(
                master=dlg,
                value=(mtk.get_motion_mode() != "none") if HAS_MODERNTTK else True,
            )
            self.motion_switch = tk.Checkbutton(
                row_sw,
                text="SMOOTH ANIMATIONS",
                variable=self._motion_var,
                command=(lambda: mtk.set_motion_mode("smooth" if self._motion_var.get() else "none"))
                if HAS_MODERNTTK
                else None,
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
                selectcolor=str(t["editor_bg"]),
                activebackground=str(t["panel_bg"]),
                activeforeground=str(t["accent_bright"]),
                cursor="hand2",
            )
            self.motion_switch.pack(side=tk.LEFT)

            # Card 3: AI & Editor Preferences
            card_ai = tk.Frame(
                dlg,
                bg=str(t["panel_bg"]),
                padx=12,
                pady=8,
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
            )
            card_ai.pack(fill=tk.X, padx=14, pady=(0, 10))
            tk.Label(
                card_ai,
                text="3. AI & EDITOR PREFERENCES:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["accent_bright"]),
                anchor="w",
            ).pack(fill=tk.X, pady=(0, 6))

            row_agy = tk.Frame(card_ai, bg=str(t["panel_bg"]))
            row_agy.pack(fill=tk.X, pady=(0, 6))
            tk.Label(
                row_agy,
                text="DEFAULT AI EDIT MODE:",
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
            ).pack(side=tk.LEFT, padx=(0, 10))
            cur_exec = parent.agy_mode_var.get().strip() if hasattr(parent, "agy_mode_var") else "auto"
            if cur_exec not in ("auto", "accept-edits", "plan"):
                cur_exec = "auto"
            self._selected_agy_mode = cur_exec
            agy_mode_var = tk.StringVar(master=dlg, value=cur_exec)

            def _on_retro_agy_pick(val: str) -> None:
                self._selected_agy_mode = val

            agy_menu = tk.OptionMenu(row_agy, agy_mode_var, "auto", "accept-edits", "plan", command=_on_retro_agy_pick)
            agy_menu.config(
                font=(font_fam, 8, "bold"),
                bg=str(t["button_bg"]),
                fg=str(t["button_fg"]),
                highlightthickness=1,
                highlightbackground=str(t["accent"]),
                relief=tk.FLAT,
                padx=8,
                pady=3,
            )
            agy_menu.pack(side=tk.LEFT)
            self.agy_mode_switcher = _RetroChoiceProxy(agy_mode_var, _on_retro_agy_pick, agy_menu)

            row_chks = tk.Frame(card_ai, bg=str(t["panel_bg"]))
            row_chks.pack(fill=tk.X, pady=(2, 0))
            self.chk_auto_apply = tk.Checkbutton(
                row_chks,
                text="AUTO-APPLY",
                variable=parent.agy_auto_apply_var,
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
                selectcolor=str(t["editor_bg"]),
                activebackground=str(t["panel_bg"]),
                cursor="hand2",
            )
            self.chk_auto_apply.pack(side=tk.LEFT, padx=(0, 14))

            self.chk_live_sync = tk.Checkbutton(
                row_chks,
                text="LIVE CLI SYNC",
                variable=parent.agy_watch_cli_var,
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
                selectcolor=str(t["editor_bg"]),
                activebackground=str(t["panel_bg"]),
                cursor="hand2",
            )
            self.chk_live_sync.pack(side=tk.LEFT, padx=(0, 14))

            self.chk_editor_ctx = tk.Checkbutton(
                row_chks,
                text="SEND EDITOR CTX",
                variable=parent.agy_include_ctx_var,
                font=(font_fam, 8, "bold"),
                bg=str(t["panel_bg"]),
                fg=str(t["ink"]),
                selectcolor=str(t["editor_bg"]),
                activebackground=str(t["panel_bg"]),
                cursor="hand2",
            )
            self.chk_editor_ctx.pack(side=tk.LEFT)

            footer = tk.Frame(dlg, bg=str(t["paper"]))
            footer.pack(fill=tk.X, padx=14, pady=(2, 10))

            def _apply_and_close_retro() -> None:
                chosen_host, chosen_port, chosen_pw = _parse_c64u_inputs()
                chosen_theme = normalize_modern_theme(self._theme_var.get())
                chosen_mode = self._selected_ui_mode
                chosen_agy_mode = self._selected_agy_mode
                if hasattr(parent, "agy_mode_var"):
                    parent.agy_mode_var.set(chosen_agy_mode)
                if dlg.winfo_exists():
                    dlg.destroy()
                if hasattr(parent, "set_c64u_connection"):
                    parent.set_c64u_connection(chosen_host, chosen_port, chosen_pw, persist=True, check_now=True)
                parent.set_modern_theme(chosen_theme, persist=True)
                parent.set_ui_mode(chosen_mode, persist=True)

            self.apply_btn = tk.Button(
                footer,
                text="✔ APPLY & SAVE",
                command=_apply_and_close_retro,
                font=(font_fam, 9, "bold"),
                bg=str(t["success"]),
                fg="#000000",
                relief=tk.FLAT,
                padx=14,
                pady=6,
                cursor="hand2",
            )
            self.apply_btn.pack(side=tk.RIGHT, padx=(8, 0))

            self.close_btn = tk.Button(
                footer,
                text="✖ CANCEL (ESC)",
                command=dlg.destroy,
                font=(font_fam, 9, "bold"),
                bg=str(t["danger"]),
                fg="#FFFFFF",
                relief=tk.FLAT,
                padx=14,
                pady=6,
                cursor="hand2",
            )
            self.close_btn.pack(side=tk.RIGHT)

        dlg.update_idletasks()
        scr_w = max(640, dlg.winfo_screenwidth())
        scr_h = max(480, dlg.winfo_screenheight())
        fit_w = min(max(660, dlg.winfo_reqwidth() + 20), scr_w - 40)
        fit_h = min(dlg.winfo_reqheight() + 8, scr_h - 90)
        dlg._preferred_size = (fit_w, fit_h)
        dlg.geometry(f"{fit_w}x{fit_h}")
        dlg.minsize(600, min(fit_h, 460))
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        return dlg
