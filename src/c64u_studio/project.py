"""
Game projects for the studio: what kind of file is this, which build.py does it belong
to, and starter files for everything a game is made of. No GUI in here.
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import Optional

from .gamedev import tools_root

# kinds of .py file, each built by the game tool of the same name
DEFINITION_KINDS = ("sprites", "tileset", "isotiles", "koala", "song", "levels")
BUILD_ORDER = {kind: i for i, kind in enumerate(DEFINITION_KINDS)}

KIND_LABELS = {
    "build": "GAME BUILD SCRIPT (BUILD.PY)",
    "sprites": "SPRITE BANK",
    "tileset": "TILES + MAP",
    "isotiles": "ISO TERRAIN",
    "koala": "KOALA SCREEN",
    "song": "SID SONG",
    "sid": "SID MUSIC SOURCE (MOS 6581/8580 PSID)",
    "levels": "LEVEL TABLES",
    "python": "PYTHON SOURCE (MOS 6502 DIALECT)",
    "c": "C / C++ SOURCE (OSCAR64 / CC65)",
    "asm": "6502 ASSEMBLY",
    "basic": "COMMODORE BASIC V2 / pBASIC",
}
# where a new file of each kind goes inside a project
KIND_FOLDERS = {"sprites": "sprites", "tileset": "map", "isotiles": "map", "koala": "screens", "song": "music", "levels": "map"}
KIND_FILES = {"sprites": "sprites_new.py", "tileset": "tiles_new.py", "isotiles": "iso_new.py", "koala": "screen_new.py",
              "song": "song_new.py", "levels": "levels_new.py"}

NEW_ASM_TEMPLATE = """// ============================================================================
// COMMODORE 64 - MOS 6502 / 6510 KICKASSEMBLER SOURCE
// F7 builds this file, F5 builds it and runs it on the C64U
// ============================================================================

BasicUpstart2(start)

.const VIC_BORDER_COLOR = $D020
.const VIC_BG_COLOR0    = $D021
.const VIC_RASTER_LINE  = $D012

* = $0810 "Main Program"

start:
    sei
    lda #$0e            // Light Blue border
    sta VIC_BORDER_COLOR
    lda #$06            // Dark Blue background
    sta VIC_BG_COLOR0
    cli

main_loop:
    lda #$fb            // Wait for raster line 251
!wait:
    cmp VIC_RASTER_LINE
    bne !wait-

    inc VIC_BORDER_COLOR
    nop
    nop
    nop
    dec VIC_BORDER_COLOR
    jmp main_loop
"""

MADE_FOR_U_ASM_TEMPLATE = """// ============================================================================
// MADE FOR U(LTIMATE) — COMMODORE 64 ULTIMATE ENHANCED GAME TEMPLATE
// ============================================================================
// Detects C64 Ultimate hardware enhancements at runtime while staying 100%
// playable on a stock 1 MHz Commodore 64 (no REU required):
//   * REU Detection   : Probes 1750-style REU registers ($DF00-$DF0A) with a
//                       safe 2-byte stash/fetch roundtrip; falls back cleanly
//                       when no REU is present.
//   * Turbo Detection : Measures 6510 iterations across 8 VIC-II raster lines
//                       ($D012) to detect 1 MHz vs C64U Turbo mode while
//                       locking gameplay pacing to 50/60 Hz raster sync.
//
// @c64u video=PAL sid=6581 joystick=port2 speed=1 turbo=U64_Turbo_Registers reu=512kb cart=Auto
// ============================================================================

BasicUpstart2(start)

.const VIC_CTRL1        = $D011
.const VIC_RASTER       = $D012
.const VIC_BORDER       = $D020
.const VIC_BG0          = $D021
.const SCREEN_RAM       = $0400
.const COLOR_RAM        = $D800

// 1750 / C64 Ultimate REU registers ($DF00-$DF0A)
.const REU_STATUS       = $DF00
.const REU_COMMAND      = $DF01
.const REU_C64_LO       = $DF02
.const REU_C64_HI       = $DF03
.const REU_ADDR_LO      = $DF04
.const REU_ADDR_MID     = $DF05
.const REU_ADDR_HI      = $DF06
.const REU_LEN_LO       = $DF07
.const REU_LEN_HI       = $DF08
.const REU_CTRL         = $DF0A

* = $0810 "Made For Ultimate Boot"

start:
    sei
    lda #$00
    sta VIC_BORDER
    lda #$06
    sta VIC_BG0
    jsr clear_screen

    // 1. Runtime hardware feature detection (safe on stock 1 MHz C64)
    jsr detect_reu
    jsr detect_turbo

    // 2. Display Made For U(ltimate) status banner
    jsr draw_status_banner
    cli

main_loop:
    // Lock game frame pacing to VIC-II raster line 250 (identical speed at 1 MHz & Turbo)
    lda #$FA
!wait_raster:
    cmp VIC_RASTER
    bne !wait_raster-

    // Optional visual detail only when C64U Turbo is detected
    lda turbo_detected
    beq !stock_1mhz+
    inc frame_counter
    jmp !after_fx+
!stock_1mhz:
    inc frame_counter
!after_fx:
    // Subtle alive heartbeat in bottom-right screen cell
    lda frame_counter
    lsr
    lsr
    and #$0F
    clc
    adc #$01
    sta COLOR_RAM + 999
    lda #$51            // Filled circle screen code
    sta SCREEN_RAM + 999

    // Wait for raster to leave line 250 so we never double-step in Turbo mode
    lda #$FA
!leave_raster:
    cmp VIC_RASTER
    beq !leave_raster-
    jmp main_loop

// ----------------------------------------------------------------------------
// detect_reu: Safely probes $DF00-$DF0A without hanging when no REU is present
// Sets reu_present = 1 if a working REU responds, else 0.
// ----------------------------------------------------------------------------
detect_reu:
    lda #$00
    sta reu_present

    // Quick register latch test on $DF02/$DF03
    lda #$5A
    sta REU_C64_LO
    lda #$A5
    sta REU_C64_HI
    lda REU_C64_LO
    cmp #$5A
    bne !no_reu+
    lda REU_C64_HI
    cmp #$A5
    bne !no_reu+

    // Stash 2-byte signature from reu_probe_src -> REU $000000 (immediate DMA)
    lda #<reu_probe_src
    sta REU_C64_LO
    lda #>reu_probe_src
    sta REU_C64_HI
    lda #$00
    sta REU_ADDR_LO
    sta REU_ADDR_MID
    sta REU_ADDR_HI
    lda #$02
    sta REU_LEN_LO
    lda #$00
    sta REU_LEN_HI
    sta REU_CTRL
    lda #$90            // Execute immediately, C64 -> REU
    sta REU_COMMAND

    // Clear receive buffer and fetch back from REU $000000 -> reu_probe_dst
    lda #$00
    sta reu_probe_dst
    sta reu_probe_dst + 1
    lda #<reu_probe_dst
    sta REU_C64_LO
    lda #>reu_probe_dst
    sta REU_C64_HI
    lda #$00
    sta REU_ADDR_LO
    sta REU_ADDR_MID
    sta REU_ADDR_HI
    lda #$02
    sta REU_LEN_LO
    lda #$00
    sta REU_LEN_HI
    lda #$91            // Execute immediately, REU -> C64
    sta REU_COMMAND

    lda reu_probe_dst
    cmp #$4D            // 'M'
    bne !no_reu+
    lda reu_probe_dst + 1
    cmp #$55            // 'U'
    bne !no_reu+
    lda #$01
    sta reu_present
!no_reu:
    rts

// ----------------------------------------------------------------------------
// detect_turbo: Counts loop iterations across 8 raster lines ($60 -> $68).
// At stock 1 MHz (~63 cycles/line), ~32-45 iterations complete; >80 = Turbo!
// ----------------------------------------------------------------------------
detect_turbo:
    lda #$00
    sta turbo_detected
    sta turbo_count_lo
    sta turbo_count_hi

    // Wait for raster line $60 (safe mid-screen, no $D011 bit 7 ambiguity)
    lda #$60
!sync_start:
    cmp VIC_RASTER
    bne !sync_start-

!count_loop:
    inc turbo_count_lo
    bne !no_hi+
    inc turbo_count_hi
!no_hi:
    lda VIC_RASTER
    cmp #$68
    bcc !count_loop-

    lda turbo_count_hi
    bne !is_turbo+
    lda turbo_count_lo
    cmp #$50            // > 80 iterations across 8 lines => > 1 MHz Turbo
    bcc !is_1mhz+
!is_turbo:
    lda #$01
    sta turbo_detected
!is_1mhz:
    rts

clear_screen:
    ldx #$00
    lda #$20
!clr:
    sta SCREEN_RAM,x
    sta SCREEN_RAM + $100,x
    sta SCREEN_RAM + $200,x
    sta SCREEN_RAM + $2E8,x
    lda #$0E
    sta COLOR_RAM,x
    sta COLOR_RAM + $100,x
    sta COLOR_RAM + $200,x
    sta COLOR_RAM + $2E8,x
    lda #$20
    inx
    bne !clr-
    rts

draw_status_banner:
    ldx #$00
!hdr:
    lda txt_header,x
    beq !draw_reu+
    sta SCREEN_RAM + 42,x
    lda #$01
    sta COLOR_RAM + 42,x
    inx
    bne !hdr-

!draw_reu:
    ldx #$00
    lda reu_present
    bne !reu_yes+
!reu_no:
    lda txt_reu_none,x
    beq !draw_turbo+
    sta SCREEN_RAM + 122,x
    lda #$07
    sta COLOR_RAM + 122,x
    inx
    bne !reu_no-
!reu_yes:
    lda txt_reu_ok,x
    beq !draw_turbo+
    sta SCREEN_RAM + 122,x
    lda #$05
    sta COLOR_RAM + 122,x
    inx
    bne !reu_yes-

!draw_turbo:
    ldx #$00
    lda turbo_detected
    bne !turbo_yes+
!turbo_no:
    lda txt_cpu_1mhz,x
    beq !done+
    sta SCREEN_RAM + 162,x
    lda #$03
    sta COLOR_RAM + 162,x
    inx
    bne !turbo_no-
!turbo_yes:
    lda txt_cpu_turbo,x
    beq !done+
    sta SCREEN_RAM + 162,x
    lda #$0D
    sta COLOR_RAM + 162,x
    inx
    bne !turbo_yes-
!done:
    rts

// --- Runtime State & Strings ---
reu_present:    .byte $00
turbo_detected: .byte $00
turbo_count_lo: .byte $00
turbo_count_hi: .byte $00
frame_counter:  .byte $00
reu_probe_src:  .byte $4D, $55
reu_probe_dst:  .byte $00, $00

.encoding "screencode_upper"
txt_header:    .text "MADE FOR U(LTIMATE) - C64U STUDIO"
               .byte $00
txt_reu_ok:    .text "REU: DETECTED (C64U ENHANCED MODE)"
               .byte $00
txt_reu_none:  .text "REU: NOT PRESENT (STOCK 64K MODE) "
               .byte $00
txt_cpu_turbo: .text "CPU: C64U TURBO DETECTED (LOCKED) "
               .byte $00
txt_cpu_1mhz:  .text "CPU: STOCK 1 MHZ COMPATIBLE MODE  "
               .byte $00
"""

_MADE_FOR_U_MANIFEST = '''"""
{title} — Made For U(ltimate) build manifest (load in C64U Studio and press F7).

Targets Commodore 64 Ultimate enhancements (REU + optional Turbo registers)
while validating 1 MHz stock compatibility via `CHECK_1MHZ = True`.
"""
TITLE = "{title}"
CHECK_1MHZ = True
TITLE_CONFIG = {{
    "video_standard": "PAL",
    "sid_model": "6581",
    "joystick_port": 2,
    "cpu_speed_mhz": 1,
    "turbo_control": "U64 Turbo Registers",
    "badline_timing": True,
    "reu_enabled": True,
    "reu_size": "512 KB",
    "cartridge_preference": "Auto",
}}
STEPS = [
    ("asm", "{stem}.asm"),
]
'''

_SPRITES = '''"""
{title} sprite bank - build with F7: writes sprites.asm for the game to #import.

Multicolor cells:  .  transparent   K  $D025 (MC0)   F  sprite colour   G  $D026 (MC1)
Each frame is 21 rows of 12 cells.
"""
from sprite_tool import Sprite

TITLE = "{title}"
MC0 = 0     # black
MC1 = 1     # white

SHIP = [
    "............",
    ".....KK.....",
    ".....GG.....",
    "....KFFK....",
    "....KFFK....",
    "...KFGGFK...",
    "...KFGGFK...",
    "..KFFGGFFK..",
    "..KFFFFFFK..",
    ".KFFFFFFFFK.",
    ".KFFKFFKFFK.",
    "KFFK.KK.KFFK",
    "KFK......KFK",
    "KK........KK",
    "............",
    "............",
    "............",
    "............",
    "............",
    "............",
    "............",
]


def ship():
    return [Sprite("SHIP", "ship", SHIP, color=7)]


# (name in the game: SPR_SHIP, title, function returning the frames)
GROUPS = [("SHIP", "Player ship", ship)]
'''

_TILESET = '''"""
{title} tileset - build with F7: writes a charset, tile tables and a map, and opens a review page.

Multicolor pixels:  .  $D021   ,  $D022   #  $D023   o  colour RAM (the tile's colour)
A tile is 16 rows of 8 pixels (2x2 characters).
"""
TITLE = "{title}"
BLACK, WHITE, RED, CYAN, PURPLE, GREEN, BLUE, YELLOW = range(8)
BG = (0, 9, 8)      # $D021, $D022, $D023

SKY = ["........"] * 16
GROUND = [
    "oooooooo", "oo,ooooo", "oooooo,o", "o,oooooo",
    "ooooo,oo", "oooooooo", ",ooooooo", "oooo,ooo",
] * 2

# (name, art, colour, flags: yours to define, the game reads them from tile_flags)
TILES = [
    ("SKY", SKY, BLUE, 0),
    ("GROUND", GROUND, GREEN, 1),
]
LEGEND = {{".": "SKY", "#": "GROUND"}}
MAP = [
    "................",
    "................",
    ".......##.......",
    "################",
]
'''

_KOALA = '''"""
{title} screen - build with F7: writes a Koala bitmap, 160 x 100 pixels.

Each 4x4 pixel cell can hold the background and three other colours; the tool
fixes any cell that breaks the rule and reports it.
"""
from koala_tool import BLUE, WHITE, YELLOW, small_text

OUTPUT = "{stem}"
BG = BLUE


def compose(cv):
    small_text(cv, "{title}", 40, 40, YELLOW)
    small_text(cv, "PRESS FIRE", 44, 60, WHITE)
'''

_SONG = '''"""
{title} song - build with F7: writes the music data and a .sid. F5 plays it on the C64U.

One pattern row = one sixteenth note at the driver's fixed 125 BPM.
"""
TITLE = "{title}"
ASM = "music.asm"
SID = dict(name="{title}", author="", released="", file="{stem}.sid")

INSTRUMENTS = {{
    "lead": dict(ad=0x37, sr=0xA8, pw=0x0500, pws=0x30, vib=1, wave=[(0x41, 0)], loop=None),
    "bass": dict(ad=0x05, sr=0x88, pw=0x0300, pws=0x20, vib=0, wave=[(0x41, 0)], loop=None),
}}

# (instrument, note or None for a rest, rows)
PATTERNS = {{
    "melody": [("lead", "C5", 4), ("lead", "E5", 4), ("lead", "G5", 4), ("lead", "E5", 4)],
    "bassline": [("bass", "C3", 8), ("bass", "G2", 8)],
    "rest": [("lead", None, 16)],
}}

# one (sequence of patterns, position to loop back to) per voice
ORDERS = [
    (["melody"], 0),
    (["bassline"], 0),
    (["rest"], 0),
]
FILTER_CUTOFF = 0x60
FILTER_ROUTING = 0x00
SIM_FRAMES = 300
'''

_MUSIC_ASM = """// Music block: driver + song. music_init = $1000, music_play = $1003.
#import "music_config.asm"

* = $1000 "Music"
#import "{driver}"
#import "music_data.asm"
"""

_LEVELS = '''"""
{title} levels - build with F7: writes tables for the game to #import, and a review page.

Each level is a dict. TABLES turns a key into one byte per level.
"""
TITLE = "{title}"


def level(n):
    return {{"speed": 1 + n // 2, "enemies": min(2 + n, 8)}}


LEVELS = [level(n) for n in range(10)]
TABLES = [("lv_speed", "speed"), ("lv_enemies", "enemies")]


def CHECK(levels):
    assert all(a["enemies"] <= b["enemies"] for a, b in zip(levels, levels[1:])), "levels must not get easier"
'''

_MANIFEST = '''"""
{title} build manifest. F7 runs these steps in order, F5 also runs the game on the C64U.

Each step is (tool, path relative to this file). Tools: sprites, tileset, isotiles, koala,
song, levels, asm, and hyperload (after asm, with the .prg as its path) for a fast tape.
Check the game for engine bugs with GAME CHECK (or build_tool.py --check 1500); set
CHECK_INPUT = "check.json" to give it an input script that gets past your title screen.
Set TITLE_CONFIG to customize the C64 Ultimate 1.2.1 per-title .cfg written with each build.
"""
TITLE = "{title}"
TITLE_CONFIG = {{"video_standard": "PAL", "sid_model": "6581", "joystick_port": 2}}
STEPS = [
{steps}]
'''

_ISOTILES = '''"""
{title} isometric terrain - build with F7: writes a charset, character lookup
tables and a staggered isometric map, and opens a review page.

32x16 pixel diamonds in staggered rows (odd rows shifted 16 px right).
Pixels: "." $D021, "," $D022, "#" $D023, 0..7 colour RAM colour.
surface(lx, ly) / deco(lx, ly): lx, ly = offset from the diamond's centre.
Higher "elev" diamonds show cliff faces (left, right) over lower ones.
"""
TITLE = "{title}"
BLACK, WHITE, RED, CYAN, PURPLE, GREEN, BLUE, YELLOW = range(8)
BG = (6, 7, 0)      # $D021 sea blue, $D022 sand yellow, $D023 black
ISO_W, ISO_H = 16, 64


def water(lx, ly):
    return CYAN if ly == 2.5 and -7 <= lx <= -1 else "."


def sand(lx, ly):
    return ","


def grass(lx, ly):
    return "#" if (lx, ly) in ((-5, 0.5), (7, -2.5)) else GREEN


def tree(lx, ly):
    if (lx / 9) ** 2 + ((ly + 4) / 3.5) ** 2 <= 1:
        return GREEN if ly < -4 else "#"
    if abs(lx) <= 1 and -1 <= ly <= 3:
        return "#"
    return None


# (the first terrain also fills the map margins)
TERRAINS = [
    dict(name="SEA", elev=0, flags=0, surface=water, face=("#", "#")),
    dict(name="SAND", elev=2, flags=1, surface=sand, face=(RED, "#")),
    dict(name="GRASS", elev=4, flags=1, surface=grass, face=(RED, "#")),
    dict(name="TREES", elev=4, flags=1, surface=grass, deco=tree, face=(RED, "#")),
]


def TERRAIN_AT(i, j):
    """Terrain of diamond i in row j; its centre is at (32*i + 16*(j & 1), 8*j)."""
    x, y = 32 * i + 16 * (j & 1), 8 * j
    d = ((x - 256) / 200) ** 2 + ((y - 256) / 160) ** 2
    if d < 0.35:
        return "TREES" if (i + j) % 3 == 0 else "GRASS"
    if d < 0.6:
        return "GRASS"
    if d < 0.85:
        return "SAND"
    return "SEA"
'''

_TEMPLATES = {"sprites": _SPRITES, "tileset": _TILESET, "isotiles": _ISOTILES, "koala": _KOALA, "song": _SONG, "levels": _LEVELS}


def _top_level_names(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.FunctionDef):
            names.add(node.name)
    return names


def classify_source(source: str) -> str:
    """The kind of .py file, from the names it defines. The file is not run."""
    try:
        names = _top_level_names(source)
    except (SyntaxError, ValueError):
        return "python"
    if "STEPS" in names:
        return "build"
    if "GROUPS" in names:
        return "sprites"
    if "LEVELS" in names:
        return "levels"
    if "PATTERNS" in names and "ORDERS" in names:
        return "song"
    if "TILES" in names:
        return "tileset"
    if "TERRAINS" in names and "TERRAIN_AT" in names:
        return "isotiles"
    if "compose" in names:
        return "koala"
    return "python"


def classify_file(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".asm", ".s"):
        return "asm"
    if ext in (".c", ".cpp", ".cc", ".cxx", ".h"):
        return "c"
    if ext in (".bas", ".pbas"):
        return "basic"
    if ext != ".py":
        return ext.lstrip(".")
    if path.name.lower() == "build.py":
        return "build"
    try:
        return classify_source(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return "python"


def find_manifest(path: Path) -> Optional[Path]:
    """The build.py of the project this file belongs to, looking upward from it."""
    for folder in path.resolve().parents:
        candidate = folder / "build.py"
        if candidate.is_file() and classify_file(candidate) == "build":
            return candidate
        if folder.name == "game_dev" or (folder / ".git").exists():
            return None
    return None


def _title(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 ]+", " ", name).strip().upper() or "UNTITLED"


def _manifest_text(title: str, steps: list[tuple[str, str]]) -> str:
    lines = "".join(f'    ("{tool}", "{rel}"),\n' for tool, rel in steps)
    return _MANIFEST.format(title=title, steps=lines)


def scan_steps(folder: Path) -> list[tuple[str, str]]:
    """Build steps for what is already in a folder: assets first, then the main program."""
    found: list[tuple[int, str, str]] = []
    mains: list[str] = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(folder).as_posix()
        kind = classify_file(path)
        if kind in BUILD_ORDER:
            found.append((BUILD_ORDER[kind], kind, rel))
        elif kind == "asm" and "BasicUpstart" in path.read_text(encoding="utf-8", errors="replace"):
            mains.append(rel)
    steps = [(kind, rel) for _, kind, rel in sorted(found)]
    # the file named after the folder is the game; otherwise the first one found
    named = [m for m in mains if Path(m).stem.lower() == folder.name.lower()]
    main = (named or mains or [None])[0]
    if main:
        steps.append(("asm", main))
    return steps


def create_manifest(folder: Path) -> Path:
    """Write a build.py for an existing folder from what is in it. An existing one is kept."""
    manifest = folder / "build.py"
    if not manifest.exists():
        manifest.write_text(_manifest_text(_title(folder.name), scan_steps(folder)), encoding="utf-8")
    return manifest


def create_game(name: str, games_dir: Path) -> Path:
    """Start a game: a folder with a build.py and a program that runs. Returns the build.py."""
    stem = re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_")
    if not stem:
        raise ValueError("the game needs a name with letters or digits in it")
    folder = games_dir / stem
    if folder.exists():
        raise FileExistsError(f"{folder} already exists")
    folder.mkdir(parents=True)
    (folder / f"{stem}.asm").write_text(NEW_ASM_TEMPLATE, encoding="utf-8")
    manifest = folder / "build.py"
    manifest.write_text(_manifest_text(_title(name), [("asm", f"{stem}.asm")]), encoding="utf-8")
    return manifest


def create_made_for_u_game(name: str, games_dir: Path) -> Path:
    """
    Start a Made For U(ltimate) game project with runtime REU & Turbo detection,
    a per-title `TITLE_CONFIG`, and `CHECK_1MHZ = True` 1 MHz compatibility validation.
    """
    stem = re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_")
    if not stem:
        raise ValueError("the game needs a name with letters or digits in it")
    folder = games_dir / stem
    if folder.exists():
        raise FileExistsError(f"{folder} already exists")
    folder.mkdir(parents=True)
    (folder / f"{stem}.asm").write_text(MADE_FOR_U_ASM_TEMPLATE, encoding="utf-8")
    manifest = folder / "build.py"
    manifest.write_text(
        _MADE_FOR_U_MANIFEST.format(title=_title(name), stem=stem),
        encoding="utf-8",
    )
    return manifest


def add_step(manifest: Path, tool: str, target: Path) -> bool:
    """Add a step to a build.py ahead of the assembly step. False if it was already there."""
    rel = Path(os.path.relpath(target, manifest.parent)).as_posix()
    text = manifest.read_text(encoding="utf-8")
    if f'"{rel}"' in text:
        return False
    line = f'    ("{tool}", "{rel}"),\n'
    asm = re.search(r'^[ \t]*\("asm",', text, re.MULTILINE)
    end = asm or re.search(r"^\]", text, re.MULTILINE)
    if end is None:
        raise ValueError(f"no STEPS list found in {manifest}")
    manifest.write_text(text[:end.start()] + line + text[end.start():], encoding="utf-8")
    return True


def _driver_import(folder: Path) -> str:
    driver = tools_root() / "tools" / "sid" / "sid_player.asm"
    try:
        return Path(os.path.relpath(driver, folder)).as_posix()
    except ValueError:      # another drive on Windows
        return driver.as_posix()


def create_definition(kind: str, path: Path) -> Path:
    """Write a starter file of this kind that builds as it stands, and any file it needs."""
    if path.exists():
        raise FileExistsError(f"{path} already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_TEMPLATES[kind].format(title=_title(path.stem), stem=path.stem), encoding="utf-8")
    if kind == "song":
        music = path.parent / "music.asm"
        if not music.exists():
            music.write_text(_MUSIC_ASM.format(driver=_driver_import(path.parent)), encoding="utf-8")
    return path
