"""High-DPI Fluent Duotone icon engine for ModernTtk (780+ embedded icons).

Backed by a compact per-icon compressed 64x64 multi-layer alpha atlas
(``modernttk/_icon_atlas.bin``) rasterized from the shared ModernRust/ModernTtk
24x24 Fluent Duotone SVG specification using ``resvg`` + ``tiny-skia``.

Every icon dynamically recolors at runtime for both **Light Mode** and **Dark Mode**
(plus any semantic accent role) in ~0.05 ms using pure Pillow C operations with
zero runtime SVG dependencies.
"""

from __future__ import annotations

import json
import struct
import zlib
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageTk

from .utils import _get_active_tk, _is_photo_valid, hex_to_rgb

_ATLAS_PATH = Path(__file__).resolve().parent / "_icon_atlas.bin"

_ICON_PHOTO_CACHE_MAX = 2048
_ICON_PHOTO_CACHE: OrderedDict[Tuple, ImageTk.PhotoImage] = OrderedDict()

_MASK_CACHE_MAX = 1024
_MASK_CACHE: OrderedDict[str, Tuple[Image.Image, Optional[Image.Image], Optional[Image.Image]]] = OrderedDict()


class _IconAtlas:
    """Lazy per-icon zlib-compressed 64x64 multi-layer alpha atlas reader."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.px: int = 64
        self._data: bytes = b""
        self._blob_base: int = 0
        # name -> (label, category, flags, offset, length)
        self.index: Dict[str, Tuple[str, str, int, int, int]] = {}
        self.categories: Tuple[str, ...] = ()
        self._load_header()

    def _load_header(self) -> None:
        if not self.path.exists():
            return
        raw = self.path.read_bytes()
        if len(raw) < 10 or raw[:4] != b"MTKI":
            return
        _ver, hdr_len = struct.unpack_from("<HI", raw, 4)
        hdr_json = zlib.decompress(raw[10 : 10 + hdr_len])
        meta = json.loads(hdr_json.decode("utf-8"))
        self.px = int(meta.get("px", 64))
        self._data = raw
        self._blob_base = 10 + hdr_len
        cats = set()
        for name, entry in meta.get("icons", {}).items():
            label, cat, flags, off, length = entry
            self.index[name] = (str(label), str(cat), int(flags), int(off), int(length))
            cats.add(str(cat))
        self.categories = tuple(sorted(cats))

    def get_masks(self, key: str) -> Optional[Tuple[Image.Image, Optional[Image.Image], Optional[Image.Image]]]:
        cached = _MASK_CACHE.get(key)
        if cached is not None:
            _MASK_CACHE.move_to_end(key)
            return cached
        entry = self.index.get(key)
        if entry is None:
            return None
        _label, _cat, flags, off, length = entry
        start = self._blob_base + off
        payload = zlib.decompress(self._data[start : start + length])
        px = self.px
        plane = px * px
        pos = 0
        fg_mask = Image.frombytes("L", (px, px), payload[pos : pos + plane])
        pos += plane
        acc_mask: Optional[Image.Image] = None
        wh_mask: Optional[Image.Image] = None
        if flags & 1:
            acc_mask = Image.frombytes("L", (px, px), payload[pos : pos + plane])
            pos += plane
        if flags & 2:
            wh_mask = Image.frombytes("L", (px, px), payload[pos : pos + plane])
        res = (fg_mask, acc_mask, wh_mask)
        _MASK_CACHE[key] = res
        _MASK_CACHE.move_to_end(key)
        while len(_MASK_CACHE) > _MASK_CACHE_MAX:
            _MASK_CACHE.popitem(last=False)
        return res


_ATLAS = _IconAtlas(_ATLAS_PATH)

AVAILABLE_ICONS: Tuple[str, ...] = tuple(sorted(_ATLAS.index.keys()))
ICON_CATEGORIES: Tuple[str, ...] = _ATLAS.categories


def _normalize_icon_key(name: str) -> str:
    return name.lower().strip().replace("-", "_").replace(" ", "_")


def icon_category(name: str) -> str:
    """Return the category name of an icon (e.g., ``'media'``, ``'developer'``, ``'core'``)."""
    entry = _ATLAS.index.get(_normalize_icon_key(name))
    return entry[1] if entry is not None else "core"


def icon_label(name: str) -> str:
    """Return the human-readable display label of an icon (e.g., ``'Git Branch'``)."""
    key = _normalize_icon_key(name)
    entry = _ATLAS.index.get(key)
    return entry[0] if entry is not None else key.replace("_", " ").title()


def list_icons(category: Optional[str] = None, query: str = "") -> List[str]:
    """Return sorted icon names filtered by optional ``category`` and substring ``query``."""
    cat_norm = category.lower().strip() if category and category.lower().strip() != "all" else None
    q = query.lower().strip()
    out: List[str] = []
    for name in AVAILABLE_ICONS:
        label, cat, *_ = _ATLAS.index[name]
        if cat_norm and cat != cat_norm:
            continue
        if q and (q not in name and q not in label.lower() and q not in cat):
            continue
        out.append(name)
    return out


def clear_icon_cache() -> None:
    """Clear cached icon PhotoImage and decoded mask instances."""
    _ICON_PHOTO_CACHE.clear()
    _MASK_CACHE.clear()
    _render_icon_pil.cache_clear()


def _render_fallback_star(size: int, color_hex: str) -> Image.Image:
    s = max(8, size)
    w = s * 4
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    rgba = (*hex_to_rgb(color_hex), 255)
    pts = [
        (0.50 * w, 0.12 * w),
        (0.60 * w, 0.40 * w),
        (0.88 * w, 0.50 * w),
        (0.60 * w, 0.60 * w),
        (0.50 * w, 0.88 * w),
        (0.40 * w, 0.60 * w),
        (0.12 * w, 0.50 * w),
        (0.40 * w, 0.40 * w),
    ]
    draw.polygon(pts, outline=rgba, width=max(2, int(round(1.8 * 4))))
    resample = getattr(Image, "Resampling", Image).LANCZOS
    return img.resize((s, s), resample=resample)


@lru_cache(maxsize=1024)
def _render_icon_pil(
    name: str,
    size: int = 16,
    color_hex: str = "#ffffff",
    stroke_width: float = 1.8,
    accent_hex: Optional[str] = None,
) -> Image.Image:
    """Render an icon at ``size x size`` in pure Pillow C using the 64x64 dual-layer atlas."""
    del stroke_width  # kept in signature for backward compatibility
    sz = max(8, int(size))
    key = _normalize_icon_key(name)
    masks = _ATLAS.get_masks(key)
    if masks is None:
        return _render_fallback_star(sz, color_hex)

    fg_mask, acc_mask, wh_mask = masks
    resample = getattr(Image, "Resampling", Image).LANCZOS if sz != _ATLAS.px else None
    fg_rgb = hex_to_rgb(color_hex)
    acc_rgb = hex_to_rgb(accent_hex) if accent_hex else fg_rgb

    def _scaled(m: Image.Image) -> Image.Image:
        return m.resize((sz, sz), resample=resample) if resample is not None else m

    fg_a = _scaled(fg_mask)
    fg_layer = Image.new("RGBA", (sz, sz), (*fg_rgb, 0))
    fg_layer.putalpha(fg_a)

    if acc_mask is not None:
        acc_a = _scaled(acc_mask)
        out = Image.new("RGBA", (sz, sz), (*acc_rgb, 0))
        out.putalpha(acc_a)
        out = Image.alpha_composite(out, fg_layer)
    else:
        out = fg_layer

    if wh_mask is not None:
        wh_a = _scaled(wh_mask)
        wh_layer = Image.new("RGBA", (sz, sz), (255, 255, 255, 0))
        wh_layer.putalpha(wh_a)
        out = Image.alpha_composite(out, wh_layer)

    return out


def create_icon_image(
    name: str,
    size: int = 16,
    color: str = "#ffffff",
    stroke_width: float = 1.8,
    color_hex: Optional[str] = None,
    accent: Optional[str] = None,
    accent_hex: Optional[str] = None,
) -> ImageTk.PhotoImage:
    """Create (or fetch from cache) a crisp high-DPI Fluent Duotone icon ``PhotoImage``.

    Parameters
    ----------
    name : str
        Icon name in ``snake_case`` (see ``AVAILABLE_ICONS``, 780+ built-in icons).
    size : int
        Pixel width/height of the returned icon (default 16; crisp up to 64+ px).
    color : str
        Primary stroke/foreground hex color (automatically adapts to Light/Dark mode).
    accent : str, optional
        Secondary Fluent duotone accent hex color (e.g., ``palette.primary``). Defaults to ``color``.
    """
    if color_hex is not None:
        color = color_hex
    if accent_hex is not None:
        accent = accent_hex
    _tk_obj, root_id = _get_active_tk()
    norm = _normalize_icon_key(name)
    sz = max(8, int(size))
    acc_eff = accent or color
    key = ("icon", root_id, norm, sz, color, acc_eff)
    cached = _ICON_PHOTO_CACHE.get(key)
    if cached is not None and _is_photo_valid(cached):
        _ICON_PHOTO_CACHE.move_to_end(key)
        return cached
    pil_img = _render_icon_pil(norm, sz, color, round(stroke_width, 1), acc_eff)
    photo = ImageTk.PhotoImage(pil_img)
    _ICON_PHOTO_CACHE[key] = photo
    _ICON_PHOTO_CACHE.move_to_end(key)
    while len(_ICON_PHOTO_CACHE) > _ICON_PHOTO_CACHE_MAX:
        _ICON_PHOTO_CACHE.popitem(last=False)
    return photo


# Ergonomic alias
icon = create_icon_image
