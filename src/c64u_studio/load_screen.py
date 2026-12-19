"""
Commodore 64 Load Screen Generator, 1980s Chrome/Commodore Compositor,
Perceptual CIELAB Koala/Hi-Res Quantizer, and AGY Retro Arcade Illustrator Bridge.

Capabilities:
  1. Generate bespoke 1980s arcade / C64 box-art illustrations via Antigravity's
     built-in `image-generator` (Nano Banana) subagent ("Retro Arcade Illustrator"),
     or import/paste any PNG/JPG/BMP/WebP image, or synthesize instant retro backdrops.
  2. Composite a mathematically exact Commodore "Chicken-Lips" logo and a gleaming
     1980s airbrushed metallic chrome game title + subtitle onto the artwork.
  3. Quantize into genuine Commodore 64 hardware bitmaps using perceptual CIELAB
     color matching (Colodore/Pepto 16-color palette) and selectable dithering
     (Ordered Bayer 4x4, Floyd-Steinberg, Atkinson, or None):
       - Koala Painter Multicolor (160x200, 10,003-byte `.kla`, 3 cell colors + BG)
       - Standard Hi-Res Bitmap   (320x200, 9,002-byte `.art`, 2 colors per 8x8 cell)
  4. Export `.kla` / `.art`, standalone KickAssembler `.asm` viewer (for 1-click
     DMA execution on the C64 Ultimate), preview PNGs, and `loading_scene.py`
     definitions compatible with `tools/bitmap/koala_tool.py` & `build.py`.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from .agy_cli import AgyCliConnector, AgyPromptResult
from .sprite_import import rgb_to_lab

# Authentic Pepto / Colodore C64 16-color palette (matching tools/bitmap/koala_tool.py)
C64_PALETTE_HEX: Tuple[str, ...] = (
    "#000000",  # 0  Black
    "#FFFFFF",  # 1  White
    "#68372B",  # 2  Red
    "#70A4B2",  # 3  Cyan
    "#6F3D86",  # 4  Purple
    "#588D43",  # 5  Green
    "#352879",  # 6  Blue
    "#B8C76F",  # 7  Yellow
    "#6F4F25",  # 8  Orange
    "#433900",  # 9  Brown
    "#9A6759",  # 10 Light Red
    "#444444",  # 11 Dark Grey
    "#6C6C6C",  # 12 Grey
    "#9AD284",  # 13 Light Green
    "#6C5EB5",  # 14 Light Blue
    "#959595",  # 15 Light Grey
)

C64_COLOR_NAMES: Tuple[str, ...] = (
    "Black", "White", "Red", "Cyan", "Purple", "Green", "Blue", "Yellow",
    "Orange", "Brown", "Lt Red", "Dk Grey", "Grey", "Lt Green", "Lt Blue", "Lt Grey",
)

C64_PALETTE_RGB: Tuple[Tuple[int, int, int], ...] = tuple(
    (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)) for h in C64_PALETTE_HEX
)

C64_PALETTE_LAB: Tuple[Tuple[float, float, float], ...] = tuple(
    rgb_to_lab(r, g, b) for r, g, b in C64_PALETTE_RGB
)

# Precomputed squared CIELAB distance between every pair of C64 colors (16x16)
_PALETTE_LAB_DIST2: Tuple[Tuple[float, ...], ...] = tuple(
    tuple(
        (l1[0] - l2[0]) ** 2 + (l1[1] - l2[1]) ** 2 + (l1[2] - l2[2]) ** 2
        for l2 in C64_PALETTE_LAB
    )
    for l1 in C64_PALETTE_LAB
)

_BAYER_4X4: Tuple[Tuple[float, ...], ...] = (
    (0 / 16.0 - 0.5, 8 / 16.0 - 0.5, 2 / 16.0 - 0.5, 10 / 16.0 - 0.5),
    (12 / 16.0 - 0.5, 4 / 16.0 - 0.5, 14 / 16.0 - 0.5, 6 / 16.0 - 0.5),
    (3 / 16.0 - 0.5, 11 / 16.0 - 0.5, 1 / 16.0 - 0.5, 9 / 16.0 - 0.5),
    (15 / 16.0 - 0.5, 7 / 16.0 - 0.5, 13 / 16.0 - 0.5, 5 / 16.0 - 0.5),
)

ART_STYLE_PRESETS: Dict[str, str] = {
    "1980s Arcade Box Art": (
        "Authentic 1980s airbrushed arcade cabinet / Commodore 64 game box cover illustration, "
        "dramatic dynamic composition, vivid rim lighting, bold silhouettes, rich saturated colors, "
        "painterly retro sci-fi/action aesthetic in the spirit of Bob Wakelin and classic Ocean Software covers."
    ),
    "Ocean Loader Sci-Fi": (
        "Classic 1980s European home-computer sci-fi loading screen artwork, metallic spacecraft, "
        "deep cobalt space skies, glowing cyan/magenta energy highlights, dramatic perspective, crisp contrast."
    ),
    "Synthwave Neon 1988": (
        "1988 retro-futuristic synthwave neon arcade art, glowing magenta and cyan horizon, "
        "chrome highlights, dark indigo shadows, dramatic silhouetted action foreground."
    ),
    "Fantasy Sword & Sorcery": (
        "1980s fantasy box-art illustration, heroic silhouette, dramatic torchlight and stormy skies, "
        "rich warm golds, deep blues, and crisp high-contrast lighting suitable for 16-color conversion."
    ),
    "C64 Demoscene Pixel Art": (
        "Authentic Commodore 64 multicolor pixel art loading screen, crisp hand-pixeled shapes, "
        "bold readable forms, clean shading blocks, high contrast, limited 16-color retro palette feel."
    ),
}

CHROME_STYLES: Tuple[str, ...] = (
    "Classic 80s Chrome",
    "Cyber Neon",
    "Fire Gold",
    "Commodore Rainbow",
    "Off",
)

LOGO_PLACEMENTS: Tuple[str, ...] = (
    "Top-Right",
    "Top-Left",
    "Bottom-Right",
    "Bottom-Left",
    "Off",
)

TITLE_POSITIONS: Tuple[str, ...] = ("Top", "Bottom", "Center")
BITMAP_MODES: Tuple[str, ...] = ("koala", "hires")
DITHER_MODES: Tuple[str, ...] = ("bayer", "floyd", "atkinson", "none")

# Lazy 32x32x32 RGB -> nearest C64 palette index LUT (built once in ~35ms)
_RGB5_LUT: Optional[bytes] = None


def _get_rgb5_lut() -> bytes:
    global _RGB5_LUT
    if _RGB5_LUT is not None:
        return _RGB5_LUT
    lut = bytearray(32 * 32 * 32)
    pal = C64_PALETTE_LAB
    idx = 0
    for r5 in range(32):
        r = (r5 << 3) | (r5 >> 2)
        for g5 in range(32):
            g = (g5 << 3) | (g5 >> 2)
            for b5 in range(32):
                b = (b5 << 3) | (b5 >> 2)
                L, a, bv = rgb_to_lab(r, g, b)
                best_i = 0
                best_d = 1e18
                for ci in range(16):
                    p = pal[ci]
                    d = (L - p[0]) ** 2 + (a - p[1]) ** 2 + (bv - p[2]) ** 2
                    if d < best_d:
                        best_d = d
                        best_i = ci
                lut[idx] = best_i
                idx += 1
    _RGB5_LUT = bytes(lut)
    return _RGB5_LUT


def nearest_c64_color(r: int, g: int, b: int) -> int:
    """Fast perceptual CIELAB nearest C64 palette index (0..15) via 32^3 LUT."""
    lut = _get_rgb5_lut()
    r5 = 0 if r < 0 else (31 if r > 255 else (r >> 3))
    g5 = 0 if g < 0 else (31 if g > 255 else (g >> 3))
    b5 = 0 if b < 0 else (31 if b > 255 else (b >> 3))
    return lut[(r5 << 10) | (g5 << 5) | b5]


@dataclass
class LoadScreenConfig:
    """All compositor & C64 hardware conversion parameters for a Load Screen."""

    mode: str = "koala"  # "koala" (160x200 multicolor) or "hires" (320x200 2-color/cell)
    dither: str = "bayer"  # "bayer", "floyd", "atkinson", "none"
    dither_strength: float = 0.65  # 0.0..1.0
    bg_color: Optional[int] = None  # None = Auto-detect optimal BG color, or 0..15
    border_color: int = 0  # 0..15
    contrast: float = 1.15
    saturation: float = 1.20
    brightness: float = 1.00
    title_text: str = ""
    subtitle_text: str = ""
    chrome_style: str = "Classic 80s Chrome"
    title_position: str = "Top"  # "Top", "Bottom", "Center"
    commodore_logo: str = "Top-Right"  # "Top-Right", "Top-Left", "Bottom-Right", "Bottom-Left", "Off"
    commodore_label: str = "COMMODORE 64"
    arcade_frame: bool = False


@dataclass
class LoadScreenResult:
    """Converted Commodore 64 loading screen data & preview images."""

    mode: str  # "koala" or "hires"
    width: int  # 160 for koala, 320 for hires
    height: int  # 200
    bg_color: int
    border_color: int
    bitmap: bytes  # 8000 bytes
    screen_ram: bytes  # 1000 bytes
    color_ram: bytes  # 1000 bytes (empty for hires)
    binary_data: bytes  # 10,003 bytes (.kla) or 9,002 bytes (.art)
    pixel_indices: List[List[int]]  # [height][width] of 0..15
    clash_cells: List[int] = field(default_factory=list)  # cell indices (0..999) that needed color reduction
    composited_image: Optional[Image.Image] = None  # 320x200 RGB pre-quantization composite
    preview_image: Optional[Image.Image] = None  # 320x200 RGB exact C64 hardware output

    @property
    def file_extension(self) -> str:
        return ".kla" if self.mode == "koala" else ".art"


# =============================================================================
# Built-In Procedural 1980s Retro Backdrop (instant zero-AI starting canvas)
# =============================================================================

def generate_procedural_retro_backdrop(
    preset: str = "Synthwave Horizon",
    width: int = 640,
    height: int = 400,
) -> Image.Image:
    """Synthesize a crisp 1980s retro arcade/synthwave backdrop so the studio is immediately usable."""
    img = Image.new("RGB", (width, height), (12, 8, 36))
    draw = ImageDraw.Draw(img)
    horizon_y = int(height * 0.58)

    if preset == "Deep Space Starfield":
        for y in range(height):
            t = y / max(1, height - 1)
            r = int(8 + 20 * (t ** 2))
            g = int(10 + 18 * t)
            b = int(34 + 62 * (1.0 - abs(t - 0.55)))
            draw.line([(0, y), (width, y)], fill=(r, g, b))
        # Distant glowing ringed planet
        cx, cy, rad = int(width * 0.68), int(height * 0.48), int(height * 0.22)
        for rr in range(rad, 0, -1):
            frac = rr / rad
            col = (
                int(60 + 165 * (1.0 - frac * 0.7)),
                int(40 + 115 * (1.0 - frac * 0.6)),
                int(140 + 95 * frac),
            )
            draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=col)
        draw.arc([cx - rad * 1.7, cy - rad * 0.35, cx + rad * 1.7, cy + rad * 0.45], 195, 355, fill=(140, 220, 255), width=5)
        draw.arc([cx - rad * 1.7, cy - rad * 0.35, cx + rad * 1.7, cy + rad * 0.45], 5, 175, fill=(255, 220, 140), width=5)
        # Crisp deterministic stars
        for i in range(140):
            sx = (i * 197 + 43) % width
            sy = (i * 131 + 19) % height
            sz = 2 if (i % 7 == 0) else 1
            col = (255, 255, 255) if (i % 3 == 0) else ((130, 220, 255) if (i % 2 == 0) else (255, 230, 150))
            draw.rectangle([sx, sy, sx + sz, sy + sz], fill=col)
        return img

    # Default: Synthwave Sunset + Perspective Neon Grid + Silhouetted Mountains
    for y in range(horizon_y):
        t = y / max(1, horizon_y - 1)
        r = int(20 + 150 * (t ** 1.6))
        g = int(12 + 45 * (t ** 2.2))
        b = int(68 + 110 * math.sin(t * math.pi * 0.7))
        draw.line([(0, y), (width, y)], fill=(min(255, r), min(255, g), min(255, b)))

    # Stars in upper sky
    for i in range(65):
        sx = (i * 211 + 17) % width
        sy = (i * 83 + 11) % max(1, int(horizon_y * 0.65))
        draw.rectangle([sx, sy, sx + 1, sy + 1], fill=(240, 248, 255))

    # Striped retro 1980s sun
    sun_r = int(height * 0.22)
    sun_cx, sun_cy = width // 2, horizon_y - int(sun_r * 0.35)
    for dy in range(-sun_r, sun_r + 1):
        y = sun_cy + dy
        if y >= horizon_y or y < 0:
            continue
        if dy > 0 and (dy // 7) % 2 == 1 and dy > 10:
            continue
        span = int(math.sqrt(max(0, sun_r * sun_r - dy * dy)))
        t = (dy + sun_r) / max(1, 2 * sun_r)
        col = (255, int(245 - 175 * t), int(90 + 30 * (1.0 - t)))
        draw.line([(sun_cx - span, y), (sun_cx + span, y)], fill=col)

    # Mountain silhouettes
    pts = [
        (0, horizon_y),
        (int(width * 0.10), horizon_y - 46),
        (int(width * 0.22), horizon_y - 16),
        (int(width * 0.34), horizon_y - 68),
        (int(width * 0.46), horizon_y - 18),
        (int(width * 0.58), horizon_y - 30),
        (int(width * 0.72), horizon_y - 74),
        (int(width * 0.86), horizon_y - 28),
        (int(width * 0.94), horizon_y - 50),
        (width, horizon_y),
    ]
    draw.polygon(pts, fill=(24, 14, 58))
    draw.line(pts, fill=(140, 95, 220), width=2)

    # Ground plane + neon perspective grid
    for y in range(horizon_y, height):
        t = (y - horizon_y) / max(1, height - horizon_y - 1)
        draw.line([(0, y), (width, y)], fill=(int(24 + 28 * t), int(10 + 12 * t), int(52 + 40 * t)))

    draw.line([(0, horizon_y), (width, horizon_y)], fill=(120, 235, 255), width=3)
    for k in range(1, 12):
        frac = (k / 11.0) ** 2.1
        gy = horizon_y + int(frac * (height - horizon_y))
        draw.line([(0, gy), (width, gy)], fill=(195, 70, 225), width=2)
    vp_x = width // 2
    for j in range(-9, 10):
        bx = vp_x + int(j * width * 0.14)
        draw.line([(vp_x, horizon_y), (bx, height)], fill=(110, 220, 255), width=2)
    return img


# =============================================================================
# Mathematically Exact Commodore Logo & 1980s Metallic Chrome Title Compositor
# =============================================================================

def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Locate a bold geometric TrueType font for crisp 1980s arcade title lettering."""
    assets_font = Path(__file__).resolve().parent / "assets" / "fonts" / "PetMe64.ttf"
    candidates = [
        # Windows bold display fonts
        Path("C:/Windows/Fonts/impact.ttf"),
        Path("C:/Windows/Fonts/ariblk.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/segoeuib.ttf"),
        # Linux bold fonts
        Path("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        # macOS bold fonts
        Path("/System/Library/Fonts/Supplemental/Impact.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        assets_font,
    ]
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def render_commodore_logo_rgba(diameter: int = 96, label: str = "COMMODORE 64") -> Image.Image:
    """Render a mathematically exact Commodore 'Chicken-Lips' logo on a transparent RGBA canvas.

    Uses 4x supersampled concentric circle geometry for the blue C ring and angled
    top blue / bottom red pennant stripes, plus an optional crisp label bar.
    """
    ss = 4
    d = max(24, int(diameter))
    D = d * ss
    pad = int(D * 0.14)
    label_h = int(D * 0.34) if label.strip() else 0
    w = int(D * 1.42) + pad * 2
    h = D + pad * 2 + label_h

    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    cx = pad + D // 2
    cy = pad + D // 2
    r_out = D * 0.49
    r_in = D * 0.275
    c_blue = (62, 76, 198, 255)
    c_red = (214, 52, 46, 255)
    c_rim = (245, 250, 255, 255)
    c_shadow = (10, 10, 22, 210)

    # Subtle dark backing pill behind the logo so it reads cleanly over busy artwork
    draw.rounded_rectangle(
        [pad // 2, pad // 2, w - pad // 2, h - pad // 2],
        radius=int(D * 0.16),
        fill=(8, 10, 28, 195),
        outline=(112, 164, 178, 210),
        width=max(2, ss),
    )

    # Construct the exact C ring on a dedicated mask so the opening cut is razor-clean
    ring_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(ring_layer)
    # Outer white-rimmed blue circle
    rdraw.ellipse([cx - r_out - ss * 2, cy - r_out - ss * 2, cx + r_out + ss * 2, cy + r_out + ss * 2], fill=c_shadow)
    rdraw.ellipse([cx - r_out, cy - r_out, cx + r_out, cy + r_out], fill=c_blue)
    # Punch out inner circle
    rdraw.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], fill=(0, 0, 0, 0))
    # Punch out the right-hand opening of the C (exact vertical chord past center)
    cut_x = cx + int(r_in * 0.42)
    cut_half_h = int(r_out * 0.46)
    rdraw.rectangle([cut_x, cy - cut_half_h, cx + int(r_out) + ss * 4, cy + cut_half_h], fill=(0, 0, 0, 0))
    canvas.alpha_composite(ring_layer)

    # Exact "Chicken-Lips" pennant stripes extending to the right of the C opening
    gap_y = max(ss * 2, int(r_out * 0.065))
    stripe_h = int(r_out * 0.34)
    left_x = cut_x + int(r_out * 0.08)
    right_top_x = cx + int(r_out * 1.48)
    right_mid_x = cx + int(r_out * 1.18)

    # Upper blue pennant (slants down-left from outer top corner to inner middle corner)
    top_poly = [
        (left_x, cy - gap_y - stripe_h),
        (right_top_x, cy - gap_y - stripe_h),
        (right_mid_x, cy - gap_y),
        (left_x, cy - gap_y),
    ]
    # Lower red pennant (mirrors upper pennant symmetrically)
    bot_poly = [
        (left_x, cy + gap_y),
        (right_mid_x, cy + gap_y),
        (right_top_x, cy + gap_y + stripe_h),
        (left_x, cy + gap_y + stripe_h),
    ]
    draw.polygon(top_poly, fill=c_blue)
    draw.polygon(bot_poly, fill=c_red)

    # Crisp white highlight rim on top stripe & subtle rim on red stripe for C64 contrast
    draw.line([top_poly[0], top_poly[1]], fill=c_rim, width=max(2, ss))

    if label.strip():
        lbl_font = _load_bold_font(max(12, int(D * 0.21)))
        txt = label.strip().upper()
        bbox = draw.textbbox((0, 0), txt, font=lbl_font)
        tw = bbox[2] - bbox[0]
        tx = (w - tw) // 2
        ty = pad + D + int(label_h * 0.14)
        draw.text((tx + ss, ty + ss), txt, font=lbl_font, fill=(0, 0, 0, 230))
        draw.text((tx, ty), txt, font=lbl_font, fill=(245, 248, 255, 255))

    return canvas.resize((max(16, w // ss), max(16, h // ss)), Image.Resampling.LANCZOS)


def _chrome_gradient_color(t: float, style: str) -> Tuple[int, int, int]:
    """Return 1980s airbrushed metallic chrome RGB color at vertical normalized height t in [0..1]."""
    t = max(0.0, min(1.0, t))
    if style == "Cyber Neon":
        stops = [
            (0.00, (55, 25, 130)),
            (0.28, (215, 70, 230)),
            (0.46, (255, 255, 255)),
            (0.53, (25, 18, 70)),
            (0.70, (70, 195, 230)),
            (1.00, (240, 255, 255)),
        ]
    elif style == "Fire Gold":
        stops = [
            (0.00, (255, 255, 230)),
            (0.28, (255, 230, 95)),
            (0.48, (255, 255, 255)),
            (0.56, (125, 45, 18)),
            (0.76, (245, 135, 35)),
            (1.00, (255, 235, 120)),
        ]
    elif style == "Commodore Rainbow":
        stops = [
            (0.00, (220, 65, 55)),
            (0.22, (235, 145, 55)),
            (0.45, (245, 235, 115)),
            (0.52, (255, 255, 255)),
            (0.72, (115, 210, 110)),
            (1.00, (95, 165, 235)),
        ]
    else:  # Classic 80s Chrome (sky-blue -> white glare -> horizon dark -> warm amber/gold)
        stops = [
            (0.00, (48, 64, 168)),
            (0.24, (118, 200, 235)),
            (0.45, (255, 255, 255)),
            (0.51, (38, 22, 48)),
            (0.62, (165, 88, 38)),
            (0.84, (245, 195, 85)),
            (1.00, (255, 250, 210)),
        ]

    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            f = (t - t0) / max(1e-6, t1 - t0)
            return (
                int(c0[0] + (c1[0] - c0[0]) * f),
                int(c0[1] + (c1[1] - c0[1]) * f),
                int(c0[2] + (c1[2] - c0[2]) * f),
            )
    return stops[-1][1]


def _draw_specular_glint(draw: ImageDraw.ImageDraw, cx: int, cy: int, radius: int) -> None:
    """Draw a crisp 1980s 4-point specular chrome star flare."""
    r = max(4, radius)
    r_diag = max(2, r // 2)
    draw.line([(cx - r, cy), (cx + r, cy)], fill=(255, 255, 255, 255), width=2)
    draw.line([(cx, cy - r), (cx, cy + r)], fill=(255, 255, 255, 255), width=2)
    draw.line([(cx - r_diag, cy - r_diag), (cx + r_diag, cy + r_diag)], fill=(210, 245, 255, 220), width=1)
    draw.line([(cx - r_diag, cy + r_diag), (cx + r_diag, cy - r_diag)], fill=(210, 245, 255, 220), width=1)
    draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=(255, 255, 255, 255))


def composite_load_screen(source: Image.Image, config: LoadScreenConfig) -> Image.Image:
    """Composite source artwork + optional 1980s chrome title + exact Commodore logo into a 320x200 RGB image."""
    # Work at 2x (640x400) for crisp typography & exact logo geometry before final C64 downsampling
    W2, H2 = 640, 400
    rgb = source.convert("RGB")

    # Center-crop to 16:10 (320x200 aspect ratio) so artwork is never squashed
    sw, sh = rgb.size
    target_ar = W2 / H2
    src_ar = sw / max(1, sh)
    if src_ar > target_ar + 0.01:
        new_w = int(sh * target_ar)
        x0 = (sw - new_w) // 2
        rgb = rgb.crop((x0, 0, x0 + new_w, sh))
    elif src_ar < target_ar - 0.01:
        new_h = int(sw / target_ar)
        y0 = (sh - new_h) // 2
        rgb = rgb.crop((0, y0, sw, y0 + new_h))

    base = rgb.resize((W2, H2), Image.Resampling.LANCZOS)

    # Apply pre-quantization image tuning
    if abs(config.brightness - 1.0) > 0.01:
        base = ImageEnhance.Brightness(base).enhance(config.brightness)
    if abs(config.contrast - 1.0) > 0.01:
        base = ImageEnhance.Contrast(base).enhance(config.contrast)
    if abs(config.saturation - 1.0) > 0.01:
        base = ImageEnhance.Color(base).enhance(config.saturation)

    canvas = base.convert("RGBA")

    # Optional retro arcade border frame
    if config.arcade_frame:
        fdraw = ImageDraw.Draw(canvas)
        fdraw.rectangle([4, 4, W2 - 5, H2 - 5], outline=(112, 164, 178, 235), width=4)
        fdraw.rectangle([10, 10, W2 - 11, H2 - 11], outline=(245, 230, 120, 200), width=2)

    # 1. Gleaming 1980s Metallic Chrome Title Logo
    title = (config.title_text or "").strip().upper()
    if title and config.chrome_style != "Off":
        # Auto-fit font size so title fills ~82% of screen width cleanly
        max_tw = int(W2 * 0.84)
        font_size = 76
        font = _load_bold_font(font_size)
        probe = ImageDraw.Draw(canvas)
        while font_size > 24:
            font = _load_bold_font(font_size)
            bb = probe.textbbox((0, 0), title, font=font)
            if (bb[2] - bb[0]) <= max_tw:
                break
            font_size -= 4

        bb = probe.textbbox((0, 0), title, font=font)
        tw = max(1, bb[2] - bb[0])
        th = max(1, bb[3] - bb[1])
        tx = (W2 - tw) // 2 - bb[0]
        if config.title_position == "Bottom":
            ty = H2 - th - 48 - bb[1]
        elif config.title_position == "Center":
            ty = (H2 - th) // 2 - bb[1]
        else:  # Top
            ty = 20 - bb[1]

        # Build text alpha mask
        mask = Image.new("L", (W2, H2), 0)
        mdraw = ImageDraw.Draw(mask)
        mdraw.text((tx, ty), title, font=font, fill=255)

        # Heavy 3D bevel + dark outline for readability over busy artwork
        shadow_layer = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(shadow_layer)
        # Extruded 3D dark chrome side
        for off in range(7, 0, -1):
            sdraw.text((tx + off, ty + off), title, font=font, fill=(14, 10, 32, 235))
        # Crisp black outer stroke
        for ox in (-3, -2, 0, 2, 3):
            for oy in (-3, -2, 0, 2, 3):
                if ox != 0 or oy != 0:
                    sdraw.text((tx + ox, ty + oy), title, font=font, fill=(0, 0, 0, 255))
        # Bright metallic top-left inner bevel rim
        sdraw.text((tx - 1, ty - 1), title, font=font, fill=(255, 255, 255, 230))
        canvas.alpha_composite(shadow_layer)

        # Paint the horizon-split 1980s chrome gradient clipped strictly to the title mask
        grad = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(grad)
        y_top = ty + bb[1]
        y_bot = ty + bb[3]
        span_h = max(1, y_bot - y_top)
        for y in range(max(0, y_top), min(H2, y_bot + 1)):
            col = _chrome_gradient_color((y - y_top) / span_h, config.chrome_style)
            gdraw.line([(0, y), (W2, y)], fill=(*col, 255))
        canvas.paste(grad, (0, 0), mask)

        # Specular star glints on the chrome lettering
        glint_layer = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
        gldraw = ImageDraw.Draw(glint_layer)
        _draw_specular_glint(gldraw, (W2 - tw) // 2 + int(tw * 0.12), y_top + int(span_h * 0.30), 14)
        _draw_specular_glint(gldraw, (W2 - tw) // 2 + int(tw * 0.84), y_top + int(span_h * 0.45), 11)
        canvas.alpha_composite(glint_layer)

    # 2. Optional Subtitle Strip (e.g. "PRESS FIRE TO PLAY" / "LOADING...")
    sub = (config.subtitle_text or "").strip().upper()
    if sub:
        sub_font = _load_bold_font(20)
        sdraw2 = ImageDraw.Draw(canvas)
        sbb = sdraw2.textbbox((0, 0), sub, font=sub_font)
        stw = sbb[2] - sbb[0]
        sth = sbb[3] - sbb[1]
        sx = (W2 - stw) // 2 - sbb[0]
        sy = H2 - sth - 16 - sbb[1] if config.title_position != "Bottom" else 14 - sbb[1]
        sdraw2.rounded_rectangle(
            [(W2 - stw) // 2 - 14, sy + sbb[1] - 5, (W2 + stw) // 2 + 14, sy + sbb[3] + 5],
            radius=6,
            fill=(8, 10, 26, 210),
            outline=(184, 199, 111, 220),
            width=2,
        )
        sdraw2.text((sx + 2, sy + 2), sub, font=sub_font, fill=(0, 0, 0, 255))
        sdraw2.text((sx, sy), sub, font=sub_font, fill=(255, 245, 165, 255))

    # 3. Mathematically Exact Commodore Chicken-Lips Logo
    if config.commodore_logo and config.commodore_logo != "Off":
        logo_img = render_commodore_logo_rgba(diameter=56, label=config.commodore_label)
        lw, lh = logo_img.size
        margin = 14
        if config.commodore_logo == "Top-Left":
            lx, ly = margin, margin
        elif config.commodore_logo == "Bottom-Left":
            lx, ly = margin, H2 - lh - margin
        elif config.commodore_logo == "Bottom-Right":
            lx, ly = W2 - lw - margin, H2 - lh - margin
        else:  # Top-Right
            lx, ly = W2 - lw - margin, margin
        canvas.alpha_composite(logo_img, (lx, ly))

    return canvas.convert("RGB").resize((320, 200), Image.Resampling.LANCZOS)


# =============================================================================
# Perceptual CIELAB C64 Hardware Quantizer (Koala 160x200 & Hi-Res 320x200)
# =============================================================================

def _dither_image_to_indices(
    img_rgb: Image.Image,
    dither: str,
    strength: float,
) -> List[List[int]]:
    """Quantize an RGB image (160x200 or 320x200) to C64 color indices (0..15)."""
    w, h = img_rgb.size
    px = list(img_rgb.getdata())
    lut = _get_rgb5_lut()
    pal_rgb = C64_PALETTE_RGB
    s = max(0.0, min(1.0, float(strength)))

    if dither == "none" or s <= 0.01:
        rows: List[List[int]] = []
        for y in range(h):
            off = y * w
            row = [0] * w
            for x in range(w):
                r, g, b = px[off + x]
                row[x] = lut[((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)]
            rows.append(row)
        return rows

    if dither == "bayer":
        amp = 42.0 * s
        rows = []
        for y in range(h):
            off = y * w
            brow = _BAYER_4X4[y & 3]
            row = [0] * w
            for x in range(w):
                r, g, b = px[off + x]
                d = brow[x & 3] * amp
                rr = int(r + d)
                gg = int(g + d)
                bb = int(b + d)
                r5 = 0 if rr < 0 else (31 if rr > 255 else (rr >> 3))
                g5 = 0 if gg < 0 else (31 if gg > 255 else (gg >> 3))
                b5 = 0 if bb < 0 else (31 if bb > 255 else (bb >> 3))
                row[x] = lut[(r5 << 10) | (g5 << 5) | b5]
            rows.append(row)
        return rows

    # Error-diffusion dithering (Floyd-Steinberg or Atkinson)
    buf_r = [float(p[0]) for p in px]
    buf_g = [float(p[1]) for p in px]
    buf_b = [float(p[2]) for p in px]
    rows = []
    if dither == "atkinson":
        kernel = ((1, 0, 1 / 8), (2, 0, 1 / 8), (-1, 1, 1 / 8), (0, 1, 1 / 8), (1, 1, 1 / 8), (0, 2, 1 / 8))
    else:  # floyd
        kernel = ((1, 0, 7 / 16), (-1, 1, 3 / 16), (0, 1, 5 / 16), (1, 1, 1 / 16))

    for y in range(h):
        off = y * w
        row = [0] * w
        for x in range(w):
            i = off + x
            r = buf_r[i]
            g = buf_g[i]
            b = buf_b[i]
            ri = 0 if r < 0 else (255 if r > 255 else int(r))
            gi = 0 if g < 0 else (255 if g > 255 else int(g))
            bi = 0 if b < 0 else (255 if b > 255 else int(b))
            ci = lut[((ri >> 3) << 10) | ((gi >> 3) << 5) | (bi >> 3)]
            row[x] = ci
            pr, pg, pb = pal_rgb[ci]
            er = (r - pr) * s
            eg = (g - pg) * s
            eb = (b - pb) * s
            for dx, dy, wt in kernel:
                nx = x + dx
                ny = y + dy
                if 0 <= nx < w and 0 <= ny < h:
                    ni = ny * w + nx
                    buf_r[ni] += er * wt
                    buf_g[ni] += eg * wt
                    buf_b[ni] += eb * wt
        rows.append(row)
    return rows


def _render_indices_to_image(rows: Sequence[Sequence[int]], double_wide: bool) -> Image.Image:
    """Render C64 palette index rows to an exact 320x200 RGB preview image."""
    h = len(rows)
    w = len(rows[0]) if h else 0
    pal = C64_PALETTE_RGB
    out = Image.new("RGB", (w * 2 if double_wide else w, h))
    flat: List[Tuple[int, int, int]] = []
    if double_wide:
        for row in rows:
            for c in row:
                rgb = pal[c]
                flat.append(rgb)
                flat.append(rgb)
    else:
        for row in rows:
            for c in row:
                flat.append(pal[c])
    out.putdata(flat)
    return out


def convert_to_c64_load_screen(source: Image.Image, config: Optional[LoadScreenConfig] = None) -> LoadScreenResult:
    """Composite and convert any source image into a hardware-legal C64 Koala or Hi-Res loading screen."""
    cfg = config or LoadScreenConfig()
    composited = composite_load_screen(source, cfg)
    dist2 = _PALETTE_LAB_DIST2

    if cfg.mode == "hires":
        # Standard Hi-Res Bitmap: 320x200, 2 colors (fg + bg) per 8x8 cell
        rows = _dither_image_to_indices(composited, cfg.dither, cfg.dither_strength)
        bitmap = bytearray(8000)
        screen_ram = bytearray(1000)
        clashes: List[int] = []

        for cy in range(25):
            y0 = cy * 8
            for cx in range(40):
                x0 = cx * 8
                ci = cy * 40 + cx
                counts: Dict[int, int] = {}
                for y in range(y0, y0 + 8):
                    r_y = rows[y]
                    for x in range(x0, x0 + 8):
                        c = r_y[x]
                        counts[c] = counts.get(c, 0) + 1
                ranked = sorted(counts, key=lambda c: (-counts[c], c))
                bg_c = ranked[0] if ranked else 0
                fg_c = ranked[1] if len(ranked) > 1 else bg_c
                if len(ranked) > 2:
                    clashes.append(ci)
                screen_ram[ci] = ((fg_c & 0x0F) << 4) | (bg_c & 0x0F)
                for line in range(8):
                    r_y = rows[y0 + line]
                    bval = 0
                    for k in range(8):
                        c = r_y[x0 + k]
                        if c != fg_c and c != bg_c:
                            c = fg_c if dist2[c][fg_c] <= dist2[c][bg_c] else bg_c
                            r_y[x0 + k] = c
                        bval = (bval << 1) | (1 if c == fg_c and fg_c != bg_c else 0)
                    bitmap[ci * 8 + line] = bval

        binary = bytes([0x00, 0x20]) + bytes(bitmap) + bytes(screen_ram)
        preview = _render_indices_to_image(rows, double_wide=False)
        return LoadScreenResult(
            mode="hires",
            width=320,
            height=200,
            bg_color=cfg.border_color & 0x0F,
            border_color=cfg.border_color & 0x0F,
            bitmap=bytes(bitmap),
            screen_ram=bytes(screen_ram),
            color_ram=b"",
            binary_data=binary,
            pixel_indices=rows,
            clash_cells=clashes,
            composited_image=composited,
            preview_image=preview,
        )

    # Koala Painter Multicolor: 160x200 (2:1 double-wide pixels), BG + 3 colors per 4x8 cell
    mc_img = composited.resize((160, 200), Image.Resampling.LANCZOS)
    rows = _dither_image_to_indices(mc_img, cfg.dither, cfg.dither_strength)

    # Auto-select global BG color (color appearing in the highest number of 4x8 cells)
    if cfg.bg_color is None:
        cell_presence = [0] * 16
        for cy in range(25):
            y0 = cy * 8
            for cx in range(40):
                x0 = cx * 4
                seen: set[int] = set()
                for y in range(y0, y0 + 8):
                    r_y = rows[y]
                    seen.add(r_y[x0])
                    seen.add(r_y[x0 + 1])
                    seen.add(r_y[x0 + 2])
                    seen.add(r_y[x0 + 3])
                if len(seen) >= 4:
                    # Prioritize colors that actually relieve 4+ color cells!
                    for c in seen:
                        cell_presence[c] += 3
                else:
                    for c in seen:
                        cell_presence[c] += 1
        bg = max(range(16), key=lambda c: (cell_presence[c], 1 if c == 0 else 0))
    else:
        bg = int(cfg.bg_color) & 0x0F

    bitmap = bytearray(8000)
    screen_ram = bytearray(1000)
    color_ram = bytearray(1000)
    clashes = []

    for cy in range(25):
        y0 = cy * 8
        for cx in range(40):
            x0 = cx * 4
            ci = cy * 40 + cx
            counts = {}
            for y in range(y0, y0 + 8):
                r_y = rows[y]
                for x in range(x0, x0 + 4):
                    c = r_y[x]
                    if c != bg:
                        counts[c] = counts.get(c, 0) + 1
            keep = sorted(counts, key=lambda c: (-counts[c], c))[:3]
            if len(counts) > 3:
                clashes.append(ci)
                allowed = keep + [bg]
                for y in range(y0, y0 + 8):
                    r_y = rows[y]
                    for x in range(x0, x0 + 4):
                        c = r_y[x]
                        if c not in allowed:
                            r_y[x] = min(allowed, key=lambda a: dist2[c][a])
            while len(keep) < 3:
                keep.append(bg)
            c1, c2, c3 = keep[0], keep[1], keep[2]
            screen_ram[ci] = ((c1 & 0x0F) << 4) | (c2 & 0x0F)
            color_ram[ci] = c3 & 0x0F
            code = {bg: 0}
            code.setdefault(c1, 1)
            code.setdefault(c2, 2)
            code.setdefault(c3, 3)
            for line in range(8):
                r_y = rows[y0 + line]
                bval = 0
                for k in range(4):
                    bval = (bval << 2) | code[r_y[x0 + k]]
                bitmap[ci * 8 + line] = bval

    binary = bytes([0x00, 0x60]) + bytes(bitmap) + bytes(screen_ram) + bytes(color_ram) + bytes([bg])
    preview = _render_indices_to_image(rows, double_wide=True)
    return LoadScreenResult(
        mode="koala",
        width=160,
        height=200,
        bg_color=bg,
        border_color=cfg.border_color & 0x0F,
        bitmap=bytes(bitmap),
        screen_ram=bytes(screen_ram),
        color_ram=bytes(color_ram),
        binary_data=binary,
        pixel_indices=rows,
        clash_cells=clashes,
        composited_image=composited,
        preview_image=preview,
    )


def render_clash_heatmap(result: LoadScreenResult) -> Image.Image:
    """Return a 320x200 overlay image highlighting cells that needed C64 color-limit reduction."""
    base = (result.preview_image or Image.new("RGB", (320, 200), (0, 0, 0))).convert("RGBA")
    overlay = Image.new("RGBA", (320, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for ci in result.clash_cells:
        cy, cx = divmod(ci, 40)
        x0, y0 = cx * 8, cy * 8
        draw.rectangle([x0, y0, x0 + 7, y0 + 7], fill=(255, 60, 60, 95), outline=(255, 220, 60, 210))
    return Image.alpha_composite(base, overlay).convert("RGB")


def apply_crt_scanlines(img: Image.Image) -> Image.Image:
    """Apply subtle CRT phosphor scanlines onto a scaled preview image."""
    w, h = img.size
    out = img.convert("RGB").copy()
    draw = ImageDraw.Draw(out, "RGBA")
    for y in range(1, h, 2):
        draw.line([(0, y), (w, y)], fill=(0, 0, 0, 68))
    return out


# =============================================================================
# Exporters: KickAssembler Viewer (.asm), Koala Scene (.py), and .KLA/.ART
# =============================================================================

def _format_asm_bytes(data: bytes, per_line: int = 16) -> str:
    lines: List[str] = []
    for i in range(0, len(data), per_line):
        chunk = data[i : i + per_line]
        lines.append("    .byte " + ", ".join(f"${b:02X}" for b in chunk))
    return "\n".join(lines)


def generate_load_screen_asm(
    result: LoadScreenResult,
    *,
    title: str = "C64U Load Screen",
    wait_for_key: bool = True,
) -> str:
    """Generate a self-contained KickAssembler v5.x C64 bitmap viewer (.asm) for DMA / game integration."""
    is_koala = result.mode == "koala"
    d016_val = "$18" if is_koala else "$08"
    mode_desc = "Koala Multicolor Bitmap (160x200)" if is_koala else "Standard Hi-Res Bitmap (320x200)"

    color_copy = ""
    if is_koala:
        color_copy = (
            "    // Copy 1000 bytes of Color RAM -> $D800\n"
            "    ldx #$00\n"
            "copy_color:\n"
            "    lda color_data,x\n"
            "    sta $D800,x\n"
            "    lda color_data+$100,x\n"
            "    sta $D900,x\n"
            "    lda color_data+$200,x\n"
            "    sta $DA00,x\n"
            "    lda color_data+$2E8,x\n"
            "    sta $DAE8,x\n"
            "    inx\n"
            "    bne copy_color\n\n"
        )

    wait_loop = (
        "wait_loop:\n"
        "    // Wait for Joystick Port 2 Fire or SPACE key\n"
        "    lda $DC00\n"
        "    and #$10\n"
        "    beq done\n"
        "    lda $DC01\n"
        "    and #$10\n"
        "    beq done\n"
        "    jmp wait_loop\n"
        "done:\n"
        "    jmp wait_loop\n"
        if wait_for_key
        else "hold:\n    jmp hold\n"
    )

    color_section = (
        "\n// --- Color RAM ($D800, 1000 bytes) ---\n"
        "color_data:\n" + _format_asm_bytes(result.color_ram) + "\n"
        if is_koala
        else ""
    )

    return (
        f"// ============================================================================\n"
        f"// {title} — Generated by C64U Studio Load Screen Studio\n"
        f"// Mode: {mode_desc}  |  BG: ${result.bg_color:02X}  |  Border: ${result.border_color:02X}\n"
        f"// ============================================================================\n"
        f"BasicUpstart2(start)\n\n"
        f"* = $0810 \"Load Screen Viewer\"\n"
        f"start:\n"
        f"    sei\n"
        f"    lda #$35                // RAM under KERNAL/BASIC, I/O visible at $D000-$DFFF\n"
        f"    sta $01\n\n"
        f"    // Set VIC-II Bank 0 ($0000-$3FFF): Bitmap @ $2000, Screen RAM @ $0400\n"
        f"    lda $DD00\n"
        f"    and #$FC\n"
        f"    ora #$03\n"
        f"    sta $DD00\n\n"
        f"    // Copy 1000 bytes of Screen RAM -> $0400\n"
        f"    ldx #$00\n"
        f"copy_screen:\n"
        f"    lda screen_data,x\n"
        f"    sta $0400,x\n"
        f"    lda screen_data+$100,x\n"
        f"    sta $0500,x\n"
        f"    lda screen_data+$200,x\n"
        f"    sta $0600,x\n"
        f"    lda screen_data+$2E8,x\n"
        f"    sta $06E8,x\n"
        f"    inx\n"
        f"    bne copy_screen\n\n"
        f"{color_copy}"
        f"    // Configure VIC-II Bitmap Mode & Colors\n"
        f"    lda #${result.border_color:02X}\n"
        f"    sta $D020               // Border color\n"
        f"    lda #${result.bg_color:02X}\n"
        f"    sta $D021               // Background color\n"
        f"    lda #$18                // Screen @ $0400, Bitmap @ $2000\n"
        f"    sta $D018\n"
        f"    lda #{d016_val}                // {'Multicolor ON' if is_koala else 'Hi-Res (Multicolor OFF)'}\n"
        f"    sta $D016\n"
        f"    lda #$3B                // Bitmap Mode ON, 25 rows, Display ON\n"
        f"    sta $D011\n\n"
        f"{wait_loop}\n"
        f"* = $2000 \"Bitmap Data (8000 bytes)\"\n"
        f"bitmap_data:\n"
        f"{_format_asm_bytes(result.bitmap)}\n\n"
        f"* = $4000 \"Screen & Color Data\"\n"
        f"screen_data:\n"
        f"{_format_asm_bytes(result.screen_ram)}\n"
        f"{color_section}"
    )


def export_koala_scene_project(
    result: LoadScreenResult,
    target_dir: Path,
    *,
    stem: str = "loading_scene",
    source_image: Optional[Image.Image] = None,
    config: Optional[LoadScreenConfig] = None,
) -> Tuple[Path, Path, Path]:
    """Export `<stem>.py` (koala_tool.py scene), `<stem>_art.png`, and `<stem>.kla` into `target_dir`."""
    target_dir.mkdir(parents=True, exist_ok=True)
    clean_stem = re.sub(r"[^a-zA-Z0-9_]+", "_", stem.strip()).strip("_") or "loading_scene"
    art_path = target_dir / f"{clean_stem}_art.png"
    bin_path = target_dir / f"{clean_stem}{result.file_extension}"
    scene_path = target_dir / f"{clean_stem}.py"

    # Save composited 320x200 artwork PNG (with Chrome Title + Commodore Logo already baked in)
    art_img = result.composited_image or source_image or result.preview_image
    if art_img is not None:
        art_img.save(art_path)
    bin_path.write_bytes(result.binary_data)

    dither_mode = (config.dither if config else "bayer")
    scene_py = (
        f'"""\n'
        f"{clean_stem} — C64 Koala Loading Screen generated by C64U Studio Load Screen Studio.\n"
        f"Build with F7 (tools/bitmap/koala_tool.py) to regenerate {clean_stem}.kla.\n"
        f'"""\n'
        f"import pathlib\n"
        f"from koala_tool import blit_image\n\n"
        f'OUTPUT = "{clean_stem}"\n'
        f"FULL_RES = True\n"
        f"BG = {result.bg_color}\n\n\n"
        f"def compose(cv):\n"
        f'    art = pathlib.Path(__file__).resolve().parent / "{art_path.name}"\n'
        f'    blit_image(cv, art, dither="{dither_mode}")\n'
    )
    scene_path.write_text(scene_py, encoding="utf-8")
    return scene_path, bin_path, art_path


# =============================================================================
# AGY "Retro Arcade Illustrator" (image-generator / Nano Banana) Integration
# =============================================================================

_IMAGE_PATH_RE = re.compile(
    r"(?:file:///)?([A-Za-z]:[\\/][^\s\"'<>|]+?\.(?:png|jpg|jpeg|webp)|/[^\s\"'<>|]+?\.(?:png|jpg|jpeg|webp))",
    re.IGNORECASE,
)


def build_retro_illustrator_prompt(
    user_brief: str,
    *,
    style_name: str = "1980s Arcade Box Art",
    output_png: Path,
    leave_title_room: bool = True,
    title_position: str = "Top",
) -> str:
    """Build a focused prompt instructing AGY to invoke `image-generator` (Retro Arcade Illustrator)."""
    style_desc = ART_STYLE_PRESETS.get(style_name, ART_STYLE_PRESETS["1980s Arcade Box Art"])
    room_note = ""
    if leave_title_room:
        if title_position == "Top":
            room_note = (
                "Leave darker, clean visual breathing room in the upper 22% of the composition "
                "so C64U Studio can composite a gleaming 1980s chrome game title banner cleanly at the top."
            )
        elif title_position == "Bottom":
            room_note = (
                "Leave darker, clean visual breathing room in the lower 22% of the composition "
                "so C64U Studio can composite a gleaming 1980s chrome game title banner cleanly at the bottom."
            )
    return (
        "TASK: Generate a Commodore 64 loading screen illustration using your built-in `image-generator` "
        "(Nano Banana) subagent with Role='Retro Arcade Illustrator'.\n\n"
        f"Artwork Brief: {user_brief.strip()}\n"
        f"Art Direction: {style_desc}\n"
        "Composition Constraints:\n"
        "- Landscape 4:3 or 16:10 full-bleed artwork with bold silhouettes, strong lighting contrast, "
        "and vivid colors that translate cleanly to a 16-color Commodore 64 bitmap.\n"
        "- Do NOT draw any text, watermarks, or logos in the image (C64U Studio will composite the exact "
        "1980s metallic chrome title and mathematically exact Commodore logo).\n"
        + (f"- {room_note}\n" if room_note else "")
        + "\nDELIVERY REQUIREMENT:\n"
        f"1. Call `invoke_subagent(TypeName='image-generator', Role='Retro Arcade Illustrator', Prompt=...)`.\n"
        f"2. Copy or save the generated PNG image directly to this exact path: {output_png}\n"
        f"3. Reply with the exact saved file path on its own line: SAVED_IMAGE: {output_png}\n"
    )


def _find_generated_image_path(
    res: AgyPromptResult,
    expected_path: Path,
    search_dir: Path,
) -> Optional[Path]:
    """Locate the generated PNG/JPG/WebP from expected_path, touched_files, search_dir, or response text."""
    if expected_path.is_file() and expected_path.stat().st_size > 128:
        return expected_path

    for fp in reversed(res.touched_files):
        if fp.is_file() and fp.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            return fp

    # Check any image created inside search_dir
    if search_dir.is_dir():
        imgs = sorted(
            (p for p in search_dir.rglob("*") if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if imgs:
            return imgs[0]

    # Parse SAVED_IMAGE or any absolute image path mentioned in AGY's response
    for text in (res.response_text or "", res.stderr or ""):
        for match in _IMAGE_PATH_RE.finditer(text):
            raw = match.group(1).strip().rstrip(".,;)]")
            cand = Path(raw)
            if cand.is_file() and cand.stat().st_size > 128:
                return cand
    return None


def generate_ai_load_screen_artwork(
    agy: AgyCliConnector,
    brief: str,
    *,
    style_name: str = "1980s Arcade Box Art",
    output_dir: Optional[Path] = None,
    leave_title_room: bool = True,
    title_position: str = "Top",
    model: str = "",
    effort: str = "medium",
    on_status: Optional[Callable[[str], None]] = None,
) -> Tuple[Optional[Image.Image], Optional[Path], str]:
    """Invoke AGY's Retro Arcade Illustrator (`image-generator`) to paint loading screen artwork.

    Returns ``(PIL.Image or None, saved_png_path or None, status_or_error_message)``.
    """
    if not brief.strip():
        return (None, None, "Please enter an artwork description first.")

    work_dir = output_dir or Path(tempfile.mkdtemp(prefix="c64u_loadscreen_ai_"))
    work_dir.mkdir(parents=True, exist_ok=True)
    target_png = work_dir / "retro_arcade_artwork.png"
    if target_png.exists():
        try:
            target_png.unlink()
        except OSError:
            pass

    prompt = build_retro_illustrator_prompt(
        brief,
        style_name=style_name,
        output_png=target_png,
        leave_title_room=leave_title_room,
        title_position=title_position,
    )
    if on_status:
        on_status("Launching Retro Arcade Illustrator (AGY image-generator)...")

    res = agy.run_prompt(
        prompt,
        language_mode="py",
        current_code="",
        active_file=target_png,
        open_files=[target_png],
        include_code_context=False,
        continue_conversation=False,
        exec_mode="auto",
        model=model,
        effort=effort,
        provider="agy",
        restrict_to_ide_scope=False,  # Needs access to save image-generator's artifact output
        on_status=on_status,
    )

    found = _find_generated_image_path(res, target_png, work_dir)
    if found is None:
        err = res.error_message or (res.response_text or "").strip()[:240] or "No image file was produced by AGY."
        return (None, None, f"Retro Arcade Illustrator did not return an image: {err}")

    try:
        if found.resolve() != target_png.resolve():
            shutil.copy2(found, target_png)
            found = target_png
    except OSError:
        pass

    try:
        with Image.open(found) as im:
            loaded = im.convert("RGB").copy()
        return (loaded, found, f"Generated artwork via Retro Arcade Illustrator ({loaded.width}x{loaded.height})")
    except Exception as exc:
        return (None, None, f"Could not open generated image {found}: {exc}")
