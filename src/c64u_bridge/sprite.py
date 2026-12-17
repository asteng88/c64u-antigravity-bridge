"""
Commodore 64 Sprite Data Model and Code Generator.

Supports 24x21 pixel sprites in both High-Resolution (1 bit/pixel, 24x21)
and Multicolor (2 bits/pixel, 12x21 double-wide pixels) modes.
Provides raster drawing primitives (pen, erase, flood fill, shift, flip, invert)
and real-time generation of 6502 assembly (KickAssembler, ACME, Hex).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import io
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union


class C64Color(int, Enum):
    """The 16 standard Commodore 64 palette colors."""
    BLACK = 0
    WHITE = 1
    RED = 2
    CYAN = 3
    PURPLE = 4
    GREEN = 5
    BLUE = 6
    YELLOW = 7
    ORANGE = 8
    BROWN = 9
    LIGHT_RED = 10
    DARK_GREY = 11
    GREY = 12
    LIGHT_GREEN = 13
    LIGHT_BLUE = 14
    LIGHT_GREY = 15

    @property
    def hex_code(self) -> str:
        """Standard C64 RGB hex color representation."""
        hex_map = {
            0: "#000000",
            1: "#ffffff",
            2: "#880000",
            3: "#aaffee",
            4: "#cc44cc",
            5: "#00cc55",
            6: "#0000aa",
            7: "#eeee77",
            8: "#dd8855",
            9: "#664400",
            10: "#ff7777",
            11: "#333333",
            12: "#777777",
            13: "#aaff66",
            14: "#0088ff",
            15: "#bbbbbb",
        }
        return hex_map[self.value]

    @property
    def label(self) -> str:
        names = {
            0: "Black",
            1: "White",
            2: "Red",
            3: "Cyan",
            4: "Purple",
            5: "Green",
            6: "Blue",
            7: "Yellow",
            8: "Orange",
            9: "Brown",
            10: "Lt Red",
            11: "Dk Grey",
            12: "Grey",
            13: "Lt Green",
            14: "Lt Blue",
            15: "Lt Grey",
        }
        return names[self.value]


class SpriteMode(str, Enum):
    HIRES = "hires"          # 24x21 pixels, 1 bit/pixel (0: transparent/bg, 1: sprite color)
    MULTICOLOR = "multicolor"# 12x21 pixels (double width), 2 bits/pixel:
                             # %00 = transparent / screen bg
                             # %01 = sprite extra color 1 ($D025)
                             # %10 = sprite individual color ($D027-$D02E)
                             # %11 = sprite extra color 2 ($D026)


class SpriteTool(str, Enum):
    PEN = "pen"
    ERASER = "eraser"
    FILL = "fill"


class Sprite:
    """
    Representation of a single 24x21 Commodore 64 hardware sprite (64 bytes).
    """

    WIDTH = 24
    HEIGHT = 21
    RAW_BYTE_SIZE = 64  # 63 data bytes + 1 padding byte

    def __init__(
        self,
        mode: SpriteMode = SpriteMode.HIRES,
        color: int = C64Color.WHITE.value,
        extra_color_1: int = C64Color.RED.value,
        extra_color_2: int = C64Color.YELLOW.value,
        bg_color: int = C64Color.BLACK.value,
    ):
        self.mode = mode
        self.color = color
        self.extra_color_1 = extra_color_1
        self.extra_color_2 = extra_color_2
        self.bg_color = bg_color
        # 21 rows of 24 pixels (values 0..3)
        self.grid: List[List[int]] = [[0 for _ in range(self.WIDTH)] for _ in range(self.HEIGHT)]

    # -------------------------------------------------------------------------
    # Pixel Manipulation
    # -------------------------------------------------------------------------

    def set_pixel(self, x: int, y: int, value: int) -> None:
        """Set pixel value at (x, y). In multicolor, sets double-wide pair."""
        if not (0 <= x < self.WIDTH and 0 <= y < self.HEIGHT):
            return
        if self.mode == SpriteMode.MULTICOLOR:
            # Snap to even column pair (0-1, 2-3, ...)
            even_x = (x // 2) * 2
            self.grid[y][even_x] = value & 0x03
            self.grid[y][even_x + 1] = value & 0x03
        else:
            self.grid[y][x] = 1 if value else 0

    def get_pixel(self, x: int, y: int) -> int:
        """Get pixel value at (x, y)."""
        if not (0 <= x < self.WIDTH and 0 <= y < self.HEIGHT):
            return 0
        return self.grid[y][x]

    def clear(self, fill_value: int = 0) -> None:
        """Clear all pixels to fill_value."""
        val = fill_value if self.mode == SpriteMode.MULTICOLOR else (1 if fill_value else 0)
        for y in range(self.HEIGHT):
            for x in range(self.WIDTH):
                self.grid[y][x] = val

    def invert(self) -> None:
        """Invert all pixels."""
        if self.mode == SpriteMode.HIRES:
            for y in range(self.HEIGHT):
                for x in range(self.WIDTH):
                    self.grid[y][x] = 0 if self.grid[y][x] else 1
        else:
            # In multicolor, 0 <-> 2 (bg <-> main sprite color)
            for y in range(self.HEIGHT):
                for x in range(self.WIDTH):
                    v = self.grid[y][x]
                    if v == 0:
                        self.grid[y][x] = 2
                    elif v == 2:
                        self.grid[y][x] = 0

    def flood_fill(self, start_x: int, start_y: int, new_val: int) -> None:
        """4-directional flood fill algorithm."""
        if not (0 <= start_x < self.WIDTH and 0 <= start_y < self.HEIGHT):
            return

        target_val = self.get_pixel(start_x, start_y)
        if target_val == new_val:
            return

        step_x = 2 if self.mode == SpriteMode.MULTICOLOR else 1
        norm_x = (start_x // step_x) * step_x

        queue = deque([(norm_x, start_y)])
        visited = set()

        while queue:
            cx, cy = queue.popleft()
            if (cx, cy) in visited:
                continue
            if not (0 <= cx < self.WIDTH and 0 <= cy < self.HEIGHT):
                continue
            if self.get_pixel(cx, cy) != target_val:
                continue

            visited.add((cx, cy))
            self.set_pixel(cx, cy, new_val)

            # Check neighbors
            for dx, dy in [(-step_x, 0), (step_x, 0), (0, -1), (0, 1)]:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < self.WIDTH and 0 <= ny < self.HEIGHT and (nx, ny) not in visited:
                    if self.get_pixel(nx, ny) == target_val:
                        queue.append((nx, ny))

    def shift(self, dx: int, dy: int, wrap: bool = False) -> None:
        """Shift sprite content horizontally and/or vertically."""
        if self.mode == SpriteMode.MULTICOLOR:
            dx = (dx // 2) * 2  # maintain double-width pixel alignment

        new_grid = [[0 for _ in range(self.WIDTH)] for _ in range(self.HEIGHT)]
        for y in range(self.HEIGHT):
            for x in range(self.WIDTH):
                val = self.grid[y][x]
                if not val:
                    continue
                nx = x + dx
                ny = y + dy
                if wrap:
                    nx %= self.WIDTH
                    ny %= self.HEIGHT
                    new_grid[ny][nx] = val
                else:
                    if 0 <= nx < self.WIDTH and 0 <= ny < self.HEIGHT:
                        new_grid[ny][nx] = val
        self.grid = new_grid

    def flip_horizontal(self) -> None:
        """Mirror sprite along the vertical axis."""
        if self.mode == SpriteMode.MULTICOLOR:
            for y in range(self.HEIGHT):
                # 12 pairs of pixels
                pairs = [self.grid[y][x * 2] for x in range(12)]
                pairs.reverse()
                for x in range(12):
                    self.grid[y][x * 2] = pairs[x]
                    self.grid[y][x * 2 + 1] = pairs[x]
        else:
            for y in range(self.HEIGHT):
                self.grid[y].reverse()

    def flip_vertical(self) -> None:
        """Mirror sprite along the horizontal axis."""
        self.grid.reverse()

    # -------------------------------------------------------------------------
    # Serialization & 6502 Assembly Generation
    # -------------------------------------------------------------------------

    def to_bytes(self) -> bytes:
        """
        Convert sprite grid to the 64-byte Commodore 64 VIC-II hardware format:
        21 rows * 3 bytes per row = 63 bytes, plus 1 trailing padding byte ($00).
        """
        raw = bytearray()
        for y in range(self.HEIGHT):
            for byte_idx in range(3):
                b = 0
                if self.mode == SpriteMode.MULTICOLOR:
                    # 4 double-pixels per byte
                    for p in range(4):
                        x = byte_idx * 8 + p * 2
                        val = self.grid[y][x] & 0x03
                        shift = (3 - p) * 2
                        b |= (val << shift)
                else:
                    # 8 pixels per byte
                    for bit in range(8):
                        x = byte_idx * 8 + bit
                        if self.grid[y][x]:
                            b |= (1 << (7 - bit))
                raw.append(b)
        # 64th byte is padding
        raw.append(0)
        return bytes(raw)

    def load_bytes(self, data: bytes) -> None:
        """Load sprite from 63 or 64 bytes of raw C64 sprite data."""
        if len(data) < 63:
            raise ValueError(f"Expected at least 63 bytes for sprite data, got {len(data)}")

        for y in range(self.HEIGHT):
            for byte_idx in range(3):
                b = data[y * 3 + byte_idx]
                if self.mode == SpriteMode.MULTICOLOR:
                    for p in range(4):
                        shift = (3 - p) * 2
                        val = (b >> shift) & 0x03
                        x = byte_idx * 8 + p * 2
                        self.grid[y][x] = val
                        self.grid[y][x + 1] = val
                else:
                    for bit in range(8):
                        val = 1 if (b & (1 << (7 - bit))) else 0
                        x = byte_idx * 8 + bit
                        self.grid[y][x] = val

    def to_kickass_asm(self, label: str = "sprite_data", include_comments: bool = True) -> str:
        """
        Generate KickAssembler 6502 source code with binary representation (%xxxxxxxx).
        Includes visual row comments and hardware setup directives.
        """
        raw = self.to_bytes()
        mode_str = "MULTICOLOR (2-bit)" if self.mode == SpriteMode.MULTICOLOR else "HIGH-RESOLUTION (1-bit)"
        lines = [
            f"// ====================================================================",
            f"// Commodore 64 Sprite: {label}",
            f"// Mode: {mode_str} | Dimensions: 24x21 | Size: 64 bytes",
            f"// Colors: Main={self.color} (MC1={self.extra_color_1}, MC2={self.extra_color_2})",
            f"// ====================================================================",
            f".align $40 // Sprites must align to 64-byte boundaries",
            f"{label}:",
        ]

        for y in range(self.HEIGHT):
            b0 = raw[y * 3 + 0]
            b1 = raw[y * 3 + 1]
            b2 = raw[y * 3 + 2]
            comment = f" // Row {y:2d}" if include_comments else ""
            lines.append(f"    .byte %{b0:08b}, %{b1:08b}, %{b2:08b}{comment}")

        lines.append(f"    .byte $00 // Byte 64: Padding")
        return "\n".join(lines) + "\n"

    def get_vic2_setup_asm(self, sprite_index: int = 0) -> str:
        """Generate 6502 assembly snippet to configure VIC-II color registers for this sprite."""
        bitmask = 1 << (sprite_index & 7)
        c_main = C64Color(self.color).label
        lines = [
            f"// --- VIC-II Color & Mode Setup for Sprite {sprite_index} ---",
            f"setup_sprite_{sprite_index}_colors:",
            f"    lda #${self.color:02x}",
            f"    sta $d027 + {sprite_index} // Sprite {sprite_index} Color: {c_main}",
        ]
        if self.mode == SpriteMode.MULTICOLOR:
            c_mc1 = C64Color(self.extra_color_1).label
            c_mc2 = C64Color(self.extra_color_2).label
            lines.extend([
                f"    lda #${self.extra_color_1:02x}",
                f"    sta $d025     // Sprite Extra Color 1: {c_mc1}",
                f"    lda #${self.extra_color_2:02x}",
                f"    sta $d026     // Sprite Extra Color 2: {c_mc2}",
                f"    lda $d01c",
                f"    ora #%{bitmask:08b} // Enable Multicolor for Sprite {sprite_index}",
                f"    sta $d01c",
            ])
        else:
            lines.extend([
                f"    lda $d01c",
                f"    and #%{(~bitmask) & 0xFF:08b} // Set High-Resolution (1-bit) for Sprite {sprite_index}",
                f"    sta $d01c",
            ])
        lines.append("    rts")
        return "\n".join(lines) + "\n"

    def to_acme_asm(self, label: str = "sprite_data") -> str:
        """Generate ACME assembler compatible syntax (!byte %xxxxxxxx)."""
        raw = self.to_bytes()
        lines = [
            f"; Commodore 64 Sprite: {label} (24x21)",
            f"!align 63, 0",
            f"{label}",
        ]
        for y in range(self.HEIGHT):
            b0 = raw[y * 3 + 0]
            b1 = raw[y * 3 + 1]
            b2 = raw[y * 3 + 2]
            lines.append(f"    !byte %{b0:08b}, %{b1:08b}, %{b2:08b} ; Row {y:2d}")
        lines.append(f"    !byte $00 ; Padding")
        return "\n".join(lines) + "\n"

    def to_hex_asm(self, label: str = "sprite_data") -> str:
        """Generate concise hexadecimal byte definition."""
        raw = self.to_bytes()
        lines = [f"{label}:"]
        for y in range(self.HEIGHT):
            b0, b1, b2 = raw[y * 3 : y * 3 + 3]
            lines.append(f"    .byte ${b0:02x}, ${b1:02x}, ${b2:02x} // Row {y:2d}")
        lines.append(f"    .byte $00 // Padding")
        return "\n".join(lines) + "\n"

    def render_ascii(self) -> str:
        """Render a text-based preview of the sprite."""
        lines = []
        for y in range(self.HEIGHT):
            row_chars = []
            for x in range(self.WIDTH):
                v = self.grid[y][x]
                if v == 0:
                    row_chars.append("·")
                elif v == 1:
                    row_chars.append("■")
                elif v == 2:
                    row_chars.append("◆")
                else:
                    row_chars.append("▲")
            lines.append("".join(row_chars))
        return "\n".join(lines)


def copy_to_clipboard(text: str) -> bool:
    """Copy text to system clipboard across Windows, macOS, and Linux."""
    import shutil
    import subprocess
    import sys

    try:
        if sys.platform == "win32":
            subprocess.run(["clip"], input=text.encode("utf-8"), check=True)
            return True
        elif sys.platform == "darwin" and shutil.which("pbcopy"):
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
            return True
        elif shutil.which("xclip"):
            subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode("utf-8"), check=True)
            return True
        elif shutil.which("wl-copy"):
            subprocess.run(["wl-copy"], input=text.encode("utf-8"), check=True)
            return True
    except Exception:
        pass
    return False


def create_commodore_logo_sprite() -> Sprite:
    """
    Create the iconic Commodore (C=) 'chicken lips' logo as a 24x21 multicolor sprite:
    0 = %00 Transparent / Screen BG ($D021): Black ($00)
    1 = %01 Extra Color 1 ($D025): Red ($02)
    2 = %10 Individual Sprite Color ($D027): Light Grey ($0F)
    3 = %11 Extra Color 2 ($D026): Blue ($06)
    """
    s = Sprite(
        mode=SpriteMode.MULTICOLOR,
        color=C64Color.LIGHT_GREY.value,
        extra_color_1=C64Color.RED.value,
        extra_color_2=C64Color.BLUE.value,
        bg_color=C64Color.BLACK.value,
    )
    mc_rows = [
        "000222220000",
        "022233332220",
        "223333333320",
        "233333333320",
        "233322223320",
        "233220002222",
        "233200023332",
        "233200023322",
        "233200023220",
        "233200002200",
        "233200021220",
        "233200021122",
        "233200021112",
        "233200002222",
        "233220023320",
        "233322223320",
        "233333333320",
        "223333332220",
        "022233332000",
        "000022222000",
        "000000000000",
    ]
    for y, r in enumerate(mc_rows):
        for x, ch in enumerate(r):
            val = int(ch)
            if val > 0:
                s.set_pixel(x * 2, y, val)
    return s


# =============================================================================
# Commodore 64 VIC-II Sprite & Animation Engine
# =============================================================================

class PlatformType(str, Enum):
    C64 = "c64"


def hex_to_rgb(hex_str: str) -> Tuple[int, int, int]:
    """Convert '#RRGGBB' hex string to (R, G, B) tuple."""
    s = hex_str.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return (0, 0, 0)
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


C64_PALETTE: List[Dict[str, Any]] = [
    {"id": c.value, "name": c.label, "hex": c.hex_code} for c in C64Color
]

PLATFORM_SPECS: Dict[str, Dict[str, Any]] = {
    "c64": {
        "name": "Commodore 64 (VIC-II)",
        "default_mode": "multicolor",
        "default_width": 24,
        "default_height": 21,
        "sizes": [(24, 21), (48, 21), (24, 42), (48, 42)],
        "modes": {
            "multicolor": {"label": "Multicolor (2bpp, 12x21 wide)", "step_x": 2, "slots": 4},
            "hires": {"label": "High-Res (1bpp, 24x21)", "step_x": 1, "slots": 2},
            "overlay": {"label": "Overlay (MC + Hi-Res Outline)", "step_x": 1, "slots": 5},
        },
        "exports": [
            ("c64_kickass", "KickAssembler (.asm)"),
            ("c64_acme", "ACME Assembler (.asm)"),
            ("c64_python_bank", "C64 Studio Sprite Bank (.py)"),
            ("c64_runnable_prg_asm", "Runnable C64 Preview (.asm)"),
        ],
    },
}


def get_platform_palette(platform: Union[PlatformType, str] = "c64") -> List[Dict[str, Any]]:
    """Return the 16-color Commodore 64 VIC-II hardware palette."""
    _ = platform
    return C64_PALETTE


def _default_color_slots(platform: str, mode: str) -> List[int]:
    _ = platform
    if mode == "hires":
        return [0, 1]
    if mode == "overlay":
        return [0, 2, 1, 7, 11]  # bg, mc1=Red, main=White, mc2=Yellow, overlay=DkGrey
    return [0, 2, 1, 7]  # bg, mc1=Red, main=White, mc2=Yellow


class MultiPlatformSpriteFrame:
    """Hardware-accurate Commodore 64 VIC-II sprite frame (Multicolor, High-Res, Overlay & Meta-Sprites)."""

    def __init__(
        self,
        platform: Union[PlatformType, str] = "c64",
        mode: Optional[str] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
        name: str = "frame_0",
        color_slots: Optional[List[int]] = None,
        grid: Optional[List[List[int]]] = None,
    ) -> None:
        self.platform: str = "c64"
        spec = PLATFORM_SPECS["c64"]
        self.mode: str = (mode or spec["default_mode"]).lower()
        self.width: int = int(width if width is not None else spec["default_width"])
        self.height: int = int(height if height is not None else spec["default_height"])
        self.name: str = name
        self.color_slots: List[int] = (
            [int(c) for c in color_slots]
            if color_slots is not None
            else _default_color_slots(self.platform, self.mode)
        )
        if grid is not None:
            self.grid: List[List[int]] = [
                [int(row[x]) if x < len(row) else 0 for x in range(self.width)]
                for row in (grid[: self.height] + [[0] * self.width] * max(0, self.height - len(grid)))
            ]
        else:
            self.grid = [[0 for _ in range(self.width)] for _ in range(self.height)]

    @property
    def step_x(self) -> int:
        if self.mode == "multicolor":
            return 2
        return 1

    def clone(self, new_name: Optional[str] = None) -> "MultiPlatformSpriteFrame":
        return MultiPlatformSpriteFrame(
            platform=self.platform,
            mode=self.mode,
            width=self.width,
            height=self.height,
            name=new_name or self.name,
            color_slots=list(self.color_slots),
            grid=[list(row) for row in self.grid],
        )

    def get_pixel(self, x: int, y: int) -> int:
        if not (0 <= x < self.width and 0 <= y < self.height):
            return 0
        return self.grid[y][x]

    def set_pixel(self, x: int, y: int, value: int) -> None:
        if not (0 <= x < self.width and 0 <= y < self.height):
            return
        v = int(value)
        if self.step_x == 2:
            ex = (x // 2) * 2
            self.grid[y][ex] = v
            if ex + 1 < self.width:
                self.grid[y][ex + 1] = v
        elif self.platform == "c64" and self.mode == "overlay" and 1 <= v <= 3:
            ex = (x // 2) * 2
            self.grid[y][ex] = v
            if ex + 1 < self.width:
                self.grid[y][ex + 1] = v
        else:
            self.grid[y][x] = v

    def clear(self, fill_value: int = 0) -> None:
        v = int(fill_value)
        for y in range(self.height):
            for x in range(self.width):
                self.grid[y][x] = v

    def invert(self) -> None:
        fg = 2 if (self.platform == "c64" and self.mode in ("multicolor", "overlay")) else 1
        for y in range(self.height):
            for x in range(0, self.width, self.step_x):
                cur = self.get_pixel(x, y)
                self.set_pixel(x, y, fg if cur == 0 else 0)

    def flood_fill(self, start_x: int, start_y: int, new_val: int) -> None:
        if not (0 <= start_x < self.width and 0 <= start_y < self.height):
            return
        target = self.get_pixel(start_x, start_y)
        if target == new_val:
            return
        sx = self.step_x
        nx0 = (start_x // sx) * sx
        q: deque[Tuple[int, int]] = deque([(nx0, start_y)])
        visited = set()
        while q:
            cx, cy = q.popleft()
            if (cx, cy) in visited or not (0 <= cx < self.width and 0 <= cy < self.height):
                continue
            if self.get_pixel(cx, cy) != target:
                continue
            visited.add((cx, cy))
            self.set_pixel(cx, cy, new_val)
            for dx, dy in ((-sx, 0), (sx, 0), (0, -1), (0, 1)):
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < self.width and 0 <= ny < self.height and (nx, ny) not in visited:
                    if self.get_pixel(nx, ny) == target:
                        q.append((nx, ny))

    def draw_line(self, x0: int, y0: int, x1: int, y1: int, val: int) -> None:
        """Bresenham line primitive respecting hardware pixel width."""
        sx = self.step_x
        lx0, lx1 = x0 // sx, x1 // sx
        dx = abs(lx1 - lx0)
        dy = -abs(y1 - y0)
        step_lx = 1 if lx0 < lx1 else -1
        step_y = 1 if y0 < y1 else -1
        err = dx + dy
        cx, cy = lx0, y0
        while True:
            self.set_pixel(cx * sx, cy, val)
            if cx == lx1 and cy == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                cx += step_lx
            if e2 <= dx:
                err += dx
                cy += step_y

    def draw_rect(self, x0: int, y0: int, x1: int, y1: int, val: int, filled: bool = False) -> None:
        sx = self.step_x
        min_x, max_x = min(x0 // sx, x1 // sx), max(x0 // sx, x1 // sx)
        min_y, max_y = min(y0, y1), max(y0, y1)
        for y in range(min_y, max_y + 1):
            for lx in range(min_x, max_x + 1):
                if filled or y in (min_y, max_y) or lx in (min_x, max_x):
                    self.set_pixel(lx * sx, y, val)

    def draw_ellipse(self, x0: int, y0: int, x1: int, y1: int, val: int, filled: bool = False) -> None:
        sx = self.step_x
        min_x, max_x = min(x0 // sx, x1 // sx), max(x0 // sx, x1 // sx)
        min_y, max_y = min(y0, y1), max(y0, y1)
        cx = (min_x + max_x) / 2.0
        cy = (min_y + max_y) / 2.0
        rx = max(0.5, (max_x - min_x) / 2.0)
        ry = max(0.5, (max_y - min_y) / 2.0)
        for y in range(min_y, max_y + 1):
            for lx in range(min_x, max_x + 1):
                d = ((lx - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
                if filled:
                    if d <= 1.08:
                        self.set_pixel(lx * sx, y, val)
                else:
                    if 0.65 <= d <= 1.18:
                        self.set_pixel(lx * sx, y, val)

    def shift(self, dx: int, dy: int, wrap: bool = False) -> None:
        sx = self.step_x
        if sx == 2:
            dx = (dx // 2) * 2 if abs(dx) >= 2 else (2 if dx > 0 else (-2 if dx < 0 else 0))
        new_grid = [[0 for _ in range(self.width)] for _ in range(self.height)]
        for y in range(self.height):
            for x in range(self.width):
                v = self.grid[y][x]
                if not v:
                    continue
                nx, ny = x + dx, y + dy
                if wrap:
                    new_grid[ny % self.height][nx % self.width] = v
                elif 0 <= nx < self.width and 0 <= ny < self.height:
                    new_grid[ny][nx] = v
        self.grid = new_grid

    def flip_horizontal(self) -> None:
        sx = self.step_x
        if sx == 2:
            lw = self.width // 2
            for y in range(self.height):
                pairs = [self.grid[y][i * 2] for i in range(lw)]
                pairs.reverse()
                for i in range(lw):
                    self.grid[y][i * 2] = pairs[i]
                    if i * 2 + 1 < self.width:
                        self.grid[y][i * 2 + 1] = pairs[i]
        else:
            for y in range(self.height):
                self.grid[y].reverse()

    def flip_vertical(self) -> None:
        self.grid.reverse()

    def rotate_90_cw(self) -> None:
        """Rotate sprite content 90 degrees clockwise around its center."""
        sx = self.step_x
        lw = self.width // sx
        cx = (lw - 1) / 2.0
        cy = (self.height - 1) / 2.0
        new_grid = [[0 for _ in range(self.width)] for _ in range(self.height)]
        for y in range(self.height):
            for lx in range(lw):
                v = self.get_pixel(lx * sx, y)
                if not v:
                    continue
                rx = lx - cx
                ry = y - cy
                nlx = int(round(cx - ry))
                ny = int(round(cy + rx))
                if 0 <= nlx < lw and 0 <= ny < self.height:
                    new_grid[ny][nlx * sx] = v
                    if sx == 2 and nlx * sx + 1 < self.width:
                        new_grid[ny][nlx * sx + 1] = v
        self.grid = new_grid

    def auto_center(self) -> None:
        """Center non-transparent pixels within the sprite bounding box."""
        xs = [x for y in range(self.height) for x in range(self.width) if self.grid[y][x] > 0]
        ys = [y for y in range(self.height) for x in range(self.width) if self.grid[y][x] > 0]
        if not xs:
            return
        dx = (self.width // 2) - ((min(xs) + max(xs)) // 2)
        dy = (self.height // 2) - ((min(ys) + max(ys)) // 2)
        if self.step_x == 2:
            dx = (dx // 2) * 2
        if dx or dy:
            self.shift(dx, dy, wrap=False)

    def tidy_isolated_pixels(self) -> int:
        """Remove stray 1-pixel isolated speckles (noise) that have zero 4-connected opaque neighbors."""
        sx = self.step_x
        to_clear: List[Tuple[int, int]] = []
        for y in range(self.height):
            for x in range(0, self.width, sx):
                if self.get_pixel(x, y) == 0:
                    continue
                neighbors = 0
                for dx, dy in ((-sx, 0), (sx, 0), (0, -1), (0, 1)):
                    if self.get_pixel(x + dx, y + dy) > 0:
                        neighbors += 1
                if neighbors == 0:
                    to_clear.append((x, y))
        for x, y in to_clear:
            self.set_pixel(x, y, 0)
        return len(to_clear)

    def pixel_hex(self, val: int) -> Optional[str]:
        """Resolve a pixel grid value to its '#RRGGBB' display hex (or None for transparent 0)."""
        if val <= 0:
            return None
        pal = C64_PALETTE
        if 0 <= val < len(self.color_slots):
            cid = self.color_slots[val]
            return pal[cid % len(pal)]["hex"]
        return pal[val % len(pal)]["hex"]

    def bg_hex(self) -> str:
        pal = C64_PALETTE
        if self.color_slots:
            cid = self.color_slots[0]
            return pal[cid % len(pal)]["hex"]
        return "#000000"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "mode": self.mode,
            "width": self.width,
            "height": self.height,
            "name": self.name,
            "color_slots": list(self.color_slots),
            "grid": [list(r) for r in self.grid],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MultiPlatformSpriteFrame":
        return cls(
            platform="c64",
            mode=data.get("mode"),
            width=data.get("width"),
            height=data.get("height"),
            name=str(data.get("name", "frame_0")),
            color_slots=data.get("color_slots"),
            grid=data.get("grid"),
        )

    # -------------------------------------------------------------------------
    # Hardware Byte Encoders
    # -------------------------------------------------------------------------

    def to_c64_bytes(self) -> bytes:
        """Encode as C64 64-byte hardware sprite blocks (supports Hires, Multicolor, Overlay & Meta-Sprites)."""
        cols = max(1, (self.width + 23) // 24)
        rows = max(1, (self.height + 20) // 21)
        out = bytearray()

        for tr in range(rows):
            for tc in range(cols):
                ox, oy = tc * 24, tr * 21
                if self.mode == "hires":
                    for y in range(21):
                        for bi in range(3):
                            b = 0
                            for bit in range(8):
                                if self.get_pixel(ox + bi * 8 + bit, oy + y) > 0:
                                    b |= 1 << (7 - bit)
                            out.append(b)
                    out.append(0)
                elif self.mode == "multicolor":
                    for y in range(21):
                        for bi in range(3):
                            b = 0
                            for p in range(4):
                                v = self.get_pixel(ox + bi * 8 + p * 2, oy + y) & 0x03
                                b |= v << ((3 - p) * 2)
                            out.append(b)
                    out.append(0)
                else:
                    # Overlay: 64-byte Multicolor block (slots 1..3) + 64-byte Hires outline block (slot 4)
                    mc = bytearray()
                    ov = bytearray()
                    for y in range(21):
                        for bi in range(3):
                            b_mc = 0
                            for p in range(4):
                                v = self.get_pixel(ox + bi * 8 + p * 2, oy + y)
                                mc_v = v if 1 <= v <= 3 else 0
                                b_mc |= (mc_v & 0x03) << ((3 - p) * 2)
                            mc.append(b_mc)

                            b_ov = 0
                            for bit in range(8):
                                if self.get_pixel(ox + bi * 8 + bit, oy + y) == 4:
                                    b_ov |= 1 << (7 - bit)
                            ov.append(b_ov)
                    mc.append(0)
                    ov.append(0)
                    out.extend(mc)
                    out.extend(ov)
        return bytes(out)

    def to_binary(self) -> bytes:
        return self.to_c64_bytes()


class SpriteAnimationProject:
    """Multi-frame Commodore 64 sprite & animation project with code/binary/PNG/GIF exporters."""

    def __init__(
        self,
        name: str = "hero_spr",
        platform: Union[PlatformType, str] = "c64",
        mode: Optional[str] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
        fps: int = 8,
        frames: Optional[List[MultiPlatformSpriteFrame]] = None,
    ) -> None:
        self.name = name or "hero_spr"
        self.platform = platform.value if isinstance(platform, PlatformType) else str(platform).lower()
        spec = PLATFORM_SPECS.get(self.platform, PLATFORM_SPECS["c64"])
        self.mode = (mode or spec["default_mode"]).lower()
        self.width = int(width if width is not None else spec["default_width"])
        self.height = int(height if height is not None else spec["default_height"])
        self.fps = max(1, min(30, int(fps)))
        if frames:
            self.frames: List[MultiPlatformSpriteFrame] = list(frames)
        else:
            self.frames = [
                MultiPlatformSpriteFrame(
                    platform=self.platform,
                    mode=self.mode,
                    width=self.width,
                    height=self.height,
                    name="frame_0",
                )
            ]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "platform": self.platform,
            "mode": self.mode,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "frames": [f.to_dict() for f in self.frames],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SpriteAnimationProject":
        raw_frames = data.get("frames") or []
        frames = [MultiPlatformSpriteFrame.from_dict(fd) for fd in raw_frames]
        return cls(
            name=str(data.get("name", "hero_spr")),
            platform=data.get("platform", "c64"),
            mode=data.get("mode"),
            width=data.get("width"),
            height=data.get("height"),
            fps=int(data.get("fps", 8)),
            frames=frames or None,
        )

    def to_binary(self) -> bytes:
        return b"".join(f.to_binary() for f in self.frames)

    def render_frame_pil(self, frame_idx: int = 0, scale: int = 4, transparent_bg: bool = True):
        from PIL import Image

        f = self.frames[max(0, min(len(self.frames) - 1, frame_idx))]
        bg_rgba = (0, 0, 0, 0) if transparent_bg else (*hex_to_rgb(f.bg_hex()), 255)
        img = Image.new("RGBA", (f.width, f.height), bg_rgba)
        px = img.load()
        for y in range(f.height):
            for x in range(f.width):
                hx = f.pixel_hex(f.grid[y][x])
                if hx is not None:
                    px[x, y] = (*hex_to_rgb(hx), 255)
        scale = max(1, int(scale))
        if scale > 1:
            img = img.resize((f.width * scale, f.height * scale), Image.Resampling.NEAREST)
        return img

    def to_png_sheet_bytes(self, scale: int = 4) -> bytes:
        from PIL import Image

        scale = max(1, int(scale))
        imgs = [self.render_frame_pil(i, scale=scale, transparent_bg=True) for i in range(len(self.frames))]
        fw, fh = imgs[0].size
        sheet = Image.new("RGBA", (fw * len(imgs), fh), (0, 0, 0, 0))
        for i, im in enumerate(imgs):
            sheet.paste(im, (i * fw, 0))
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        return buf.getvalue()

    def to_animated_gif_bytes(self, scale: int = 6) -> bytes:
        scale = max(1, int(scale))
        pil_frames = [
            self.render_frame_pil(i, scale=scale, transparent_bg=False).convert("P", palette=1)
            for i in range(len(self.frames))
        ]
        buf = io.BytesIO()
        duration_ms = max(30, int(1000 / max(1, self.fps)))
        pil_frames[0].save(
            buf,
            format="GIF",
            save_all=True,
            append_images=pil_frames[1:],
            duration=duration_ms,
            loop=0,
        )
        return buf.getvalue()

    def export_code(self, format_key: str = "auto") -> str:
        fmt = (format_key or "auto").lower()
        if fmt == "auto":
            fmt = "c64_kickass"

        if fmt == "c64_kickass":
            return self._export_c64_kickass()
        if fmt == "c64_acme":
            return self._export_c64_acme()
        if fmt == "c64_python_bank":
            return self._export_c64_python_bank()
        if fmt == "c64_runnable_prg_asm":
            return self._export_c64_runnable_prg()
        return self._export_c64_kickass()

    def _export_c64_kickass(self) -> str:
        f0 = self.frames[0]
        slots = f0.color_slots + [0, 1, 2, 7, 11]
        bg, mc1, main_c, mc2, ov_c = slots[0], slots[1], slots[2], slots[3], slots[4]
        lines = [
            f"// ====================================================================",
            f"// C64U Studio Sprite Export: {self.name} ({self.mode.upper()}, {self.width}x{self.height})",
            f"// Frames: {len(self.frames)} | FPS: {self.fps}",
            f"// ====================================================================",
            f"setup_{self.name}_colors:",
            f"    lda #${main_c:02x}",
            f"    sta $d027  // Sprite 0 main color",
        ]
        if self.mode in ("multicolor", "overlay"):
            lines.extend([
                f"    lda #${mc1:02x}",
                f"    sta $d025  // Multicolor shared 1",
                f"    lda #${mc2:02x}",
                f"    sta $d026  // Multicolor shared 2",
            ])
        if self.mode == "overlay":
            lines.extend([
                f"    lda #${ov_c:02x}",
                f"    sta $d028  // Sprite 1 hi-res outline overlay color",
            ])
        lines.extend(["    rts", "", ".align $40"])
        for idx, frame in enumerate(self.frames):
            raw = frame.to_c64_bytes()
            num_blocks = len(raw) // 64
            for bidx in range(num_blocks):
                block = raw[bidx * 64 : (bidx + 1) * 64]
                lines.append(f"{self.name}_frame_{idx}_b{bidx}:")
                for y in range(21):
                    b0, b1, b2 = block[y * 3 : y * 3 + 3]
                    lines.append(f"    .byte ${b0:02x}, ${b1:02x}, ${b2:02x} // row {y:2d}")
                lines.append("    .byte $00 // pad")
        return "\n".join(lines) + "\n"

    def _export_c64_acme(self) -> str:
        lines = [
            f"; C64U Studio ACME Sprite Export: {self.name} ({self.mode}, {self.width}x{self.height})",
            "!align 63, 0",
        ]
        for idx, frame in enumerate(self.frames):
            raw = frame.to_c64_bytes()
            for bidx in range(len(raw) // 64):
                block = raw[bidx * 64 : (bidx + 1) * 64]
                lines.append(f"{self.name}_frame_{idx}_b{bidx}")
                for y in range(21):
                    b0, b1, b2 = block[y * 3 : y * 3 + 3]
                    lines.append(f"    !byte ${b0:02x}, ${b1:02x}, ${b2:02x} ; row {y:2d}")
                lines.append("    !byte $00")
        return "\n".join(lines) + "\n"

    def _export_c64_python_bank(self) -> str:
        f0 = self.frames[0]
        slots = f0.color_slots + [0, 1, 2, 7, 11]
        lines = [
            '"""C64U Studio Sprite Bank definition (compatible with tools/sprites/sprite_tool.py)."""',
            "",
            f'BANK_NAME = "{self.name}"',
            f'MODE = "{self.mode}"',
            f"SHARED_MC1 = {slots[1]}",
            f"SHARED_MC2 = {slots[3]}",
            "",
            "GROUPS = [",
            "    {",
            f'        "name": "{self.name}",',
            f'        "mode": "{self.mode}",',
            f'        "color": {slots[2]},',
            f'        "fps": {self.fps},',
            '        "frames": [',
        ]
        char_map = {0: ".", 1: "1", 2: "2", 3: "3", 4: "#"}
        for idx, frame in enumerate(self.frames):
            lines.append(f'            # Frame {idx}: {frame.name}')
            lines.append("            [")
            step = frame.step_x
            for y in range(frame.height):
                row_s = "".join(char_map.get(frame.get_pixel(x, y), "1") for x in range(0, frame.width, step))
                lines.append(f'                "{row_s}",')
            lines.append("            ],")
        lines.extend(["        ],", "    },", "]", ""])
        return "\n".join(lines)

    def _export_c64_runnable_prg(self) -> str:
        f0 = self.frames[0]
        slots = f0.color_slots + [0, 1, 2, 7, 11]
        bg, mc1, main_c, mc2, ov_c = slots[0], slots[1], slots[2], slots[3], slots[4]
        is_mc = self.mode in ("multicolor", "overlay")
        is_ov = self.mode == "overlay"
        frame_delay = max(1, int(round(50 / max(1, self.fps))))
        n_frames = len(self.frames)
        step_ptrs = 2 if is_ov else 1

        lines = [
            "BasicUpstart2(start)",
            "* = $0810",
            "start:",
            "    sei",
            f"    lda #${bg:02x}",
            "    sta $d020",
            "    sta $d021",
            "    lda #$20",
            "    ldx #$00",
            "clr_scr:",
            "    sta $0400,x",
            "    sta $0500,x",
            "    sta $0600,x",
            "    sta $0700,x",
            "    inx",
            "    bne clr_scr",
            f"    lda #${main_c:02x}",
            "    sta $d027",
            f"    lda #${mc1:02x}",
            "    sta $d025",
            f"    lda #${mc2:02x}",
            "    sta $d026",
            f"    lda #${ov_c:02x}",
            "    sta $d028",
            f"    lda #${0x01 if is_mc else 0x00:02x}",
            "    sta $d01c",
            "    lda #$a8",
            "    sta $d000",
            "    sta $d002",
            "    lda #$88",
            "    sta $d001",
            "    sta $d003",
            "    lda #$00",
            "    sta $d010",
            f"    lda #${0x03 if is_ov else 0x01:02x}",
            "    sta $d015",
            "    sta $d017",
            "    sta $d01d",
            "    lda #$00",
            "    sta frame_idx",
            f"    lda #${frame_delay:02x}",
            "    sta frame_cnt",
            "main_loop:",
            "wait_r:",
            "    lda $d012",
            "    cmp #$fa",
            "    bne wait_r",
            "wait_r2:",
            "    lda $d012",
            "    cmp #$fa",
            "    beq wait_r2",
            "    ldx frame_idx",
            "    lda frame_ptrs,x",
            "    sta $07f8",
        ]
        if is_ov:
            lines.extend(["    clc", "    adc #$01", "    sta $07f9"])
        lines.extend([
            "    dec frame_cnt",
            "    bne main_loop",
            f"    lda #${frame_delay:02x}",
            "    sta frame_cnt",
            "    inc frame_idx",
            "    lda frame_idx",
            f"    cmp #${n_frames:02x}",
            "    bne main_loop",
            "    lda #$00",
            "    sta frame_idx",
            "    jmp main_loop",
            "frame_idx: .byte $00",
            f"frame_cnt: .byte ${frame_delay:02x}",
            "frame_ptrs:",
            "    .byte " + ", ".join(f"(sprite_bank / 64) + {i * step_ptrs}" for i in range(n_frames)),
            "* = $2000",
            "sprite_bank:",
        ])
        for idx, frame in enumerate(self.frames):
            raw = frame.to_c64_bytes()
            for bidx in range(min(step_ptrs, len(raw) // 64)):
                blk = raw[bidx * 64 : (bidx + 1) * 64]
                lines.append(f"// Frame {idx} block {bidx}")
                for row in range(0, 64, 8):
                    chunk = blk[row : row + 8]
                    lines.append("    .byte " + ", ".join(f"${b:02x}" for b in chunk))
        return "\n".join(lines) + "\n"



