"""Color manipulation and anti-aliased Pillow shape generators for ModernTtk."""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections import OrderedDict
from functools import lru_cache
from typing import Optional, Tuple

try:
    from PIL import Image, ImageDraw, ImageTk
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    """Convert a hex color string (#RRGGBB or #RGB) to an (R, G, B) tuple."""
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    """Convert an (R, G, B) tuple to a #RRGGBB string."""
    r, g, b = (max(0, min(255, int(v))) for v in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def blend_colors(color1: str, color2: str, t: float) -> str:
    """Linearly interpolate between two hex colors (t=0.0 -> color1, t=1.0 -> color2)."""
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = hex_to_rgb(color1)
    r2, g2, b2 = hex_to_rgb(color2)
    return rgb_to_hex((
        round(r1 + (r2 - r1) * t),
        round(g1 + (g2 - g1) * t),
        round(b1 + (b2 - b1) * t),
    ))


def adjust_brightness(hex_color: str, factor: float) -> str:
    """Adjust brightness of a hex color. factor > 0 lightens, factor < 0 darkens."""
    if factor >= 0:
        return blend_colors(hex_color, "#ffffff", factor)
    return blend_colors(hex_color, "#000000", -factor)


def contrast_text_color(bg_hex: str) -> str:
    """Return #ffffff or #0f172a depending on the perceived luminance of bg_hex."""
    r, g, b = hex_to_rgb(bg_hex)
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return "#0f172a" if luminance > 0.62 else "#ffffff"


# Global bounded LRU caches of PhotoImage references so Tk does not garbage-collect them
# while preventing unbounded memory growth during continuous window drag-resizes.
_PHOTO_CACHE_MAX = 512
_PHOTO_CACHE: OrderedDict[tuple, ImageTk.PhotoImage] = OrderedDict()
_CORNER_CACHE_MAX = 256
_CORNER_CACHE: OrderedDict[tuple, tuple] = OrderedDict()
_FONT_CACHE: dict[tuple, tkfont.Font] = {}
_ACTIVE_TK_OBJ: object | None = None


def _get_active_tk() -> tuple[object | None, int]:
    """Return ``(tk_interpreter, root_id)`` and auto-clear stale caches if root changed."""
    global _ACTIVE_TK_OBJ
    root = getattr(tk, "_default_root", None)
    tk_obj = getattr(root, "tk", root)
    if _ACTIVE_TK_OBJ is not None and tk_obj is not _ACTIVE_TK_OBJ:
        _PHOTO_CACHE.clear()
        _CORNER_CACHE.clear()
        _FONT_CACHE.clear()
    _ACTIVE_TK_OBJ = tk_obj
    return tk_obj, id(tk_obj)


def clear_image_cache() -> None:
    """Clear the cached PhotoImage objects (e.g., when root changes)."""
    _PHOTO_CACHE.clear()
    _CORNER_CACHE.clear()
    _FONT_CACHE.clear()


def _cache_put(key: tuple, photo: ImageTk.PhotoImage) -> ImageTk.PhotoImage:
    _PHOTO_CACHE[key] = photo
    _PHOTO_CACHE.move_to_end(key)
    while len(_PHOTO_CACHE) > _PHOTO_CACHE_MAX:
        _PHOTO_CACHE.popitem(last=False)
    return photo


def _corner_cache_put(key: tuple, value: tuple) -> tuple:
    _CORNER_CACHE[key] = value
    _CORNER_CACHE.move_to_end(key)
    while len(_CORNER_CACHE) > _CORNER_CACHE_MAX:
        _CORNER_CACHE.popitem(last=False)
    return value


def _is_photo_valid(photo: ImageTk.PhotoImage) -> bool:
    """Fast check whether a cached PhotoImage belongs to the active Tcl interpreter.

    Avoids per-hit Tcl ``image type`` round-trips; root swaps automatically clear caches.
    """
    try:
        default_root = getattr(tk, "_default_root", None)
        if default_root is None:
            return True
        return getattr(photo, "tk", None) is default_root.tk
    except Exception:
        return False


def get_cached_font(
    family: str,
    size: int,
    weight: str = "normal",
    slant: str = "roman",
    underline: bool = False,
    root: Optional[tk.Misc] = None,
) -> tkfont.Font:
    """Return a shared ``tkfont.Font`` instance pooled by font attributes and Tk root.

    Do not mutate returned Font objects in-place; request a new cached key instead.
    """
    _tk_obj, root_id = _get_active_tk()
    if root is not None:
        try:
            root_id = id(getattr(root, "tk", root))
        except Exception:
            pass
    key = (root_id, family, int(size), weight, slant, bool(underline))
    f = _FONT_CACHE.get(key)
    if f is not None:
        return f
    f = tkfont.Font(
        root=root,
        family=family,
        size=int(size),
        weight=weight,
        slant=slant,
        underline=1 if underline else 0,
    )
    _FONT_CACHE[key] = f
    return f


@lru_cache(maxsize=512)
def _render_rounded_rect_direct(
    width: int,
    height: int,
    radius: int,
    fill_hex: str,
    border_hex: str | None,
    border_width: int,
    bg_hex: str | None,
    scale: int,
) -> Image.Image:
    """Render a small rounded-rect template at ``scale``x supersampling and LANCZOS downsample."""
    w = max(1, width) * scale
    h = max(1, height) * scale
    r = min(radius * scale, w // 2, h // 2)
    bw = border_width * scale

    if bg_hex:
        bg_rgba = (*hex_to_rgb(bg_hex), 255)
    else:
        bg_rgba = (0, 0, 0, 0)

    img = Image.new("RGBA", (w, h), bg_rgba)
    draw = ImageDraw.Draw(img)

    fill_rgba = (*hex_to_rgb(fill_hex), 255) if fill_hex else (0, 0, 0, 0)

    if bw > 0 and border_hex:
        border_rgba = (*hex_to_rgb(border_hex), 255)
        draw.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=border_rgba)
        inner_r = max(0, r - bw)
        if w - 1 - bw > bw and h - 1 - bw > bw:
            draw.rounded_rectangle(
                [bw, bw, w - 1 - bw, h - 1 - bw],
                radius=inner_r,
                fill=fill_rgba,
            )
    else:
        draw.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=fill_rgba)

    resample = getattr(Image, "Resampling", Image).LANCZOS
    out = img.resize((max(1, width), max(1, height)), resample=resample)
    if bg_hex and fill_hex:
        return out.convert("RGB")
    return out


@lru_cache(maxsize=512)
def _render_rounded_rect_pil(
    width: int,
    height: int,
    radius: int,
    fill_hex: str,
    border_hex: str | None = None,
    border_width: int = 0,
    bg_hex: str | None = None,
    bottom_border_hex: str | None = None,
    scale: int = 4,
) -> Image.Image:
    """Render a crisp anti-aliased rounded rectangle using fast 9-slice corner assembly.

    Only the small corner regions are 4x supersampled and LANCZOS downsampled (and cached
    independent of ``width``/``height``), making large card and container resizes ~50-100x faster
    while remaining visually identical to full-canvas supersampling.
    """
    W = max(1, int(width))
    H = max(1, int(height))
    R = max(0, min(int(radius), W // 2, H // 2))
    BW = max(0, int(border_width)) if border_hex else 0
    opaque = bool(bg_hex and fill_hex)
    mode = "RGB" if opaque else "RGBA"
    fill_col = hex_to_rgb(fill_hex) if opaque else ((*hex_to_rgb(fill_hex), 255) if fill_hex else (0, 0, 0, 0))

    # Sharp rectangle fast path
    if R == 0:
        out = Image.new(mode, (W, H), fill_col)
        if BW > 0 and border_hex:
            bcol = hex_to_rgb(border_hex) if opaque else (*hex_to_rgb(border_hex), 255)
            d = ImageDraw.Draw(out)
            d.rectangle([0, 0, W - 1, H - 1], outline=bcol, width=BW)
        return out

    # Corner tile size (includes 2px margin for exact LANCZOS edge continuity)
    C = max(R, BW) + 2
    T = 2 * C + 4
    near = getattr(Image, "Resampling", Image).NEAREST

    wide = W > T
    tall = H > T

    # Small shape: render directly at 4x (tiny canvas, < 0.3ms)
    if not wide and not tall:
        return _render_rounded_rect_direct(W, H, R, fill_hex, border_hex, BW, bg_hex, scale)

    # Full 9-slice assembly (cards, panels, inputs, cue rows)
    if wide and tall:
        tpl = _render_rounded_rect_direct(T, T, R, fill_hex, border_hex, BW, bg_hex, scale)
        out = Image.new(mode, (W, H), fill_col)
        # 4 anti-aliased corners
        out.paste(tpl.crop((0, 0, C, C)), (0, 0))
        out.paste(tpl.crop((T - C, 0, T, C)), (W - C, 0))
        out.paste(tpl.crop((0, T - C, C, T)), (0, H - C))
        out.paste(tpl.crop((T - C, T - C, T, T)), (W - C, H - C))
        # Straight border edges (preserving exact subpixel LANCZOS edge profile)
        if BW > 0:
            ed = min(C, BW + 1)
            mid_w = W - 2 * C
            mid_h = H - 2 * C
            out.paste(tpl.crop((C, 0, C + 1, ed)).resize((mid_w, ed), near), (C, 0))
            out.paste(tpl.crop((C, T - ed, C + 1, T)).resize((mid_w, ed), near), (C, H - ed))
            out.paste(tpl.crop((0, C, ed, C + 1)).resize((ed, mid_h), near), (0, C))
            out.paste(tpl.crop((T - ed, C, T, C + 1)).resize((ed, mid_h), near), (W - ed, C))
        return out

    # Wide horizontal pill / bar (e.g. buttons, progress bars, headers)
    if wide:
        tpl = _render_rounded_rect_direct(T, H, R, fill_hex, border_hex, BW, bg_hex, scale)
        out = Image.new(mode, (W, H), fill_col)
        out.paste(tpl.crop((0, 0, C, H)), (0, 0))
        out.paste(tpl.crop((T - C, 0, T, H)), (W - C, 0))
        mid_w = W - 2 * C
        if BW > 0:
            ed = min(H, BW + 1)
            out.paste(tpl.crop((C, 0, C + 1, ed)).resize((mid_w, ed), near), (C, 0))
            out.paste(tpl.crop((C, H - ed, C + 1, H)).resize((mid_w, ed), near), (C, H - ed))
        elif not opaque:
            out.paste(tpl.crop((C, 0, C + 1, H)).resize((mid_w, H), near), (C, 0))
        return out

    # Tall vertical pill / bar (e.g. vertical accent bars, scrollbar thumbs)
    tpl = _render_rounded_rect_direct(W, T, R, fill_hex, border_hex, BW, bg_hex, scale)
    out = Image.new(mode, (W, H), fill_col)
    out.paste(tpl.crop((0, 0, W, C)), (0, 0))
    out.paste(tpl.crop((0, T - C, W, T)), (0, H - C))
    mid_h = H - 2 * C
    if BW > 0:
        ed = min(W, BW + 1)
        out.paste(tpl.crop((0, C, ed, C + 1)).resize((ed, mid_h), near), (0, C))
        out.paste(tpl.crop((W - ed, C, W, C + 1)).resize((ed, mid_h), near), (W - ed, C))
    elif not opaque:
        out.paste(tpl.crop((0, C, W, C + 1)).resize((W, mid_h), near), (0, C))
    return out


def create_rounded_rect_image(
    width: int,
    height: int,
    radius: int,
    fill_hex: str,
    border_hex: str | None = None,
    border_width: int = 0,
    bg_hex: str | None = None,
    bottom_border_hex: str | None = None,
) -> ImageTk.PhotoImage:
    """Create (or fetch from cache) a PhotoImage of an anti-aliased rounded rectangle."""
    _tk_obj, root_id = _get_active_tk()
    # bottom_border_hex is accepted for backward compatibility; PIL renderer uses border_hex
    key = (
        "rrect",
        root_id,
        int(width),
        int(height),
        int(radius),
        fill_hex,
        border_hex,
        int(border_width),
        bg_hex,
    )
    cached = _PHOTO_CACHE.get(key)
    if cached is not None and _is_photo_valid(cached):
        _PHOTO_CACHE.move_to_end(key)
        return cached
    pil_img = _render_rounded_rect_pil(
        int(width),
        int(height),
        int(radius),
        fill_hex,
        border_hex,
        int(border_width),
        bg_hex,
        None,
    )
    return _cache_put(key, ImageTk.PhotoImage(pil_img))


def get_rounded_rect_corners(
    radius: int,
    fill_hex: str,
    border_hex: str | None = None,
    border_width: int = 0,
    bg_hex: str | None = None,
) -> tuple[int, ImageTk.PhotoImage, ImageTk.PhotoImage, ImageTk.PhotoImage, ImageTk.PhotoImage]:
    """Return ``(C, tl, tr, bl, br)`` anti-aliased corner PhotoImages cached independent of W/H."""
    _tk_obj, root_id = _get_active_tk()
    R = max(1, int(radius))
    BW = max(0, int(border_width)) if border_hex else 0
    key = ("corners9", root_id, R, fill_hex, border_hex, BW, bg_hex)
    cached = _CORNER_CACHE.get(key)
    if cached is not None and _is_photo_valid(cached[1]):
        _CORNER_CACHE.move_to_end(key)
        return cached
    C = max(R, BW) + 2
    T = 2 * C + 4
    tpl = _render_rounded_rect_direct(T, T, R, fill_hex, border_hex, BW, bg_hex, 4)
    val = (
        C,
        ImageTk.PhotoImage(tpl.crop((0, 0, C, C))),
        ImageTk.PhotoImage(tpl.crop((T - C, 0, T, C))),
        ImageTk.PhotoImage(tpl.crop((0, T - C, C, T))),
        ImageTk.PhotoImage(tpl.crop((T - C, T - C, T, T))),
    )
    return _corner_cache_put(key, val)


def get_rounded_rect_hcaps(
    height: int,
    radius: int,
    fill_hex: str,
    border_hex: str | None = None,
    border_width: int = 0,
    bg_hex: str | None = None,
) -> tuple[int, ImageTk.PhotoImage, ImageTk.PhotoImage]:
    """Return ``(C, left_cap, right_cap)`` PhotoImages for horizontal pills/bars independent of W."""
    _tk_obj, root_id = _get_active_tk()
    H = max(1, int(height))
    R = max(1, min(int(radius), H // 2))
    BW = max(0, int(border_width)) if border_hex else 0
    key = ("hcaps3", root_id, H, R, fill_hex, border_hex, BW, bg_hex)
    cached = _CORNER_CACHE.get(key)
    if cached is not None and _is_photo_valid(cached[1]):
        _CORNER_CACHE.move_to_end(key)
        return cached
    C = max(R, BW) + 2
    T = 2 * C + 4
    tpl = _render_rounded_rect_direct(T, H, R, fill_hex, border_hex, BW, bg_hex, 4)
    val = (
        C,
        ImageTk.PhotoImage(tpl.crop((0, 0, C, H))),
        ImageTk.PhotoImage(tpl.crop((T - C, 0, T, H))),
    )
    return _corner_cache_put(key, val)


def get_rounded_rect_vcaps(
    width: int,
    radius: int,
    fill_hex: str,
    border_hex: str | None = None,
    border_width: int = 0,
    bg_hex: str | None = None,
) -> tuple[int, ImageTk.PhotoImage, ImageTk.PhotoImage]:
    """Return ``(C, top_cap, bottom_cap)`` PhotoImages for vertical pills/bars independent of H."""
    _tk_obj, root_id = _get_active_tk()
    W = max(1, int(width))
    R = max(1, min(int(radius), W // 2))
    BW = max(0, int(border_width)) if border_hex else 0
    key = ("vcaps3", root_id, W, R, fill_hex, border_hex, BW, bg_hex)
    cached = _CORNER_CACHE.get(key)
    if cached is not None and _is_photo_valid(cached[1]):
        _CORNER_CACHE.move_to_end(key)
        return cached
    C = max(R, BW) + 2
    T = 2 * C + 4
    tpl = _render_rounded_rect_direct(W, T, R, fill_hex, border_hex, BW, bg_hex, 4)
    val = (
        C,
        ImageTk.PhotoImage(tpl.crop((0, 0, W, C))),
        ImageTk.PhotoImage(tpl.crop((0, T - C, W, T))),
    )
    return _corner_cache_put(key, val)


class CanvasRoundedRect:
    """Zero-allocation Canvas-native 9-slice / 3-slice rounded rectangle renderer.

    Uses 4 tiny cached corner PhotoImages (or 2 endcaps for pills/bars) plus native Tk
    Canvas rectangles for the flat interior and edges. Resizing or dragging only updates
    canvas coordinates via ``coords()`` — zero PIL work and zero full-size PhotoImage
    uploads on resize.
    """

    def __init__(self, canvas: tk.Canvas, tag: str = "rrect_bg") -> None:
        self._canvas = canvas
        self._tag = tag
        self._mode: str | None = None  # "9slice" | "h3" | "v3" | "sharp" | "single"
        self._items: dict[str, int] = {}
        self._refs: tuple = ()
        self._last_style: tuple | None = None
        self._last_geom: tuple[int, int, int, int] | None = None
        self._hidden = False

    def hide(self) -> None:
        if not self._hidden and self._items:
            for item_id in self._items.values():
                self._canvas.itemconfigure(item_id, state="hidden")
            self._hidden = True

    def clear(self) -> None:
        if self._items:
            self._canvas.delete(self._tag)
            self._items.clear()
        self._mode = None
        self._refs = ()
        self._last_style = None
        self._last_geom = None
        self._hidden = False

    def lower(self) -> None:
        if self._items:
            self._canvas.tag_lower(self._tag)

    def _set_mode(self, mode: str) -> None:
        if self._mode == mode and self._items:
            return
        self.clear()
        self._mode = mode
        c = self._canvas
        t = self._tag
        if mode == "9slice":
            self._items["fill_h"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["fill_v"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_top"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_bot"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_left"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_right"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["tl"] = c.create_image(0, 0, anchor="nw", tags=t)
            self._items["tr"] = c.create_image(0, 0, anchor="nw", tags=t)
            self._items["bl"] = c.create_image(0, 0, anchor="nw", tags=t)
            self._items["br"] = c.create_image(0, 0, anchor="nw", tags=t)
        elif mode == "h3":
            self._items["fill"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_top"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_bot"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["left"] = c.create_image(0, 0, anchor="nw", tags=t)
            self._items["right"] = c.create_image(0, 0, anchor="nw", tags=t)
        elif mode == "v3":
            self._items["fill"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_left"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_right"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["top"] = c.create_image(0, 0, anchor="nw", tags=t)
            self._items["bot"] = c.create_image(0, 0, anchor="nw", tags=t)
        elif mode == "sharp":
            self._items["fill"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_top"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_bot"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_left"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
            self._items["b_right"] = c.create_rectangle(0, 0, 1, 1, width=0, outline="", tags=t)
        else:  # "single"
            self._items["img"] = c.create_image(0, 0, anchor="nw", tags=t)

    def draw(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        radius: int,
        fill_hex: str,
        border_hex: str | None = None,
        border_width: int = 0,
        bg_hex: str | None = None,
        bottom_border_hex: str | None = None,
    ) -> None:
        X = int(x)
        Y = int(y)
        W = max(1, int(width))
        H = max(1, int(height))
        R = max(0, min(int(radius), W // 2, H // 2))
        BW = max(0, int(border_width)) if border_hex else 0
        b_col = border_hex or ""
        bot_col = bottom_border_hex or b_col

        # Transparent interior requires single PIL alpha image
        if not fill_hex:
            mode = "single"
            C = 0
        elif R == 0:
            mode = "sharp"
            C = 0
        else:
            C = max(R, BW) + 2
            wide = W > 2 * C
            tall = H > 2 * C
            if wide and tall:
                mode = "9slice"
            elif wide:
                mode = "h3"
            elif tall:
                mode = "v3"
            else:
                mode = "single"

        self._set_mode(mode)

        geom = (X, Y, W, H)
        style = (
            mode,
            R,
            fill_hex,
            b_col,
            bot_col,
            BW,
            bg_hex,
            H if mode == "h3" else (W if mode == "v3" else 0),
            (W, H) if mode == "single" else None,
        )

        style_changed = (style != self._last_style) or self._hidden
        geom_changed = (geom != self._last_geom) or style_changed
        if not style_changed and not geom_changed:
            return

        c = self._canvas
        it = self._items

        if self._hidden:
            for item_id in it.values():
                c.itemconfigure(item_id, state="normal")
            self._hidden = False

        if mode == "9slice":
            if style_changed:
                C_tile, tl, tr, bl, br = get_rounded_rect_corners(R, fill_hex, border_hex, BW, bg_hex)
                self._refs = (tl, tr, bl, br)
                c.itemconfigure(it["fill_h"], fill=fill_hex)
                c.itemconfigure(it["fill_v"], fill=fill_hex)
                c.itemconfigure(it["tl"], image=tl)
                c.itemconfigure(it["tr"], image=tr)
                c.itemconfigure(it["bl"], image=bl)
                c.itemconfigure(it["br"], image=br)
                if BW > 0:
                    c.itemconfigure(it["b_top"], fill=b_col, state="normal")
                    c.itemconfigure(it["b_bot"], fill=bot_col, state="normal")
                    c.itemconfigure(it["b_left"], fill=b_col, state="normal")
                    c.itemconfigure(it["b_right"], fill=b_col, state="normal")
                else:
                    for k in ("b_top", "b_bot", "b_left", "b_right"):
                        c.itemconfigure(it[k], state="hidden")
                C = C_tile
            if geom_changed:
                c.coords(it["fill_h"], X + C, Y + BW, X + W - C, Y + H - BW)
                c.coords(it["fill_v"], X + BW, Y + C, X + W - BW, Y + H - C)
                c.coords(it["tl"], X, Y)
                c.coords(it["tr"], X + W - C, Y)
                c.coords(it["bl"], X, Y + H - C)
                c.coords(it["br"], X + W - C, Y + H - C)
                if BW > 0:
                    c.coords(it["b_top"], X + C, Y, X + W - C, Y + BW)
                    c.coords(it["b_bot"], X + C, Y + H - BW, X + W - C, Y + H)
                    c.coords(it["b_left"], X, Y + C, X + BW, Y + H - C)
                    c.coords(it["b_right"], X + W - BW, Y + C, X + W, Y + H - C)

        elif mode == "h3":
            if style_changed:
                C_tile, left_cap, right_cap = get_rounded_rect_hcaps(H, R, fill_hex, border_hex, BW, bg_hex)
                self._refs = (left_cap, right_cap)
                c.itemconfigure(it["fill"], fill=fill_hex)
                c.itemconfigure(it["left"], image=left_cap)
                c.itemconfigure(it["right"], image=right_cap)
                if BW > 0:
                    c.itemconfigure(it["b_top"], fill=b_col, state="normal")
                    c.itemconfigure(it["b_bot"], fill=bot_col, state="normal")
                else:
                    c.itemconfigure(it["b_top"], state="hidden")
                    c.itemconfigure(it["b_bot"], state="hidden")
                C = C_tile
            if geom_changed:
                c.coords(it["fill"], X + C, Y + BW, X + W - C, Y + H - BW)
                c.coords(it["left"], X, Y)
                c.coords(it["right"], X + W - C, Y)
                if BW > 0:
                    c.coords(it["b_top"], X + C, Y, X + W - C, Y + BW)
                    c.coords(it["b_bot"], X + C, Y + H - BW, X + W - C, Y + H)

        elif mode == "v3":
            if style_changed:
                C_tile, top_cap, bot_cap = get_rounded_rect_vcaps(W, R, fill_hex, border_hex, BW, bg_hex)
                self._refs = (top_cap, bot_cap)
                c.itemconfigure(it["fill"], fill=fill_hex)
                c.itemconfigure(it["top"], image=top_cap)
                c.itemconfigure(it["bot"], image=bot_cap)
                if BW > 0:
                    c.itemconfigure(it["b_left"], fill=b_col, state="normal")
                    c.itemconfigure(it["b_right"], fill=b_col, state="normal")
                else:
                    c.itemconfigure(it["b_left"], state="hidden")
                    c.itemconfigure(it["b_right"], state="hidden")
                C = C_tile
            if geom_changed:
                c.coords(it["fill"], X + BW, Y + C, X + W - BW, Y + H - C)
                c.coords(it["top"], X, Y)
                c.coords(it["bot"], X, Y + H - C)
                if BW > 0:
                    c.coords(it["b_left"], X, Y + C, X + BW, Y + H - C)
                    c.coords(it["b_right"], X + W - BW, Y + C, X + W, Y + H - C)

        elif mode == "sharp":
            if style_changed:
                c.itemconfigure(it["fill"], fill=fill_hex)
                if BW > 0:
                    c.itemconfigure(it["b_top"], fill=b_col, state="normal")
                    c.itemconfigure(it["b_bot"], fill=bot_col, state="normal")
                    c.itemconfigure(it["b_left"], fill=b_col, state="normal")
                    c.itemconfigure(it["b_right"], fill=b_col, state="normal")
                else:
                    for k in ("b_top", "b_bot", "b_left", "b_right"):
                        c.itemconfigure(it[k], state="hidden")
            if geom_changed:
                c.coords(it["fill"], X + BW, Y + BW, X + W - BW, Y + H - BW)
                if BW > 0:
                    c.coords(it["b_top"], X, Y, X + W, Y + BW)
                    c.coords(it["b_bot"], X, Y + H - BW, X + W, Y + H)
                    c.coords(it["b_left"], X, Y + BW, X + BW, Y + H - BW)
                    c.coords(it["b_right"], X + W - BW, Y + BW, X + W, Y + H - BW)

        else:  # "single"
            if style_changed:
                img = create_rounded_rect_image(
                    W, H, R, fill_hex=fill_hex, border_hex=border_hex, border_width=BW, bg_hex=bg_hex
                )
                self._refs = (img,)
                c.itemconfigure(it["img"], image=img)
            if geom_changed:
                c.coords(it["img"], X, Y)

        self._last_style = style
        self._last_geom = geom



@lru_cache(maxsize=512)
def _render_circle_pil(
    diameter: int,
    fill_hex: str,
    border_hex: str | None = None,
    border_width: int = 0,
    bg_hex: str | None = None,
    scale: int = 4,
) -> Image.Image:
    """Render a supersampled anti-aliased circle using PIL."""
    return _render_rounded_rect_pil(
        diameter,
        diameter,
        diameter // 2,
        fill_hex,
        border_hex=border_hex,
        border_width=border_width,
        bg_hex=bg_hex,
        scale=scale,
    )


def create_circle_image(
    diameter: int,
    fill_hex: str,
    border_hex: str | None = None,
    border_width: int = 0,
    bg_hex: str | None = None,
) -> ImageTk.PhotoImage:
    """Create (or fetch from cache) a PhotoImage of an anti-aliased circle."""
    _tk_obj, root_id = _get_active_tk()
    key = ("circle", root_id, int(diameter), fill_hex, border_hex, int(border_width), bg_hex)
    cached = _PHOTO_CACHE.get(key)
    if cached is not None and _is_photo_valid(cached):
        _PHOTO_CACHE.move_to_end(key)
        return cached
    pil_img = _render_circle_pil(
        int(diameter),
        fill_hex,
        border_hex=border_hex,
        border_width=int(border_width),
        bg_hex=bg_hex,
    )
    return _cache_put(key, ImageTk.PhotoImage(pil_img))



@lru_cache(maxsize=256)
def _render_checkbox_pil(
    size: int,
    radius: int,
    fill_hex: str,
    border_hex: str,
    border_width: int,
    check_hex: str | None,
    check_progress: float = 1.0,
    indeterminate: bool = False,
    bg_hex: str | None = None,
    scale: int = 4,
) -> Image.Image:
    """Render an anti-aliased rounded checkbox with optional checkmark or dash."""
    img = _render_rounded_rect_pil(
        size,
        size,
        radius,
        fill_hex,
        border_hex=border_hex,
        border_width=border_width,
        bg_hex=bg_hex,
        scale=scale,
    ).copy()

    if not check_hex or check_progress <= 0.01:
        return img

    w = size * scale
    h = size * scale
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    stroke_w = max(2, int(size * 0.12 * scale))
    c_rgba = (*hex_to_rgb(check_hex), int(255 * min(1.0, check_progress)))

    if indeterminate:
        x1 = int(w * 0.26)
        x2 = int(w * (0.26 + 0.48 * check_progress))
        y = h // 2
        draw.line([(x1, y), (x2, y)], fill=c_rgba, width=stroke_w)
    else:
        # Checkmark vertices: p1 -> p2 -> p3
        p1 = (w * 0.25, h * 0.52)
        p2 = (w * 0.43, h * 0.70)
        p3 = (w * 0.76, h * 0.31)
        if check_progress < 0.45:
            t = check_progress / 0.45
            mid = (p1[0] + (p2[0] - p1[0]) * t, p1[1] + (p2[1] - p1[1]) * t)
            draw.line([p1, mid], fill=c_rgba, width=stroke_w, joint="curve")
        else:
            t = (check_progress - 0.45) / 0.55
            end = (p2[0] + (p3[0] - p2[0]) * t, p2[1] + (p3[1] - p2[1]) * t)
            draw.line([p1, p2, end], fill=c_rgba, width=stroke_w, joint="curve")

    resample = getattr(Image, "Resampling", Image).LANCZOS
    overlay_small = overlay.resize((size, size), resample=resample)
    base_rgba = img if img.mode == "RGBA" else img.convert("RGBA")
    return Image.alpha_composite(base_rgba, overlay_small)


def create_checkbox_image(
    size: int,
    radius: int,
    fill_hex: str,
    border_hex: str,
    border_width: int = 1,
    check_hex: str | None = None,
    check_progress: float = 1.0,
    indeterminate: bool = False,
    bg_hex: str | None = None,
) -> ImageTk.PhotoImage:
    """Create a PhotoImage of a modern rounded checkbox."""
    prog_bucket = round(check_progress, 2)
    _tk_obj, root_id = _get_active_tk()
    key = (
        "checkbox",
        root_id,
        int(size),
        int(radius),
        fill_hex,
        border_hex,
        int(border_width),
        check_hex,
        prog_bucket,
        indeterminate,
        bg_hex,
    )
    cached = _PHOTO_CACHE.get(key)
    if cached is not None and _is_photo_valid(cached):
        _PHOTO_CACHE.move_to_end(key)
        return cached
    pil_img = _render_checkbox_pil(
        int(size),
        int(radius),
        fill_hex,
        border_hex,
        int(border_width),
        check_hex,
        prog_bucket,
        indeterminate,
        bg_hex=bg_hex,
    )
    return _cache_put(key, ImageTk.PhotoImage(pil_img))


def get_monitor_work_area(
    widget: tk.Misc | None = None,
    x: int | None = None,
    y: int | None = None,
) -> tuple[int, int, int, int]:
    """Return `(left, top, right, bottom)` work area of the monitor containing `(x, y)` or `widget`.

    Uses Win32 `MonitorFromPoint` + `GetMonitorInfoW` on Windows so popups, dropdowns,
    tooltips, and dialogs stay on the exact monitor where the application is displayed
    (including left/above monitors with negative virtual coordinates and right/below monitors).
    Falls back to `(0, 0, screen_w, screen_h)` on non-Windows platforms.
    """
    import sys

    pt_x, pt_y = x, y
    if (pt_x is None or pt_y is None) and widget is not None:
        try:
            wx = widget.winfo_rootx()
            wy = widget.winfo_rooty()
            ww = max(0, widget.winfo_width())
            wh = max(0, widget.winfo_height())
            if pt_x is None:
                pt_x = wx + ww // 2
            if pt_y is None:
                pt_y = wy + wh // 2
        except Exception:
            pass

    if sys.platform == "win32" and pt_x is not None and pt_y is not None:
        try:
            import ctypes
            from ctypes import wintypes

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            user32 = ctypes.windll.user32
            MONITOR_DEFAULTTONEAREST = 2
            pt = wintypes.POINT(int(pt_x), int(pt_y))
            hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
            if hmon:
                info = _MONITORINFO()
                info.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                    r = info.rcWork
                    if r.right > r.left and r.bottom > r.top:
                        return int(r.left), int(r.top), int(r.right), int(r.bottom)
        except Exception:
            pass

    try:
        if widget is not None:
            return 0, 0, int(widget.winfo_screenwidth()), int(widget.winfo_screenheight())
    except Exception:
        pass
    return 0, 0, 1920, 1080
