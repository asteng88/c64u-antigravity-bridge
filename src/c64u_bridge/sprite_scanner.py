"""
Game Sprite Auto-Finder & Round-Trip Code Re-Inserter for C64U Studio.

Scans C64 game source files (KickAssembler/ACME `.asm`, Oscar64/CC65 `.c`/`.h`, and
Python sprite art `.py`) to automatically discover single sprites and multi-frame
animation groups, decode them into `MultiPlatformSpriteFrame` sequences for visual
editing in Sprite Studio, and precisely re-insert edited pixels, colors, and added/removed
animation frames back into the exact source locations without disturbing surrounding code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .sprite import MultiPlatformSpriteFrame


# =============================================================================
# Data Models
# =============================================================================

@dataclass
class ByteFormatStyle:
    """Captured formatting style of an existing byte block so re-insertion matches the file."""

    directive: str = ".byte"     # ".byte" or "!byte"
    radix: str = "hex"           # "hex" ($xx) or "bin" (%xxxxxxxx)
    uppercase_hex: bool = True   # $0A vs $0a
    bytes_per_line: int = 16     # 16 (sprite_tool) or 3 (row-by-row)
    indent: str = "    "
    row_comments: bool = False


@dataclass
class FrameSpanInfo:
    """Exact source span and metadata for one 64-byte sprite block."""

    label: str
    start_offset: int            # Start char offset of the frame data (or label+data)
    end_offset: int              # End char offset
    data_start_offset: int       # Start of first .byte / value line
    data_end_offset: int         # End of last .byte / value line
    raw_bytes: bytes
    color: int = 1               # Main sprite color ($D027)
    multicolor: bool = True
    bank_index: Optional[int] = None
    comment_header: str = ""
    style: ByteFormatStyle = field(default_factory=ByteFormatStyle)
    ascii_chars: Tuple[str, str, str, str] = (".", "K", "F", "G")
    # For decompiled/address-tagged `.byte ... // $XXXX` dumps: exact per-byte (start, end, upper_hex)
    byte_spans: List[Tuple[int, int, bool]] = field(default_factory=list)
    base_address: Optional[int] = None


@dataclass
class DiscoveredSpriteGroup:
    """A single sprite or multi-frame animation sequence discovered in game code."""

    group_id: str
    name: str
    format_kind: str             # "asm_bank_group", "asm_labeled_frames", "asm_addr_dump", "c_array", "py_ascii_list"
    source_kind: str             # "editor_buffer" or "file"
    file_path: Optional[Path]
    mode: str                    # "multicolor" or "hires"
    width: int = 24
    height: int = 21
    mc1: int = 0                 # $D025 shared multicolor 1
    mc2: int = 1                 # $D026 shared multicolor 2
    bg_color: int = 0            # $D021 background
    frames: List[MultiPlatformSpriteFrame] = field(default_factory=list)
    frame_spans: List[FrameSpanInfo] = field(default_factory=list)
    group_start_offset: int = 0
    group_end_offset: int = 0
    line_number: int = 1
    # Optional metadata for sprite_tool.py bank files (sprites.asm)
    bank_const_name: Optional[str] = None
    bank_start_index: int = 0
    bank_colours_span: Optional[Tuple[int, int]] = None
    bank_mc_span: Optional[Tuple[int, int]] = None

    @property
    def frame_count(self) -> int:
        return len(self.frames)

    def source_label(self) -> str:
        if self.source_kind == "editor_buffer":
            return f"Active Editor (L{self.line_number})"
        if self.file_path is not None:
            return f"{self.file_path.name} (L{self.line_number})"
        return f"Line {self.line_number}"


# =============================================================================
# Byte / Pixel Decoding & Formatting Helpers
# =============================================================================

def decode_c64_64bytes(
    raw: bytes,
    *,
    mode: str = "multicolor",
    color: int = 1,
    mc1: int = 0,
    mc2: int = 1,
    bg_color: int = 0,
    name: str = "frame_0",
) -> MultiPlatformSpriteFrame:
    """Decode 63 or 64 bytes of C64 VIC-II sprite data into a `MultiPlatformSpriteFrame`."""
    data = bytes(raw[:64]) + bytes(max(0, 64 - len(raw)))
    norm_mode = "multicolor" if mode == "multicolor" else "hires"
    slots = [bg_color & 0x0F, mc1 & 0x0F, color & 0x0F, mc2 & 0x0F] if norm_mode == "multicolor" else [bg_color & 0x0F, color & 0x0F]
    frame = MultiPlatformSpriteFrame(
        platform="c64",
        mode=norm_mode,
        width=24,
        height=21,
        name=name,
        color_slots=slots,
    )
    for y in range(21):
        for bi in range(3):
            b = data[y * 3 + bi]
            if norm_mode == "multicolor":
                for p in range(4):
                    val = (b >> ((3 - p) * 2)) & 0x03
                    frame.set_pixel(bi * 8 + p * 2, y, val)
            else:
                for bit in range(8):
                    if b & (1 << (7 - bit)):
                        frame.set_pixel(bi * 8 + bit, y, 1)
    return frame


def _parse_asm_byte_token(tok: str) -> Optional[int]:
    s = tok.strip()
    if not s:
        return None
    try:
        if s.startswith("$"):
            val = int(s[1:], 16)
        elif s.startswith("0x") or s.startswith("0X"):
            val = int(s[2:], 16)
        elif s.startswith("%"):
            val = int(s[1:], 2)
        elif s.startswith("0b") or s.startswith("0B"):
            val = int(s[2:], 2)
        else:
            val = int(s, 10)
        return val & 0xFF
    except ValueError:
        return None


def _strip_asm_comment(line: str) -> str:
    for sep in ("//", ";"):
        idx = line.find(sep)
        if idx != -1:
            line = line[:idx]
    return line


def _format_c64_bytes_block(raw64: bytes, style: ByteFormatStyle) -> str:
    data = bytes(raw64[:64]) + bytes(max(0, 64 - len(raw64)))
    lines: List[str] = []

    def _fmt_val(b: int) -> str:
        if style.radix == "bin":
            return f"%{b:08b}"
        return f"${b:02X}" if style.uppercase_hex else f"${b:02x}"

    if style.bytes_per_line == 3:
        for y in range(21):
            b0, b1, b2 = data[y * 3 : y * 3 + 3]
            sep = ", "
            row_str = f"{style.indent}{style.directive} {_fmt_val(b0)}{sep}{_fmt_val(b1)}{sep}{_fmt_val(b2)}"
            if style.row_comments:
                cmt_prefix = ";" if style.directive == "!byte" else "//"
                row_str += f" {cmt_prefix} row {y:2d}"
            lines.append(row_str)
        pad_cmt = (" ; pad" if style.directive == "!byte" else " // pad") if style.row_comments else ""
        lines.append(f"{style.indent}{style.directive} {_fmt_val(data[63])}{pad_cmt}")
    else:
        bpl = max(1, style.bytes_per_line)
        sep = "," if bpl >= 16 else ", "
        for i in range(0, 64, bpl):
            chunk = data[i : i + bpl]
            lines.append(f"{style.indent}{style.directive} " + sep.join(_fmt_val(b) for b in chunk))
    return "\n".join(lines)


def _line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, max(0, offset)) + 1


# =============================================================================
# 1. KickAssembler / ACME `.asm` Sprite Scanner
# =============================================================================

_BYTE_DIR_RE = re.compile(r"^([ \t]*)(\.byte|\.by|!byte|!by)\s+(.+)$", re.IGNORECASE)
_LABEL_LINE_RE = re.compile(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*):[ \t]*(?:(?://|;).*)?$")
_ACME_LABEL_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)[ \t]*(?:;.*)?$")
_SPR_CONST_RE = re.compile(
    r"^[ \t]*\.const\s+(SPR_[A-Za-z0-9_]+)\s*=\s*(\d+)(?:[ \t]*//[ \t]*(\d+)\s*frames?)?",
    re.IGNORECASE,
)
_MC_HEADER_RE = re.compile(r"\$D025\s*=\s*(\d+)[^$\n]*\$D026\s*=\s*(\d+)", re.IGNORECASE)
_LDA_IMM_LINE_RE = re.compile(r"^[ \t]*lda[ \t]+#(?:\$([0-9a-fA-F]{1,2})|(\d+))[ \t]*$", re.IGNORECASE)
_STA_REG_LINE_RE = re.compile(r"^[ \t]*sta[ \t]+\$([0-9a-fA-F]{4})[ \t]*$", re.IGNORECASE)
_A_CLOBBER_RE = re.compile(
    r"^[ \t]*(?:lda|txa|tya|pla|and|ora|eor|adc|sbc|lsr|asl|rol|ror|jsr|rts|rti|jmp|bne|beq|bpl|bmi|bcc|bcs)\b",
    re.IGNORECASE,
)
_ADDR_BYTE_LINE_RE = re.compile(
    r"^[ \t]*(?:\.byte|\.by|!byte|!by)[ \t]+(.+?)[ \t]*(?://|;)[ \t]*\$([0-9a-fA-F]{4})(?:[^0-9a-fA-F]|$)",
    re.IGNORECASE,
)
_BYTE_TOKEN_RE = re.compile(r"\$[0-9a-fA-F]{1,2}|%[01]{8}|0[xX][0-9a-fA-F]{1,2}|\b\d+\b")


def _extract_vic_register_hints(text: str) -> Dict[str, Any]:
    """
    Scan assembly code for immediate `lda #$xx` -> `sta $d0xx` VIC-II setup writes.
    Handles multi-space decompiled formatting, trailing comments, and chained `sta` writes
    (e.g. `lda #$00` -> `sta $d020` -> `sta $d021`).
    """
    regs: Dict[str, Optional[int]] = {
        "d018": None,
        "d01c": None,
        "d020": None,
        "d021": None,
        "d025": None,
        "d026": None,
        "d027": None,
    }
    explicit_spr_ptrs: set[int] = set()

    m_hdr = _MC_HEADER_RE.search(text)
    if m_hdr:
        regs["d025"] = int(m_hdr.group(1)) & 0x0F
        regs["d026"] = int(m_hdr.group(2)) & 0x0F

    last_lda: Optional[int] = None
    for raw_ln in text.splitlines():
        code = _strip_asm_comment(raw_ln).strip()
        if not code:
            continue
        if code.endswith(":"):
            last_lda = None
            continue
        m_lda = _LDA_IMM_LINE_RE.match(code)
        if m_lda:
            val = int(m_lda.group(1), 16) if m_lda.group(1) else int(m_lda.group(2))
            last_lda = val & 0xFF
            continue
        m_sta = _STA_REG_LINE_RE.match(code)
        if m_sta and last_lda is not None:
            reg = m_sta.group(1).lower()
            if reg in regs and regs[reg] is None:
                regs[reg] = last_lda
            elif reg in ("07f8", "07f9", "07fa", "07fb", "07fc", "07fd", "07fe", "07ff"):
                explicit_spr_ptrs.add(last_lda)
            continue
        if _A_CLOBBER_RE.match(code):
            last_lda = None

    return {"regs": regs, "explicit_spr_ptrs": explicit_spr_ptrs}


def _extract_vic_color_hints(text: str) -> Tuple[int, int, int, int]:
    """Extract (bg, mc1, main, mc2) color hints from ASM comments or VIC-II register loads."""
    info = _extract_vic_register_hints(text)
    regs = info["regs"]
    bg = (regs["d021"] & 0x0F) if regs["d021"] is not None else 0
    mc1 = (regs["d025"] & 0x0F) if regs["d025"] is not None else 0
    mc2 = (regs["d026"] & 0x0F) if regs["d026"] is not None else 1
    main_c = (regs["d027"] & 0x0F) if regs["d027"] is not None else 1
    return bg, mc1, main_c, mc2


def _parse_byte_table_after_label(text: str, label_name: str) -> Tuple[List[int], Optional[Tuple[int, int]]]:
    """Parse all contiguous `.byte` values immediately following `label_name:` and return (values, (start, end))."""
    m = re.search(rf"^[ \t]*{re.escape(label_name)}:[ \t]*(?://.*)?$", text, re.MULTILINE)
    if not m:
        return [], None
    pos = m.end()
    if pos < len(text) and text[pos : pos + 2] == "\r\n":
        pos += 2
    elif pos < len(text) and text[pos : pos + 1] == "\n":
        pos += 1

    vals: List[int] = []
    start_off: Optional[int] = None
    end_off: int = pos
    cur = pos
    while cur < len(text):
        nl = text.find("\n", cur)
        line_end = len(text) if nl == -1 else nl
        raw_line = text[cur:line_end].rstrip("\r")
        bm = _BYTE_DIR_RE.match(_strip_asm_comment(raw_line))
        if not bm:
            if not raw_line.strip():
                cur = line_end + 1 if nl != -1 else len(text)
                if start_off is None:
                    continue
            break
        if start_off is None:
            start_off = cur
        for part in bm.group(3).split(","):
            v = _parse_asm_byte_token(part)
            if v is not None:
                vals.append(v)
        end_off = line_end
        cur = line_end + 1 if nl != -1 else len(text)
    if start_off is None:
        return [], None
    return vals, (start_off, end_off)


def _detect_line_style(raw_line: str, byte_count_in_line: int) -> ByteFormatStyle:
    stripped = _strip_asm_comment(raw_line)
    bm = _BYTE_DIR_RE.match(stripped)
    indent = bm.group(1) if bm else "    "
    directive = bm.group(2) if bm else ".byte"
    body = bm.group(3) if bm else ""
    radix = "bin" if "%" in body else "hex"
    upper = any(ch in "ABCDEF" for ch in body) or not any(ch in "abcdef" for ch in body)
    has_cmt = ("//" in raw_line) or (";" in raw_line)
    return ByteFormatStyle(
        directive=directive,
        radix=radix,
        uppercase_hex=upper,
        bytes_per_line=3 if byte_count_in_line == 3 else (16 if byte_count_in_line >= 12 else 8),
        indent=indent,
        row_comments=has_cmt and byte_count_in_line == 3,
    )


def _scan_sprite_tool_bank(
    text: str,
    *,
    source_kind: str,
    file_path: Optional[Path],
) -> List[DiscoveredSpriteGroup]:
    """Detect `sprite_tool.py` sprite banks (`sprite_bank:` + `.const SPR_*` + colour/mc tables)."""
    m_bank = re.search(r"^[ \t]*sprite_bank:[ \t]*(?://.*)?$", text, re.MULTILINE)
    if not m_bank:
        return []

    bg, mc1, default_main, mc2 = _extract_vic_color_hints(text)
    colours_table, colours_span = _parse_byte_table_after_label(text, "sprite_colours")
    mc_table, mc_span = _parse_byte_table_after_label(text, "sprite_multicolor")

    # Parse `.const SPR_<NAME> = <idx> // <count> frames`
    const_defs: List[Tuple[str, int, Optional[int]]] = []
    for line in text[: m_bank.start()].splitlines():
        cm = _SPR_CONST_RE.match(line)
        if cm:
            cname = cm.group(1)
            if cname.upper() == "SPR_COUNT":
                continue
            idx = int(cm.group(2))
            cnt = int(cm.group(3)) if cm.group(3) else None
            const_defs.append((cname, idx, cnt))
    const_defs.sort(key=lambda item: item[1])

    # Walk all 64-byte sprite blocks under `sprite_bank:`
    cur = m_bank.end()
    if cur < len(text) and text[cur : cur + 2] == "\r\n":
        cur += 2
    elif cur < len(text) and text[cur : cur + 1] == "\n":
        cur += 1

    frame_spans: List[FrameSpanInfo] = []
    cur_bytes: List[int] = []
    block_start: Optional[int] = None
    data_start: Optional[int] = None
    pending_comment = ""
    pending_comment_start: Optional[int] = None
    block_style: Optional[ByteFormatStyle] = None

    while cur < len(text):
        nl = text.find("\n", cur)
        line_end = len(text) if nl == -1 else nl
        raw_line = text[cur:line_end].rstrip("\r")
        stripped = raw_line.strip()

        if not stripped:
            cur = line_end + 1 if nl != -1 else len(text)
            continue

        # Comment line preceding a sprite block (`//   0  HELI N-0`)
        if stripped.startswith("//") or stripped.startswith(";"):
            if not cur_bytes:
                pending_comment = stripped
                pending_comment_start = cur
            cur = line_end + 1 if nl != -1 else len(text)
            continue

        # Stop if a new top-level label or origin directive appears
        if _LABEL_LINE_RE.match(raw_line) or stripped.startswith("* =") or stripped.startswith(".pc"):
            break

        bm = _BYTE_DIR_RE.match(_strip_asm_comment(raw_line))
        if not bm:
            break

        line_vals = [v for part in bm.group(3).split(",") if (v := _parse_asm_byte_token(part)) is not None]
        if not line_vals:
            break

        if data_start is None:
            data_start = cur
            block_start = pending_comment_start if pending_comment_start is not None else cur
            block_style = _detect_line_style(raw_line, len(line_vals))

        cur_bytes.extend(line_vals)
        if len(cur_bytes) >= 64:
            f_idx = len(frame_spans)
            raw64 = bytes(cur_bytes[:64])
            col = colours_table[f_idx] if f_idx < len(colours_table) else default_main
            if col == 0xFF:
                col = default_main or 7
            is_mc = bool(mc_table[f_idx]) if f_idx < len(mc_table) else True
            # Derive readable frame name from `//   0  HELI N-0`
            cmt_clean = re.sub(r"^(?://|;)\s*\d*\s*", "", pending_comment).strip()
            lbl = cmt_clean or f"sprite_{f_idx}"
            frame_spans.append(
                FrameSpanInfo(
                    label=lbl,
                    start_offset=block_start if block_start is not None else cur,
                    end_offset=line_end,
                    data_start_offset=data_start,
                    data_end_offset=line_end,
                    raw_bytes=raw64,
                    color=col & 0x0F,
                    multicolor=is_mc,
                    bank_index=f_idx,
                    comment_header=pending_comment,
                    style=block_style or ByteFormatStyle(),
                )
            )
            cur_bytes = cur_bytes[64:]
            block_start = None
            data_start = None
            pending_comment = ""
            pending_comment_start = None
            block_style = None

        cur = line_end + 1 if nl != -1 else len(text)

    if not frame_spans:
        return []

    total = len(frame_spans)
    groups: List[DiscoveredSpriteGroup] = []

    if const_defs:
        for i, (cname, start_idx, explicit_cnt) in enumerate(const_defs):
            if start_idx >= total:
                continue
            if explicit_cnt is not None and explicit_cnt > 0:
                end_idx = min(total, start_idx + explicit_cnt)
            elif i + 1 < len(const_defs):
                end_idx = min(total, const_defs[i + 1][1])
            else:
                end_idx = total
            if end_idx <= start_idx:
                continue
            sub_spans = frame_spans[start_idx:end_idx]
            is_mc_group = any(s.multicolor for s in sub_spans)
            mode = "multicolor" if is_mc_group else "hires"
            frames = [
                decode_c64_64bytes(
                    sp.raw_bytes,
                    mode="multicolor" if sp.multicolor else "hires",
                    color=sp.color,
                    mc1=mc1,
                    mc2=mc2,
                    bg_color=bg,
                    name=sp.label,
                )
                for sp in sub_spans
            ]
            clean_name = cname[4:] if cname.upper().startswith("SPR_") else cname
            groups.append(
                DiscoveredSpriteGroup(
                    group_id=f"bank:{cname}:{start_idx}",
                    name=clean_name,
                    format_kind="asm_bank_group",
                    source_kind=source_kind,
                    file_path=file_path,
                    mode=mode,
                    mc1=mc1,
                    mc2=mc2,
                    bg_color=bg,
                    frames=frames,
                    frame_spans=sub_spans,
                    group_start_offset=sub_spans[0].start_offset,
                    group_end_offset=sub_spans[-1].end_offset,
                    line_number=_line_number_at(text, sub_spans[0].start_offset),
                    bank_const_name=cname,
                    bank_start_index=start_idx,
                    bank_colours_span=colours_span,
                    bank_mc_span=mc_span,
                )
            )
    else:
        # No `.const SPR_*` table: expose all sprites in `sprite_bank` as one animation group
        is_mc_group = any(s.multicolor for s in frame_spans)
        mode = "multicolor" if is_mc_group else "hires"
        frames = [
            decode_c64_64bytes(
                sp.raw_bytes,
                mode="multicolor" if sp.multicolor else "hires",
                color=sp.color,
                mc1=mc1,
                mc2=mc2,
                bg_color=bg,
                name=sp.label,
            )
            for sp in frame_spans
        ]
        groups.append(
            DiscoveredSpriteGroup(
                group_id="bank:sprite_bank:0",
                name="sprite_bank",
                format_kind="asm_bank_group",
                source_kind=source_kind,
                file_path=file_path,
                mode=mode,
                mc1=mc1,
                mc2=mc2,
                bg_color=bg,
                frames=frames,
                frame_spans=frame_spans,
                group_start_offset=frame_spans[0].start_offset,
                group_end_offset=frame_spans[-1].end_offset,
                line_number=_line_number_at(text, frame_spans[0].start_offset),
                bank_const_name=None,
                bank_start_index=0,
                bank_colours_span=colours_span,
                bank_mc_span=mc_span,
            )
        )
    return groups


def _animation_stem_for_label(label: str) -> Optional[str]:
    """
    If `label` looks like an animation frame name (`hero_frame_0`, `ship_f1`, `enemy_2`, `spr_walk0_b0`),
    return its normalized base group stem so adjacent frames merge into one animation!
    """
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*?)(?:_frame_|_frm_|_f|_)(\d+)(?:_b\d+)?$", label, re.IGNORECASE)
    if m:
        return m.group(1).rstrip("_")
    m2 = re.match(r"^([A-Za-z_][A-Za-z_]+)(\d+)$", label)
    if m2:
        return m2.group(1).rstrip("_")
    return None


_NON_SPRITE_LABEL_RE = re.compile(
    r"(?:^|_)(?:chr|char|charset|font|tile|tiles|map|screen|col|color|colour|colors|colours|"
    r"lut|sin|cos|tab|table|ptrs|ptr|music|sid|sfx|wave|note|freq|koala|bitmap|palette|pal|level|levels)(?:$|_)",
    re.IGNORECASE,
)


def _looks_like_sprite_block(label: str, vals: List[int]) -> bool:
    """Distinguish real 64-byte C64 hardware sprites from charsets, tilemaps, and lookup tables."""
    low = label.lower()
    explicit_sprite = ("spr" in low) or ("sprite" in low)
    if not explicit_sprite and _NON_SPRITE_LABEL_RE.search(low):
        return False
    if len(vals) == 63:
        return True
    if len(vals) == 64:
        return True
    # Multi-block contiguous data (e.g. 256B, 1024B): require padding byte 63 == 0 on every 64-byte block
    if len(vals) >= 128 and len(vals) % 64 == 0:
        if len(vals) // 64 > 64 and not explicit_sprite:
            return False
        pad_zeros = sum(1 for k in range(63, len(vals), 64) if vals[k] == 0)
        return pad_zeros == (len(vals) // 64)
    return False
def _guess_c64_mode_from_context(text: str, raw_blocks: Sequence[bytes]) -> str:
    low = text.lower()
    if "multicolor" in low or "$d025" in low or "$d026" in low or "sta $d01c" in low:
        # Check if explicitly disabled multicolor (lda #$00; sta $d01c)
        if re.search(r"lda\s+#(?:\$00|0)\s*[\r\n]+\s*sta\s+\$d01c", low) and "multicolor" not in low:
            return "hires"
        return "multicolor"
    return "hires"


def _scan_addr_comment_dump(
    text: str,
    *,
    source_kind: str,
    file_path: Optional[Path],
    excluded_ranges: Sequence[Tuple[int, int]] = (),
) -> List[DiscoveredSpriteGroup]:
    """
    Scan decompiled / address-tagged `.byte $xx, ... // $XXXX` memory dumps for 64-byte aligned
    C64 hardware sprites (such as PRGs decompiled by C64U Studio's Reverse Decompiler).

    Records exact per-byte character spans `(start, end, is_upper_hex)` so re-insertion patches
    only the exact 64 byte tokens per sprite even when a 64-byte boundary starts mid-line.
    """
    lines = text.splitlines(keepends=True)
    # addr -> (byte_val, tok_start, tok_end, has_upper, has_lower)
    addr_map: Dict[int, Tuple[int, int, int]] = {}
    upper_votes = 0
    lower_votes = 0

    pos = 0
    for ln in lines:
        raw_ln = ln.rstrip("\r\n")
        m = _ADDR_BYTE_LINE_RE.match(raw_ln)
        if m:
            base_addr = int(m.group(2), 16)
            body = m.group(1)
            body_start = pos + m.start(1)
            idx = 0
            for tm in _BYTE_TOKEN_RE.finditer(body):
                tok = tm.group(0)
                val = _parse_asm_byte_token(tok)
                if val is None:
                    continue
                t_start = body_start + tm.start()
                t_end = body_start + tm.end()
                if any(s <= t_start < e for s, e in excluded_ranges):
                    idx += 1
                    continue
                if tok.startswith("$"):
                    if any(ch in "ABCDEF" for ch in tok):
                        upper_votes += 1
                    elif any(ch in "abcdef" for ch in tok):
                        lower_votes += 1
                addr_map[base_addr + idx] = (val, t_start, t_end)
                idx += 1
        pos += len(ln)

    if len(addr_map) < 64:
        return []

    use_upper_hex = upper_votes > lower_votes

    vic_info = _extract_vic_register_hints(text)
    regs = vic_info["regs"]
    explicit_ptrs: set[int] = vic_info["explicit_spr_ptrs"]

    # Detect custom charset window from $D018 (bits 1-3 * $0800 in VIC bank 0)
    charset_range: Optional[Tuple[int, int]] = None
    if regs["d018"] is not None:
        cbase = ((regs["d018"] >> 1) & 0x07) * 0x0800
        if cbase >= 0x2000:
            # Confirm it actually holds non-sprite data (at least one block with non-zero pad byte 63)
            has_nonzero_pad = False
            for a in range(cbase, cbase + 0x0800, 64):
                if (a + 63) in addr_map and addr_map[a + 63][0] != 0:
                    has_nonzero_pad = True
                    break
            if has_nonzero_pad:
                charset_range = (cbase, cbase + 0x0800)

    # Collect all 64-byte aligned hardware sprite candidates
    candidates: List[Tuple[int, bytes, List[Tuple[int, int, bool]], int, int]] = []
    min_addr = max(0x0C00, (min(addr_map) // 64) * 64)
    max_addr = (max(addr_map) // 64) * 64

    for addr in range(min_addr, max_addr + 1, 64):
        if charset_range is not None and charset_range[0] <= addr < charset_range[1]:
            continue
        if not all((addr + k) in addr_map for k in range(64)):
            continue
        raw64 = bytes(addr_map[addr + k][0] for k in range(64))
        # Byte 63 is the unused hardware padding byte in C64 64-byte sprites
        if raw64[63] != 0x00:
            continue
        nz = sum(1 for b in raw64[:63] if b != 0)
        if nz < 4:
            continue
        # Active visual height (number of rows containing non-zero pixels)
        active_rows = [y for y in range(21) if raw64[y * 3] or raw64[y * 3 + 1] or raw64[y * 3 + 2]]
        vis_h = (active_rows[-1] - active_rows[0] + 1) if active_rows else 0
        spans = [(addr_map[addr + k][1], addr_map[addr + k][2], use_upper_hex) for k in range(64)]
        candidates.append((addr, raw64, spans, nz, vis_h))

    if not candidates:
        return []

    # Group contiguous 64-byte sprite blocks into runs
    runs: List[List[Tuple[int, bytes, List[Tuple[int, int, bool]], int, int]]] = []
    cur_run = [candidates[0]]
    for cand in candidates[1:]:
        if cand[0] == cur_run[-1][0] + 64:
            cur_run.append(cand)
        else:
            runs.append(cur_run)
            cur_run = [cand]
    runs.append(cur_run)

    # Filter out stray single non-sprite 64B blocks unless explicitly referenced as a sprite pointer
    valid_runs = [
        run for run in runs
        if len(run) >= 2 or (run[0][0] // 64) in explicit_ptrs
    ]
    if not valid_runs:
        return []

    # Determine VIC-II mode & readable palette
    if regs["d01c"] is not None:
        detected_mode = "multicolor" if regs["d01c"] != 0 else "hires"
    else:
        all_blocks = [c[1] for r in valid_runs for c in r]
        detected_mode = _guess_c64_mode_from_context(text, all_blocks)

    bg = (regs["d021"] & 0x0F) if regs["d021"] is not None else 0
    mc1 = (regs["d025"] & 0x0F) if regs["d025"] is not None else 0
    mc2 = (regs["d026"] & 0x0F) if regs["d026"] is not None else 1
    if regs["d027"] is not None:
        main_c = regs["d027"] & 0x0F
    elif detected_mode == "multicolor":
        # Pick a visible contrasting sprite color when $D027 is driven dynamically from a table
        used = {bg, mc1, mc2}
        main_c = next((c for c in (10, 7, 14, 5, 4, 3, 1, 2) if c not in used), 10)
    else:
        main_c = next((c for c in (1, 7, 14, 10, 5) if c != bg), 1)

    # Split large contiguous banks into natural animation chunks (<= 12 frames each)
    chunks: List[List[Tuple[int, bytes, List[Tuple[int, int, bool]], int, int]]] = []
    for run in valid_runs:
        # First split on sharp visual-size transitions (e.g. tall player sprites -> small ball/FX sprites)
        sub_runs: List[List[Tuple[int, bytes, List[Tuple[int, int, bool]], int, int]]] = []
        sub = [run[0]]
        for item in run[1:]:
            prev = sub[-1]
            # Sharp drop/jump in both height and pixel density indicates a different sprite category
            if len(sub) >= 4 and abs(item[4] - prev[4]) >= 5 and abs(item[3] - prev[3]) >= 18:
                sub_runs.append(sub)
                sub = [item]
            else:
                sub.append(item)
        sub_runs.append(sub)

        # Balance any sub-run longer than 12 frames into even animation-sized chunks (<= 12 frames)
        for srun in sub_runs:
            if len(srun) <= 12:
                chunks.append(srun)
            else:
                n_parts = (len(srun) + 11) // 12
                base_sz, rem = divmod(len(srun), n_parts)
                off = 0
                for pi in range(n_parts):
                    sz = base_sz + (1 if pi < rem else 0)
                    chunks.append(srun[off : off + sz])
                    off += sz

    groups: List[DiscoveredSpriteGroup] = []
    for chunk in chunks:
        start_addr = chunk[0][0]
        last_addr = chunk[-1][0]
        frames: List[MultiPlatformSpriteFrame] = []
        spans: List[FrameSpanInfo] = []
        for addr, raw64, byte_spans, _nz, _vh in chunk:
            ptr = (addr // 64) & 0xFF
            lbl = f"${addr:04X} (p${ptr:02X})"
            f_start = byte_spans[0][0]
            f_end = byte_spans[-1][1]
            frames.append(
                decode_c64_64bytes(
                    raw64,
                    mode=detected_mode,
                    color=main_c,
                    mc1=mc1,
                    mc2=mc2,
                    bg_color=bg,
                    name=lbl,
                )
            )
            spans.append(
                FrameSpanInfo(
                    label=lbl,
                    start_offset=f_start,
                    end_offset=f_end,
                    data_start_offset=f_start,
                    data_end_offset=f_end,
                    raw_bytes=raw64,
                    color=main_c,
                    multicolor=(detected_mode == "multicolor"),
                    byte_spans=byte_spans,
                    base_address=addr,
                )
            )

        grp_name = (
            f"Sprites ${start_addr:04X}-${last_addr:04X}"
            if len(chunk) > 1
            else f"Sprite ${start_addr:04X}"
        )
        groups.append(
            DiscoveredSpriteGroup(
                group_id=f"dump:{start_addr:04X}:{last_addr:04X}",
                name=grp_name,
                format_kind="asm_addr_dump",
                source_kind=source_kind,
                file_path=file_path,
                mode=detected_mode,
                mc1=mc1,
                mc2=mc2,
                bg_color=bg,
                frames=frames,
                frame_spans=spans,
                group_start_offset=spans[0].start_offset,
                group_end_offset=spans[-1].end_offset,
                line_number=_line_number_at(text, spans[0].start_offset),
            )
        )

    return groups


def scan_asm_sprites(
    text: str,
    *,
    source_kind: str = "editor_buffer",
    file_path: Optional[Path] = None,
) -> List[DiscoveredSpriteGroup]:
    """Scan KickAssembler or ACME 6502 assembly text for sprite banks and labeled sprite animations."""
    if not text or not text.strip():
        return []

    # 1. Check for structured `sprite_bank:` first (Heliscape, Tornado, Ironfront, etc.)
    bank_groups = _scan_sprite_tool_bank(text, source_kind=source_kind, file_path=file_path)
    if bank_groups:
        return bank_groups

    bg, mc1, main_c, mc2 = _extract_vic_color_hints(text)

    # 2. Scan all labeled `.byte` / `!byte` blocks whose total byte length is 63, 64, or a multiple of 64
    lines = text.splitlines(keepends=True)
    offsets: List[int] = []
    pos = 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln)

    found_spans: List[FrameSpanInfo] = []
    i = 0
    n_lines = len(lines)
    while i < n_lines:
        raw_ln = lines[i].rstrip("\r\n")
        lm = _LABEL_LINE_RE.match(raw_ln)
        if not lm:
            # Also support ACME label without colon if next non-empty line is `!byte`
            am = _ACME_LABEL_RE.match(raw_ln)
            if am and i + 1 < n_lines and _BYTE_DIR_RE.match(_strip_asm_comment(lines[i + 1].rstrip("\r\n"))):
                if "!byte" in lines[i + 1].lower() or "!by" in lines[i + 1].lower():
                    lm = am
        if not lm:
            i += 1
            continue

        label_name = lm.group(1)
        if label_name.lower() in ("sprite_colours", "sprite_multicolor", "frame_ptrs", "color_table"):
            i += 1
            continue

        label_start = offsets[i]
        j = i + 1
        vals: List[int] = []
        data_start: Optional[int] = None
        data_end: int = label_start + len(raw_ln)
        style: Optional[ByteFormatStyle] = None

        while j < n_lines:
            cur_raw = lines[j].rstrip("\r\n")
            cur_strip = cur_raw.strip()
            if not cur_strip or cur_strip.startswith("//") or cur_strip.startswith(";"):
                if not vals:
                    j += 1
                    continue
                # Stop at comment only if next line is not a byte directive
                if j + 1 < n_lines and _BYTE_DIR_RE.match(_strip_asm_comment(lines[j + 1].rstrip("\r\n"))):
                    j += 1
                    continue
                break
            bm = _BYTE_DIR_RE.match(_strip_asm_comment(cur_raw))
            if not bm:
                break
            line_vals = [v for part in bm.group(3).split(",") if (v := _parse_asm_byte_token(part)) is not None]
            if not line_vals:
                break
            if data_start is None:
                data_start = offsets[j]
                style = _detect_line_style(cur_raw, len(line_vals))
            vals.extend(line_vals)
            data_end = offsets[j] + len(cur_raw)
            j += 1

        if vals and _looks_like_sprite_block(label_name, vals):
            # If single label holds N * 64 contiguous bytes (e.g. `sprite_frames:`), split into frames!
            if len(vals) in (63, 64):
                raw64 = bytes(vals) + (b"\x00" if len(vals) == 63 else b"")
                found_spans.append(
                    FrameSpanInfo(
                        label=label_name,
                        start_offset=label_start,
                        end_offset=data_end,
                        data_start_offset=data_start if data_start is not None else label_start,
                        data_end_offset=data_end,
                        raw_bytes=raw64,
                        color=main_c,
                        multicolor=True,
                        style=style or ByteFormatStyle(),
                    )
                )
            else:
                # Contiguous multi-frame block under a single label
                n_sub = len(vals) // 64
                for sub_i in range(n_sub):
                    raw64 = bytes(vals[sub_i * 64 : (sub_i + 1) * 64])
                    found_spans.append(
                        FrameSpanInfo(
                            label=f"{label_name}_{sub_i}",
                            start_offset=label_start,
                            end_offset=data_end,
                            data_start_offset=data_start if data_start is not None else label_start,
                            data_end_offset=data_end,
                            raw_bytes=raw64,
                            color=main_c,
                            multicolor=True,
                            bank_index=sub_i,
                            style=style or ByteFormatStyle(),
                        )
                    )
            i = j
        else:
            i += 1

    if not found_spans:
        return _scan_addr_comment_dump(text, source_kind=source_kind, file_path=file_path)

    guessed_mode = _guess_c64_mode_from_context(text, [sp.raw_bytes for sp in found_spans])

    # Group consecutive frames that either share the same data_start_offset (single multi-frame label)
    # OR share the same animation stem (`hero_frame_0`, `hero_frame_1`, `hero_frame_2`)!
    groups: List[DiscoveredSpriteGroup] = []
    idx = 0
    while idx < len(found_spans):
        first = found_spans[idx]
        cluster = [first]
        stem = _animation_stem_for_label(first.label)
        k = idx + 1
        while k < len(found_spans):
            nxt = found_spans[k]
            same_single_label = nxt.data_start_offset == first.data_start_offset
            nxt_stem = _animation_stem_for_label(nxt.label)
            # Only merge distinct labels if they share the exact stem and sit nearby (< 400 chars apart)
            adjacent_anim = (
                stem is not None
                and nxt_stem is not None
                and stem.lower() == nxt_stem.lower()
                and (nxt.start_offset - cluster[-1].end_offset) < 400
            )
            if same_single_label or adjacent_anim:
                cluster.append(nxt)
                k += 1
            else:
                break

        grp_name = stem if (stem and len(cluster) > 1) else first.label
        frames = [
            decode_c64_64bytes(
                sp.raw_bytes,
                mode=guessed_mode,
                color=main_c,
                mc1=mc1,
                mc2=mc2,
                bg_color=bg,
                name=sp.label,
            )
            for sp in cluster
        ]
        groups.append(
            DiscoveredSpriteGroup(
                group_id=f"asm:{grp_name}:{first.start_offset}",
                name=grp_name,
                format_kind="asm_labeled_frames",
                source_kind=source_kind,
                file_path=file_path,
                mode=guessed_mode,
                mc1=mc1,
                mc2=mc2,
                bg_color=bg,
                frames=frames,
                frame_spans=cluster,
                group_start_offset=cluster[0].start_offset,
                group_end_offset=cluster[-1].end_offset,
                line_number=_line_number_at(text, cluster[0].start_offset),
            )
        )
        idx = k

    # Also discover any unlabeled 64-byte sprites inside decompiled `.byte ... // $XXXX` memory dumps
    covered = [(g.group_start_offset, g.group_end_offset) for g in groups]
    dump_groups = _scan_addr_comment_dump(
        text,
        source_kind=source_kind,
        file_path=file_path,
        excluded_ranges=covered,
    )
    if dump_groups:
        groups.extend(dump_groups)

    return groups


# =============================================================================
# 2. C / Oscar64 `.c` / `.h` Sprite Array Scanner
# =============================================================================

_C_ARRAY_RE = re.compile(
    r"(?:align\s*\(\s*64\s*\)\s+)?(?:static\s+)?(?:const\s+)?(?:unsigned\s+)?(?:char|uint8_t|byte)\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[\s*\d*\s*\])+\s*=\s*\{([\s\S]*?)\}\s*;",
    re.MULTILINE,
)


def scan_c_sprites(
    text: str,
    *,
    source_kind: str = "editor_buffer",
    file_path: Optional[Path] = None,
) -> List[DiscoveredSpriteGroup]:
    """Scan Oscar64 / CC65 C code for 64-byte (or multi-frame N*64-byte) sprite arrays."""
    if not text or not text.strip():
        return []
    groups: List[DiscoveredSpriteGroup] = []
    guessed_mode = "multicolor" if ("multicolor" in text.lower() or "d025" in text.lower() or "spr_mcolor" in text.lower()) else "hires"

    for m in _C_ARRAY_RE.finditer(text):
        arr_name = m.group(1)
        body = m.group(2)
        # Strip C comments inside initializer
        clean_body = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", " ", body)
        raw_tokens = re.findall(r"0[xX][0-9a-fA-F]+|0[bB][01]+|\b\d+\b", clean_body)
        vals: List[int] = []
        for tok in raw_tokens:
            v = _parse_asm_byte_token(tok)
            if v is not None:
                vals.append(v)
        if not vals or not (len(vals) in (63, 64) or (len(vals) >= 64 and len(vals) % 64 == 0)):
            continue
        if len(vals) == 63:
            vals.append(0)
        n_frames = len(vals) // 64
        brace_open = m.start(2)
        brace_close = m.end(2)
        frames: List[MultiPlatformSpriteFrame] = []
        spans: List[FrameSpanInfo] = []
        for fi in range(n_frames):
            raw64 = bytes(vals[fi * 64 : (fi + 1) * 64])
            frames.append(
                decode_c64_64bytes(
                    raw64,
                    mode=guessed_mode,
                    color=1,
                    mc1=0,
                    mc2=7,
                    bg_color=0,
                    name=f"{arr_name}_{fi}",
                )
            )
            spans.append(
                FrameSpanInfo(
                    label=f"{arr_name}_{fi}",
                    start_offset=m.start(),
                    end_offset=m.end(),
                    data_start_offset=brace_open,
                    data_end_offset=brace_close,
                    raw_bytes=raw64,
                    color=1,
                    multicolor=(guessed_mode == "multicolor"),
                    bank_index=fi,
                )
            )
        groups.append(
            DiscoveredSpriteGroup(
                group_id=f"c:{arr_name}:{m.start()}",
                name=arr_name,
                format_kind="c_array",
                source_kind=source_kind,
                file_path=file_path,
                mode=guessed_mode,
                mc1=0,
                mc2=7,
                bg_color=0,
                frames=frames,
                frame_spans=spans,
                group_start_offset=m.start(),
                group_end_offset=m.end(),
                line_number=_line_number_at(text, m.start()),
            )
        )
    return groups


# =============================================================================
# 3. Python ASCII Sprite Art Scanner (`.py`)
# =============================================================================

_PY_LIST_RE = re.compile(
    r"^([ \t]*)([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\[([\s\S]*?)\]",
    re.MULTILINE,
)


def scan_python_sprites(
    text: str,
    *,
    source_kind: str = "editor_buffer",
    file_path: Optional[Path] = None,
) -> List[DiscoveredSpriteGroup]:
    """Scan Python sprite definition files for 21-row C64 ASCII sprite lists (`mc` 12-wide or `hires` 24-wide)."""
    if not text or not text.strip():
        return []
    groups: List[DiscoveredSpriteGroup] = []
    # Check optional MC0, MC1 constants
    mc1, mc2 = 0, 1
    m_mc = re.search(r"\bMC0\s*,\s*MC1\s*=\s*(\d+)\s*,\s*(\d+)", text)
    if m_mc:
        mc1, mc2 = int(m_mc.group(1)) & 0x0F, int(m_mc.group(2)) & 0x0F

    for m in _PY_LIST_RE.finditer(text):
        var_name = m.group(2)
        body = m.group(3)
        rows = re.findall(r'["\']([.KFG0123#ts]{12}|[.KFG0123#]{24})["\']', body)
        if len(rows) != 21:
            continue
        row_len = len(rows[0])
        if not all(len(r) == row_len for r in rows):
            continue

        # Detect whether 24-wide is hires (`.`/`#`/`0`/`1`) or 2-sprite MC pair (`K`/`F`/`G`)
        all_chars = set("".join(rows))
        if row_len == 12:
            mode = "multicolor"
            w = 24
            frame = MultiPlatformSpriteFrame(
                platform="c64", mode="multicolor", width=24, height=21, name=var_name, color_slots=[0, mc1, 12, mc2]
            )
            cmap = {".": 0, "0": 0, "K": 1, "1": 1, "F": 2, "2": 2, "G": 3, "3": 3, "t": 1, "s": 3}
            for y, r in enumerate(rows):
                for cx, ch in enumerate(r):
                    frame.set_pixel(cx * 2, y, cmap.get(ch, 0))
            ascii_chars = (".", "K", "F", "G") if any(c in all_chars for c in "KFG.") else ("0", "1", "2", "3")
        elif any(c in all_chars for c in "KFG"):
            # 24-cell-wide double-sprite multicolor art (like Heliscape BODY_SIDE = 48x21!)
            mode = "multicolor"
            w = 48
            frame = MultiPlatformSpriteFrame(
                platform="c64", mode="multicolor", width=48, height=21, name=var_name, color_slots=[0, mc1, 12, mc2]
            )
            cmap = {".": 0, "K": 1, "F": 2, "G": 3, "t": 1, "s": 3}
            for y, r in enumerate(rows):
                for cx, ch in enumerate(r):
                    frame.set_pixel(cx * 2, y, cmap.get(ch, 0))
            ascii_chars = (".", "K", "F", "G")
        else:
            mode = "hires"
            w = 24
            frame = MultiPlatformSpriteFrame(
                platform="c64", mode="hires", width=24, height=21, name=var_name, color_slots=[0, 1]
            )
            for y, r in enumerate(rows):
                for x, ch in enumerate(r):
                    if ch not in (".", "0"):
                        frame.set_pixel(x, y, 1)
            ascii_chars = (".", "#", "#", "#") if "#" in all_chars else ("0", "1", "1", "1")

        span = FrameSpanInfo(
            label=var_name,
            start_offset=m.start(),
            end_offset=m.end(),
            data_start_offset=m.start(3),
            data_end_offset=m.end(3),
            raw_bytes=frame.to_c64_bytes(),
            color=12 if mode == "multicolor" else 1,
            multicolor=(mode == "multicolor"),
            ascii_chars=ascii_chars,
        )
        groups.append(
            DiscoveredSpriteGroup(
                group_id=f"py:{var_name}:{m.start()}",
                name=var_name,
                format_kind="py_ascii_list",
                source_kind=source_kind,
                file_path=file_path,
                mode=mode,
                width=w,
                height=21,
                mc1=mc1,
                mc2=mc2,
                bg_color=0,
                frames=[frame],
                frame_spans=[span],
                group_start_offset=m.start(),
                group_end_offset=m.end(),
                line_number=_line_number_at(text, m.start()),
            )
        )
    return groups


# =============================================================================
# 4. Unified Project / Active-Editor Scanner
# =============================================================================

_SKIP_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", "dist", "build", "node_modules", ".pytest_cache"})


def scan_text_for_sprites(
    text: str,
    *,
    lang_hint: str = "asm",
    source_kind: str = "editor_buffer",
    file_path: Optional[Path] = None,
) -> List[DiscoveredSpriteGroup]:
    """Dispatch sprite discovery according to language / file extension."""
    ext = file_path.suffix.lower() if file_path else ""
    if ext in (".c", ".cpp", ".h") or lang_hint == "c":
        return scan_c_sprites(text, source_kind=source_kind, file_path=file_path)
    if ext == ".py" or lang_hint in ("py", "def"):
        return scan_python_sprites(text, source_kind=source_kind, file_path=file_path)
    return scan_asm_sprites(text, source_kind=source_kind, file_path=file_path)


def scan_game_sprites(
    *,
    editor_text: Optional[str] = None,
    editor_lang: str = "asm",
    loaded_file: Optional[Path] = None,
    project_dir: Optional[Path] = None,
    max_files: int = 40,
) -> List[DiscoveredSpriteGroup]:
    """
    Auto-find all sprites & animation groups in the active editor buffer and its game project folder.
    Active editor sprites are listed first so unsaved edits are always reflected immediately.
    """
    results: List[DiscoveredSpriteGroup] = []
    seen_files: set[Path] = set()

    if editor_text and editor_text.strip():
        results.extend(
            scan_text_for_sprites(
                editor_text,
                lang_hint=editor_lang,
                source_kind="editor_buffer",
                file_path=loaded_file,
            )
        )
        if loaded_file is not None and loaded_file.is_file():
            seen_files.add(loaded_file.resolve())

    # Determine project directory to scan for sibling/game sprite files (e.g. sprites/sprites.asm)
    root_dir = project_dir
    if root_dir is None and loaded_file is not None:
        cur = loaded_file.resolve().parent
        # Walk up 1 level if loaded file is inside a `sprites/` or `src/` subfolder and parent has build.py
        if (cur.parent / "build.py").is_file():
            root_dir = cur.parent
        else:
            root_dir = cur

    if root_dir is not None and root_dir.is_dir():
        candidates: List[Path] = []
        # Prioritize files with "sprite" in name or under a `sprites/` folder
        for p in sorted(root_dir.rglob("*")):
            if len(candidates) >= max_files:
                break
            if any(part in _SKIP_DIRS for part in p.parts):
                continue
            if not p.is_file():
                continue
            if p.suffix.lower() not in (".asm", ".s", ".c", ".h", ".py"):
                continue
            rp = p.resolve()
            if rp in seen_files:
                continue
            # Depth limit: max 3 levels below project root
            try:
                if len(rp.relative_to(root_dir.resolve()).parts) > 3:
                    continue
            except ValueError:
                continue
            candidates.append(rp)

        candidates.sort(
            key=lambda p: (
                0 if "sprite" in p.name.lower() or "sprites" in [x.lower() for x in p.parts] else 1,
                0 if p.suffix.lower() in (".asm", ".s") else 1,
                str(p).lower(),
            )
        )

        for cand in candidates:
            seen_files.add(cand)
            try:
                txt = cand.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            found = scan_text_for_sprites(txt, source_kind="file", file_path=cand)
            results.extend(found)

    return results


# =============================================================================
# 5. Precision Round-Trip Re-Inserter
# =============================================================================

def _format_byte_list_table(values: Sequence[int], *, hex_mode: bool = True, per_line: int = 16, indent: str = "    ") -> str:
    lines: List[str] = []
    for i in range(0, len(values), per_line):
        chunk = values[i : i + per_line]
        if hex_mode:
            lines.append(f"{indent}.byte " + ",".join(f"${v & 0xFF:02X}" for v in chunk))
        else:
            lines.append(f"{indent}.byte " + ",".join(str(int(v)) for v in chunk))
    return "\n".join(lines)


def _update_bank_tables_and_consts(
    text: str,
    group: DiscoveredSpriteGroup,
    updated_frames: List[MultiPlatformSpriteFrame],
    delta_frames: int,
) -> str:
    """Update `sprite_colours`, `sprite_multicolor`, `SPR_COUNT`, and `.const SPR_*` in a `sprite_tool.py` bank."""
    start_idx = group.bank_start_index
    old_cnt = len(group.frame_spans)
    new_cnt = len(updated_frames)

    # 1. Rebuild sprite_colours and sprite_multicolor tables if present
    replacements: List[Tuple[int, int, str]] = []

    cols_vals, cols_span = _parse_byte_table_after_label(text, "sprite_colours")
    if cols_span is not None and start_idx + old_cnt <= len(cols_vals):
        new_cols = [
            (f.color_slots[2] if (f.mode == "multicolor" and len(f.color_slots) > 2) else (f.color_slots[1] if len(f.color_slots) > 1 else 1))
            for f in updated_frames
        ]
        merged_cols = cols_vals[:start_idx] + new_cols + cols_vals[start_idx + old_cnt :]
        replacements.append((cols_span[0], cols_span[1], _format_byte_list_table(merged_cols, hex_mode=True)))

    mc_vals, mc_span = _parse_byte_table_after_label(text, "sprite_multicolor")
    if mc_span is not None and start_idx + old_cnt <= len(mc_vals):
        new_mcs = [1 if f.mode == "multicolor" else 0 for f in updated_frames]
        merged_mcs = mc_vals[:start_idx] + new_mcs + mc_vals[start_idx + old_cnt :]
        replacements.append((mc_span[0], mc_span[1], _format_byte_list_table(merged_mcs, hex_mode=False)))

    # Apply table edits from bottom to top so offsets stay valid
    for s, e, rep in sorted(replacements, key=lambda r: r[0], reverse=True):
        text = text[:s] + rep + text[e:]

    # 2. If frame count changed, update SPR_COUNT, this group's comment, and subsequent `.const SPR_*` offsets
    if delta_frames != 0:
        def _bump_const(m: re.Match) -> str:
            cname = m.group(1)
            val = int(m.group(2))
            if cname.upper() == "SPR_COUNT":
                return f".const {cname} = {max(0, val + delta_frames)}"
            if group.bank_const_name and cname == group.bank_const_name:
                return f".const {cname} = {val}  // {new_cnt} frames"
            if val > start_idx:
                suffix = f"  // {m.group(3)} frames" if m.group(3) else ""
                return f".const {cname} = {max(0, val + delta_frames)}{suffix}"
            return m.group(0)

        text = re.sub(
            r"\.const\s+(SPR_[A-Za-z0-9_]+)\s*=\s*(\d+)(?:[ \t]*//[ \t]*(\d+)\s*frames?)?",
            _bump_const,
            text,
        )
    return text


def reinsert_sprite_group(
    source_text: str,
    group: DiscoveredSpriteGroup,
    updated_frames: List[MultiPlatformSpriteFrame],
) -> str:
    """
    Re-insert edited sprite frames back into the exact location of `group` inside `source_text`,
    preserving all surrounding code, labels, directives, and formatting style.
    """
    if not updated_frames:
        raise ValueError("Cannot re-insert an empty frame list.")

    # --- Case 1: `sprite_tool.py` sprite bank group ---
    if group.format_kind == "asm_bank_group":
        ref_style = group.frame_spans[0].style if group.frame_spans else ByteFormatStyle()
        blocks: List[str] = []
        for idx, frame in enumerate(updated_frames):
            abs_idx = group.bank_start_index + idx
            if idx < len(group.frame_spans) and group.frame_spans[idx].comment_header:
                header = group.frame_spans[idx].comment_header
            else:
                header = f"// {abs_idx:3d}  {group.name} {frame.name or f'f{idx}'}"
            raw64 = frame.to_c64_bytes()[:64]
            blocks.append(f"{header}\n{_format_c64_bytes_block(raw64, ref_style)}")
        replacement = "\n".join(blocks)
        updated = source_text[: group.group_start_offset] + replacement + source_text[group.group_end_offset :]
        delta = len(updated_frames) - len(group.frame_spans)
        return _update_bank_tables_and_consts(updated, group, updated_frames, delta)

    # --- Case 2: Standalone or consecutive labeled `.asm` sprite frames ---
    if group.format_kind == "asm_labeled_frames":
        ref_style = group.frame_spans[0].style if group.frame_spans else ByteFormatStyle(bytes_per_line=3, row_comments=True)
        # Check if all original frames lived under a single label (e.g. `sprite_frames:`)
        single_label_block = (
            len(group.frame_spans) > 1
            and all(sp.data_start_offset == group.frame_spans[0].data_start_offset for sp in group.frame_spans)
        )
        if single_label_block:
            first_span = group.frame_spans[0]
            raw_blocks = [_format_c64_bytes_block(f.to_c64_bytes()[:64], ref_style) for f in updated_frames]
            return (
                source_text[: first_span.data_start_offset]
                + "\n".join(raw_blocks)
                + source_text[first_span.data_end_offset :]
            )

        colon = "" if ref_style.directive.startswith("!") else ":"
        blocks = []
        for idx, frame in enumerate(updated_frames):
            if idx < len(group.frame_spans):
                lbl = group.frame_spans[idx].label
                st = group.frame_spans[idx].style
            else:
                lbl = f"{group.name}_frame_{idx}"
                st = ref_style
            raw64 = frame.to_c64_bytes()[:64]
            blocks.append(f"{lbl}{colon}\n{_format_c64_bytes_block(raw64, st)}")
        replacement = "\n".join(blocks)
        return source_text[: group.group_start_offset] + replacement + source_text[group.group_end_offset :]

    # --- Case 2b: Decompiled address-tagged `.byte ... // $XXXX` memory dump ---
    if group.format_kind == "asm_addr_dump":
        edits: List[Tuple[int, int, str]] = []
        count = min(len(updated_frames), len(group.frame_spans))
        for fi in range(count):
            span = group.frame_spans[fi]
            if len(span.byte_spans) != 64:
                raise ValueError(
                    f"Cannot re-insert '{span.label}': expected 64 byte token spans, found {len(span.byte_spans)}."
                )
            raw64 = updated_frames[fi].to_c64_bytes()[:64]
            for bi in range(64):
                t_start, t_end, is_upper = span.byte_spans[bi]
                b = raw64[bi]
                tok = f"${b:02X}" if is_upper else f"${b:02x}"
                edits.append((t_start, t_end, tok))
        out = source_text
        for s, e, rep in sorted(edits, key=lambda item: item[0], reverse=True):
            out = out[:s] + rep + out[e:]
        return out

    # --- Case 3: C / Oscar64 sprite array ---
    if group.format_kind == "c_array":
        first = group.frame_spans[0]
        if len(updated_frames) == 1:
            raw64 = updated_frames[0].to_c64_bytes()[:64]
            rows = []
            for r in range(0, 64, 8):
                rows.append("    " + ", ".join(f"0x{b:02x}" for b in raw64[r : r + 8]))
            inner = "\n" + ",\n".join(rows) + "\n"
        else:
            f_blocks = []
            for fi, fr in enumerate(updated_frames):
                raw64 = fr.to_c64_bytes()[:64]
                rows = []
                for r in range(0, 64, 8):
                    rows.append("        " + ", ".join(f"0x{b:02x}" for b in raw64[r : r + 8]))
                f_blocks.append("    {\n" + ",\n".join(rows) + "\n    }")
            inner = "\n" + ",\n".join(f_blocks) + "\n"
        return source_text[: first.data_start_offset] + inner + source_text[first.data_end_offset :]

    # --- Case 4: Python ASCII sprite list ---
    if group.format_kind == "py_ascii_list":
        first = group.frame_spans[0]
        frame = updated_frames[0]
        c0, c1, c2, c3 = first.ascii_chars
        step = frame.step_x
        out_rows = []
        for y in range(21):
            chars = []
            for x in range(0, frame.width, step):
                v = frame.get_pixel(x, y)
                if frame.mode == "multicolor":
                    chars.append((c0, c1, c2, c3)[v & 0x03])
                else:
                    chars.append(c1 if v > 0 else c0)
            out_rows.append(f'    "{"".join(chars)}",')
        inner = "\n" + "\n".join(out_rows) + "\n"
        return source_text[: first.data_start_offset] + inner + source_text[first.data_end_offset :]

    raise ValueError(f"Unsupported sprite group format_kind: {group.format_kind}")
