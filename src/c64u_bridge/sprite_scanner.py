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
    pad_hex: bool = False        # Binary rows (`%00000000`) with hex pad byte (`.byte $00`)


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
    # Preserve sentinel colour bytes (e.g. $FF = faction colour in sprite_tool.py banks)
    raw_color_byte: Optional[int] = None
    loaded_color: Optional[int] = None
    # Preserve C array layout & Python ASCII art formatting metadata
    c_is_2d: bool = False
    c_dims_span: Optional[Tuple[int, int]] = None
    c_dims_text: str = ""
    c_uppercase_hex: bool = False
    py_art_top: int = 0
    py_art_has_top_kw: bool = False
    py_art_inline_close: bool = False
    py_indent: str = "    "
    py_quote: str = '"'
    original_ascii_rows: List[str] = field(default_factory=list)


@dataclass
class DiscoveredSpriteGroup:
    """A single sprite or multi-frame animation sequence discovered in game code."""

    group_id: str
    name: str
    format_kind: str             # "asm_bank_group", "asm_labeled_frames", "asm_origin_block", "asm_addr_dump", "c_array", "py_ascii_list", "py_ascii_art"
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
    source_snapshot: str = ""
    origin_address: Optional[int] = None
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


@dataclass
class ReinsertResult:
    """Detailed result returned after verified, anchored sprite re-insertion."""

    updated_text: str
    start_line: int
    end_line: int
    bytes_changed: int
    frames_written: int
    relocated: bool = False
    note: str = ""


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


def _detect_newline(text: str) -> str:
    """Return the dominant line ending (`\\r\\n` or `\\n`) used by `text`."""
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    return "\r\n" if crlf > lf else "\n"


def _format_c64_bytes_block(raw64: bytes, style: ByteFormatStyle, newline: str = "\n") -> str:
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
        if style.pad_hex:
            pad_tok = f"${data[63]:02X}" if style.uppercase_hex else f"${data[63]:02x}"
        else:
            pad_tok = _fmt_val(data[63])
        lines.append(f"{style.indent}{style.directive} {pad_tok}{pad_cmt}")
    else:
        bpl = max(1, style.bytes_per_line)
        sep = "," if bpl >= 16 else ", "
        for i in range(0, 64, bpl):
            chunk = data[i : i + bpl]
            lines.append(f"{style.indent}{style.directive} " + sep.join(_fmt_val(b) for b in chunk))
    return newline.join(lines)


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
    m = re.search(rf"^[ \t]*{re.escape(label_name)}:[ \t]*(?://[^\r\n]*)?\r?$", text, re.MULTILINE)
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
        end_off = cur + len(raw_line)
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
    m_bank = re.search(r"^[ \t]*sprite_bank:[ \t]*(?://[^\r\n]*)?\r?$", text, re.MULTILINE)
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
            raw_col = colours_table[f_idx] if f_idx < len(colours_table) else default_main
            col = (default_main or 7) if raw_col == 0xFF else raw_col
            is_mc = bool(mc_table[f_idx]) if f_idx < len(mc_table) else True
            clean_end = cur + len(raw_line)
            # Derive readable frame name from `//   0  HELI N-0`
            cmt_clean = re.sub(r"^(?://|;)\s*\d*\s*", "", pending_comment).strip()
            lbl = cmt_clean or f"sprite_{f_idx}"
            frame_spans.append(
                FrameSpanInfo(
                    label=lbl,
                    start_offset=block_start if block_start is not None else cur,
                    end_offset=clean_end,
                    data_start_offset=data_start,
                    data_end_offset=clean_end,
                    raw_bytes=raw64,
                    color=col & 0x0F,
                    multicolor=is_mc,
                    bank_index=f_idx,
                    comment_header=pending_comment,
                    style=block_style or ByteFormatStyle(),
                    raw_color_byte=raw_col,
                    loaded_color=col & 0x0F,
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
                    source_snapshot=text[sub_spans[0].start_offset : sub_spans[-1].end_offset],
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
                source_snapshot=text[frame_spans[0].start_offset : frame_spans[-1].end_offset],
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
    r"lut|sin|cos|tab|table|ptrs|ptr|music|sid|sfx|wave|note|freq|koala|bitmap|palette|pal|level|levels|"
    r"seq|pattern|pat|track|tracks|song|voice|v1|v2|v3|melody|bass|drum|drums|lead|arp|chord|chords|"
    r"inst|instr|env|adsr|filter|flt|text|str|msg|scroll|scroller|logo|hud|status|vram|cram)(?:$|_)",
    re.IGNORECASE,
)
_ORIGIN_LINE_RE = re.compile(
    r'^[ \t]*(?:\*|\.pc)[ \t]*=[ \t]*\$([0-9a-fA-F]{3,4})(?:[ \t]+"([^"]+)")?[ \t]*(?:(?://|;).*)?$',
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


def _parse_addr_comment_map(
    text: str,
    excluded_ranges: Sequence[Tuple[int, int]] = (),
) -> Tuple[Dict[int, Tuple[int, int, int]], bool]:
    """
    Parse all `.byte ... // $XXXX` lines in `text` into `{ram_addr: (byte_val, tok_start, tok_end)}`.
    Also returns whether the file predominantly uses uppercase hex (`$0F` vs `$0f`).
    """
    addr_map: Dict[int, Tuple[int, int, int]] = {}
    upper_votes = 0
    lower_votes = 0

    pos = 0
    for ln in text.splitlines(keepends=True):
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
                if excluded_ranges and any(s <= t_start < e for s, e in excluded_ranges):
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

    return addr_map, (upper_votes > lower_votes)


def _row_popcount_sig(raw64: bytes) -> Tuple[int, ...]:
    """Per-row active bit count (21 entries) — invariant under horizontal mirroring!"""
    return tuple(
        int(raw64[y * 3]).bit_count()
        + int(raw64[y * 3 + 1]).bit_count()
        + int(raw64[y * 3 + 2]).bit_count()
        for y in range(21)
    )


def _frames_look_mirrored(raw_a: bytes, raw_b: bytes) -> bool:
    """Return True if two 64-byte sprites have matching per-row pixel density (e.g. L/R mirrored pair)."""
    sig_a = _row_popcount_sig(raw_a)
    sig_b = _row_popcount_sig(raw_b)
    total_bits = sum(sig_a) + sum(sig_b)
    if total_bits < 16:
        return False
    diff_bits = sum(abs(a - b) for a, b in zip(sig_a, sig_b))
    return (diff_bits / total_bits) <= 0.12


def _split_addr_dump_subrun(
    srun: List[Tuple[int, bytes, List[Tuple[int, int, bool]], int, int]],
) -> List[List[Tuple[int, bytes, List[Tuple[int, int, bool]], int, int]]]:
    """
    Split a long contiguous sprite sub-run (> 12 frames) into natural animation groups:
    1. Detect classic mirrored left/right animation cycles (K frames followed immediately by
       their K horizontally-mirrored counterparts, for K in 3..12) so full walk/action sets stay intact.
    2. Split any remaining slice longer than 12 frames into balanced chunks of <= 12 frames.
    """
    if len(srun) <= 12:
        return [srun]

    out: List[List[Tuple[int, bytes, List[Tuple[int, int, bool]], int, int]]] = []
    i = 0
    n = len(srun)
    while i < n:
        rem = n - i
        if rem <= 12:
            out.append(srun[i:])
            break
        # Check for a mirrored K-frame cycle starting at i (prefer largest clean K in 3..12)
        matched_k: Optional[int] = None
        for k in range(min(12, rem // 2), 2, -1):
            matches = sum(1 for d in range(k) if _frames_look_mirrored(srun[i + d][1], srun[i + k + d][1]))
            if matches / k >= 0.85:
                matched_k = k
                break
        if matched_k is not None:
            out.append(srun[i : i + matched_k])
            out.append(srun[i + matched_k : i + 2 * matched_k])
            i += 2 * matched_k
            continue

        # Otherwise balance remaining tail into even chunks of at most 12 frames
        n_parts = (rem + 11) // 12
        base_sz, extra = divmod(rem, n_parts)
        for pi in range(n_parts):
            sz = base_sz + (1 if pi < extra else 0)
            out.append(srun[i : i + sz])
            i += sz
        break
    return out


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
    addr_map, use_upper_hex = _parse_addr_comment_map(text, excluded_ranges=excluded_ranges)
    if len(addr_map) < 64:
        return []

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

        # Split sub-runs using horizontal-mirror cycle detection + <= 12-frame balancing
        for srun in sub_runs:
            chunks.extend(_split_addr_dump_subrun(srun))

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
                source_snapshot=text[spans[0].start_offset : spans[-1].end_offset],
            )
        )

    return groups


def _scan_asm_origin_blocks(
    text: str,
    *,
    source_kind: str,
    file_path: Optional[Path],
    excluded_ranges: Sequence[Tuple[int, int]] = (),
) -> List[DiscoveredSpriteGroup]:
    """
    Discover unlabeled KickAssembler origin blocks like:
        * = $2000 "Player Sprites"
        // Frame 0
            .byte %00000000, %01010100, %00000000
            ...
    tracking each 64-byte frame's exact data span so inter-frame comments are preserved on re-insert.
    """
    bg, mc1, main_c, mc2 = _extract_vic_color_hints(text)
    lines = text.splitlines(keepends=True)
    offsets: List[int] = []
    pos = 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln)

    groups: List[DiscoveredSpriteGroup] = []
    i = 0
    n_lines = len(lines)
    while i < n_lines:
        raw_ln = lines[i].rstrip("\r\n")
        om = _ORIGIN_LINE_RE.match(raw_ln)
        if not om:
            i += 1
            continue
        origin_addr = int(om.group(1), 16)
        seg_name = (om.group(2) or "").strip()
        if seg_name and _NON_SPRITE_LABEL_RE.search(seg_name.replace(" ", "_").lower()):
            if "spr" not in seg_name.lower():
                i += 1
                continue
        if origin_addr % 64 != 0:
            i += 1
            continue

        # Walk contiguous `.byte` / `!byte` frames following the origin (allowing blank/comment separators between frames)
        j = i + 1
        cur_vals: List[int] = []
        f_data_start: Optional[int] = None
        f_data_end: int = offsets[i] + len(raw_ln)
        f_style: Optional[ByteFormatStyle] = None
        pending_cmt = ""
        has_addr_comments = False
        # (raw64, data_start, data_end, style, comment_header)
        raw_frames: List[Tuple[bytes, int, int, ByteFormatStyle, str]] = []

        while j < n_lines:
            cur_raw = lines[j].rstrip("\r\n")
            cur_strip = cur_raw.strip()
            if not cur_strip or cur_strip.startswith("//") or cur_strip.startswith(";"):
                if cur_strip.startswith("//") or cur_strip.startswith(";"):
                    if not cur_vals:
                        pending_cmt = cur_strip
                # Look ahead past blank/comment lines to see if more `.byte` data belongs to this origin block
                k = j + 1
                while k < n_lines:
                    nxt_strip = lines[k].strip()
                    if not nxt_strip or nxt_strip.startswith("//") or nxt_strip.startswith(";"):
                        k += 1
                        continue
                    break
                if (
                    k < n_lines
                    and not _LABEL_LINE_RE.match(lines[k].rstrip("\r\n"))
                    and not _ORIGIN_LINE_RE.match(lines[k].rstrip("\r\n"))
                    and not _ADDR_BYTE_LINE_RE.match(lines[k].rstrip("\r\n"))
                    and _BYTE_DIR_RE.match(_strip_asm_comment(lines[k].rstrip("\r\n")))
                ):
                    j += 1
                    continue
                break
            if _LABEL_LINE_RE.match(cur_raw) or _ORIGIN_LINE_RE.match(cur_raw):
                break
            if _ADDR_BYTE_LINE_RE.match(cur_raw):
                has_addr_comments = True
                break
            bm = _BYTE_DIR_RE.match(_strip_asm_comment(cur_raw))
            if not bm:
                break
            line_vals = [v for part in bm.group(3).split(",") if (v := _parse_asm_byte_token(part)) is not None]
            if not line_vals:
                break
            if f_data_start is None:
                f_data_start = offsets[j]
                f_style = _detect_line_style(cur_raw, len(line_vals))
            cur_vals.extend(line_vals)
            f_data_end = offsets[j] + len(cur_raw)
            if len(cur_vals) >= 64:
                raw64 = bytes(cur_vals[:64])
                st = f_style or ByteFormatStyle()
                if st.radix == "bin" and "$" in _strip_asm_comment(cur_raw):
                    st.pad_hex = True
                raw_frames.append((raw64, f_data_start, f_data_end, st, pending_cmt))
                cur_vals = cur_vals[64:]
                f_data_start = None
                f_style = None
                pending_cmt = ""
            j += 1

        # Also accept a single 63-byte frame with no pad byte
        if len(cur_vals) == 63 and f_data_start is not None and not raw_frames:
            raw_frames.append((bytes(cur_vals) + b"\x00", f_data_start, f_data_end, f_style or ByteFormatStyle(), pending_cmt))
            cur_vals = []

        all_vals = [b for rf in raw_frames for b in rf[0]]
        if (
            not has_addr_comments
            and not cur_vals
            and raw_frames
            and not any(s <= raw_frames[0][1] < e for s, e in excluded_ranges)
            and _looks_like_sprite_block(seg_name or f"sprites_{origin_addr:04x}", all_vals)
        ):
            raw_blocks = [rf[0] for rf in raw_frames]
            if any(sum(1 for b in rb[:63] if b != 0) >= 2 for rb in raw_blocks):
                guessed_mode = _guess_c64_mode_from_context(text, raw_blocks)
                grp_name = seg_name or f"Sprites_${origin_addr:04X}"
                frames: List[MultiPlatformSpriteFrame] = []
                spans: List[FrameSpanInfo] = []
                for fi, (rb, ds, de, st, cmt) in enumerate(raw_frames):
                    cmt_clean = re.sub(r"^(?://|;)\s*", "", cmt).strip()
                    flbl = cmt_clean or (f"{grp_name}_{fi}" if len(raw_frames) > 1 else grp_name)
                    frames.append(
                        decode_c64_64bytes(
                            rb,
                            mode=guessed_mode,
                            color=main_c,
                            mc1=mc1,
                            mc2=mc2,
                            bg_color=bg,
                            name=flbl,
                        )
                    )
                    spans.append(
                        FrameSpanInfo(
                            label=flbl,
                            start_offset=ds,
                            end_offset=de,
                            data_start_offset=ds,
                            data_end_offset=de,
                            raw_bytes=rb,
                            color=main_c,
                            multicolor=(guessed_mode == "multicolor"),
                            bank_index=fi,
                            comment_header=cmt,
                            style=st,
                            base_address=origin_addr + fi * 64,
                        )
                    )
                g_start = spans[0].data_start_offset
                g_end = spans[-1].data_end_offset
                groups.append(
                    DiscoveredSpriteGroup(
                        group_id=f"origin:{origin_addr:04X}:{offsets[i]}",
                        name=grp_name,
                        format_kind="asm_origin_block",
                        source_kind=source_kind,
                        file_path=file_path,
                        mode=guessed_mode,
                        mc1=mc1,
                        mc2=mc2,
                        bg_color=bg,
                        frames=frames,
                        frame_spans=spans,
                        group_start_offset=g_start,
                        group_end_offset=g_end,
                        line_number=_line_number_at(text, offsets[i]),
                        source_snapshot=text[g_start:g_end],
                        origin_address=origin_addr,
                    )
                )
            i = j
        else:
            i += 1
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
        groups: List[DiscoveredSpriteGroup] = []
    else:
        guessed_mode = _guess_c64_mode_from_context(text, [sp.raw_bytes for sp in found_spans])

        # Group consecutive frames that either share the same data_start_offset (single multi-frame label)
        # OR share the same animation stem (`hero_frame_0`, `hero_frame_1`, `hero_frame_2`)!
        groups = []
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
                    source_snapshot=text[cluster[0].start_offset : cluster[-1].end_offset],
                )
            )
            idx = k

    # Discover unlabeled `* = $XXXX "Sprites"` / `.pc = $XXXX` sprite blocks
    covered = [(g.group_start_offset, g.group_end_offset) for g in groups]
    origin_groups = _scan_asm_origin_blocks(
        text,
        source_kind=source_kind,
        file_path=file_path,
        excluded_ranges=covered,
    )
    if origin_groups:
        groups.extend(origin_groups)
        covered.extend((g.group_start_offset, g.group_end_offset) for g in origin_groups)

    # Also discover any unlabeled 64-byte sprites inside decompiled `.byte ... // $XXXX` memory dumps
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
    r"(?:(?:align\s*\(\s*64\s*\)|__striped|static|const)\s+)*"
    r"(?:unsigned\s+)?(?:char|uint8_t|byte)\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)\s*((?:\[\s*\d*\s*\])+)\s*=\s*\{([\s\S]*?)\}\s*;",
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
        dims_text = m.group(2)
        body = m.group(3)
        # Skip non-sprite lookup/charset arrays unless explicitly sprite-named
        low_name = arr_name.lower()
        if "spr" not in low_name and "sprite" not in low_name and _NON_SPRITE_LABEL_RE.search(low_name):
            continue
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
        if len(vals) >= 128 and not _looks_like_sprite_block(arr_name, vals):
            continue
        if len(vals) == 63:
            vals.append(0)
        n_frames = len(vals) // 64
        brace_open = m.start(3)
        brace_close = m.end(3)
        is_2d = ("{" in clean_body) or (dims_text.count("[") >= 2)
        upper_hex = sum(1 for t in raw_tokens if t.startswith(("0x", "0X")) and any(c in "ABCDEF" for c in t[2:]))
        lower_hex = sum(1 for t in raw_tokens if t.startswith(("0x", "0X")) and any(c in "abcdef" for c in t[2:]))
        c_upper = upper_hex > lower_hex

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
                    c_is_2d=is_2d,
                    c_dims_span=(m.start(2), m.end(2)),
                    c_dims_text=dims_text,
                    c_uppercase_hex=c_upper,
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
                source_snapshot=text[m.start() : m.end()],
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
_PY_DICT_ART_RE = re.compile(
    r"^([ \t]*)([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\{([\s\S]*?)\n\1\}",
    re.MULTILINE,
)
_PY_ART_CALL_RE = re.compile(
    r'(?:["\']([^"\']+)["\']\s*:\s*)?\bart\s*\(([\s\S]*?)\)',
    re.MULTILINE,
)
_PY_ASCII_ROW_RE = re.compile(r'([ \t]*)(["\'])([.KFG0123#ts]{12}|[.KFG0123#ts]{24})\2')


def _decode_py_ascii_rows(
    rows: List[str],
    *,
    name: str,
    mc1: int,
    mc2: int,
    top: int = 0,
) -> Tuple[MultiPlatformSpriteFrame, str, int, Tuple[str, str, str, str]]:
    """Decode 12-wide MC, 24-wide double-MC, or 24-wide hires ASCII rows into a C64 frame."""
    row_len = len(rows[0])
    all_chars = set("".join(rows))
    if row_len == 12:
        mode = "multicolor"
        w = 24
        frame = MultiPlatformSpriteFrame(
            platform="c64", mode="multicolor", width=24, height=21, name=name, color_slots=[0, mc1, 12, mc2]
        )
        cmap = {".": 0, "0": 0, "K": 1, "1": 1, "F": 2, "2": 2, "G": 3, "3": 3, "t": 1, "s": 3}
        for i, r in enumerate(rows):
            y = top + i
            if 0 <= y < 21:
                for cx, ch in enumerate(r):
                    frame.set_pixel(cx * 2, y, cmap.get(ch, 0))
        ascii_chars = (".", "K", "F", "G") if any(c in all_chars for c in "KFG.") else ("0", "1", "2", "3")
    elif any(c in all_chars for c in "KFGts"):
        mode = "multicolor"
        w = 48
        frame = MultiPlatformSpriteFrame(
            platform="c64", mode="multicolor", width=48, height=21, name=name, color_slots=[0, mc1, 12, mc2]
        )
        cmap = {".": 0, "K": 1, "F": 2, "G": 3, "t": 1, "s": 3}
        for i, r in enumerate(rows):
            y = top + i
            if 0 <= y < 21:
                for cx, ch in enumerate(r):
                    frame.set_pixel(cx * 2, y, cmap.get(ch, 0))
        ascii_chars = (".", "K", "F", "G")
    else:
        mode = "hires"
        w = 24
        frame = MultiPlatformSpriteFrame(
            platform="c64", mode="hires", width=24, height=21, name=name, color_slots=[0, 1]
        )
        for i, r in enumerate(rows):
            y = top + i
            if 0 <= y < 21:
                for x, ch in enumerate(r):
                    if ch not in (".", "0"):
                        frame.set_pixel(x, y, 1)
        ascii_chars = (".", "#", "#", "#") if "#" in all_chars else ("0", "1", "1", "1")
    return frame, mode, w, ascii_chars


def scan_python_sprites(
    text: str,
    *,
    source_kind: str = "editor_buffer",
    file_path: Optional[Path] = None,
) -> List[DiscoveredSpriteGroup]:
    """Scan Python sprite definition files for 21-row C64 ASCII lists and `art(...)` blocks."""
    if not text or not text.strip():
        return []
    groups: List[DiscoveredSpriteGroup] = []
    # Check optional MC0 / MC1 constants (combined or separate lines)
    mc1, mc2 = 0, 1
    m_mc = re.search(r"\bMC0\s*,\s*MC1\s*=\s*(\d+)\s*,\s*(\d+)", text)
    if m_mc:
        mc1, mc2 = int(m_mc.group(1)) & 0x0F, int(m_mc.group(2)) & 0x0F
    else:
        m0 = re.search(r"^[ \t]*MC0\s*=\s*(\d+)", text, re.MULTILINE)
        m1 = re.search(r"^[ \t]*MC1\s*=\s*(\d+)", text, re.MULTILINE)
        if m0:
            mc1 = int(m0.group(1)) & 0x0F
        if m1:
            mc2 = int(m1.group(1)) & 0x0F

    # 1. Standard 21-row Python lists (`VAR = [ "...", ... ]`)
    for m in _PY_LIST_RE.finditer(text):
        var_name = m.group(2)
        body = m.group(3)
        row_matches = list(_PY_ASCII_ROW_RE.finditer(body))
        rows = [rm.group(3) for rm in row_matches]
        if len(rows) != 21:
            continue
        row_len = len(rows[0])
        if not all(len(r) == row_len for r in rows):
            continue

        frame, mode, w, ascii_chars = _decode_py_ascii_rows(rows, name=var_name, mc1=mc1, mc2=mc2, top=0)
        py_indent = row_matches[0].group(1) or (m.group(1) + "    ")
        py_quote = row_matches[0].group(2) or '"'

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
            py_indent=py_indent,
            py_quote=py_quote,
            original_ascii_rows=list(rows),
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
                source_snapshot=text[m.start() : m.end()],
            )
        )

    # 2. Grouped `sprite_tool.py` dictionary `art(...)` blocks (e.g. `HELI_BODY = { "N": art(...), ... }`)
    claimed_art_ranges: List[Tuple[int, int]] = []
    for dm in _PY_DICT_ART_RE.finditer(text):
        dict_name = dm.group(2)
        dict_body = dm.group(3)
        dict_body_start = dm.start(3)
        sub_frames: List[MultiPlatformSpriteFrame] = []
        sub_spans: List[FrameSpanInfo] = []
        grp_mode = "multicolor"
        grp_w = 24

        for am in _PY_ART_CALL_RE.finditer(dict_body):
            key_lbl = am.group(1) or f"f{len(sub_frames)}"
            arg_body = am.group(2)
            row_matches = list(_PY_ASCII_ROW_RE.finditer(arg_body))
            rows = [rm.group(3) for rm in row_matches]
            if not (3 <= len(rows) <= 21):
                continue
            row_len = len(rows[0])
            if not all(len(r) == row_len for r in rows):
                continue
            m_top = re.search(r"\btop\s*=\s*(\d+)", arg_body)
            top_val = int(m_top.group(1)) if m_top else 0
            if top_val + len(rows) > 21:
                continue

            flbl = f"{dict_name}[{key_lbl}]"
            frame, mode, w, ascii_chars = _decode_py_ascii_rows(rows, name=flbl, mc1=mc1, mc2=mc2, top=top_val)
            grp_mode = mode
            grp_w = w
            abs_call_start = dict_body_start + am.start()
            abs_call_end = dict_body_start + am.end()
            abs_arg_start = dict_body_start + am.start(2)
            abs_arg_end = dict_body_start + am.end(2)
            claimed_art_ranges.append((abs_call_start, abs_call_end))

            sub_frames.append(frame)
            sub_spans.append(
                FrameSpanInfo(
                    label=flbl,
                    start_offset=abs_call_start,
                    end_offset=abs_call_end,
                    data_start_offset=abs_arg_start,
                    data_end_offset=abs_arg_end,
                    raw_bytes=frame.to_c64_bytes(),
                    color=12 if mode == "multicolor" else 1,
                    multicolor=(mode == "multicolor"),
                    ascii_chars=ascii_chars,
                    py_art_top=top_val,
                    py_art_has_top_kw=bool(m_top),
                    py_art_inline_close=(not arg_body.endswith(("\n", "\r", ","))),
                    py_indent=row_matches[0].group(1) or "        ",
                    py_quote=row_matches[0].group(2) or '"',
                    original_ascii_rows=list(rows),
                )
            )

        if sub_frames:
            groups.append(
                DiscoveredSpriteGroup(
                    group_id=f"pyart:{dict_name}:{dm.start()}",
                    name=dict_name,
                    format_kind="py_ascii_art",
                    source_kind=source_kind,
                    file_path=file_path,
                    mode=grp_mode,
                    width=grp_w,
                    height=21,
                    mc1=mc1,
                    mc2=mc2,
                    bg_color=0,
                    frames=sub_frames,
                    frame_spans=sub_spans,
                    group_start_offset=dm.start(),
                    group_end_offset=dm.end(),
                    line_number=_line_number_at(text, dm.start()),
                    source_snapshot=text[dm.start() : dm.end()],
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
                txt = cand.read_bytes().decode("utf-8", errors="ignore")
            except OSError:
                continue
            found = scan_text_for_sprites(txt, source_kind="file", file_path=cand)
            results.extend(found)

    return results


# =============================================================================
# 5. Anchored Relocation & Surgical Precision Round-Trip Re-Inserter
# =============================================================================

def _format_byte_list_table(
    values: Sequence[int],
    *,
    hex_mode: bool = True,
    per_line: int = 16,
    indent: str = "    ",
    newline: str = "\n",
) -> str:
    lines: List[str] = []
    for i in range(0, len(values), per_line):
        chunk = values[i : i + per_line]
        if hex_mode:
            lines.append(f"{indent}.byte " + ",".join(f"${v & 0xFF:02X}" for v in chunk))
        else:
            lines.append(f"{indent}.byte " + ",".join(str(int(v)) for v in chunk))
    return newline.join(lines)


def _count_changed_bytes(
    old_spans: Sequence[FrameSpanInfo],
    updated_frames: Sequence[MultiPlatformSpriteFrame],
    limit_count: Optional[int] = None,
) -> int:
    """Count exact byte differences between original spans and updated frames."""
    n_new = len(updated_frames) if limit_count is None else min(len(updated_frames), limit_count)
    n_old = len(old_spans)
    changed = 0
    for i in range(min(n_old, n_new)):
        a = old_spans[i].raw_bytes[:64]
        b = updated_frames[i].to_c64_bytes()[:64]
        changed += sum(1 for x, y in zip(a, b) if x != y)
    changed += abs(n_new - n_old) * 64
    return changed


def _shift_group_offsets(group: DiscoveredSpriteGroup, delta: int, text: str) -> DiscoveredSpriteGroup:
    """Return a shallow-copied group with all source offsets shifted by `delta`."""
    new_spans: List[FrameSpanInfo] = []
    for sp in group.frame_spans:
        new_spans.append(
            FrameSpanInfo(
                label=sp.label,
                start_offset=sp.start_offset + delta,
                end_offset=sp.end_offset + delta,
                data_start_offset=sp.data_start_offset + delta,
                data_end_offset=sp.data_end_offset + delta,
                raw_bytes=sp.raw_bytes,
                color=sp.color,
                multicolor=sp.multicolor,
                bank_index=sp.bank_index,
                comment_header=sp.comment_header,
                style=sp.style,
                ascii_chars=sp.ascii_chars,
                byte_spans=[(s + delta, e + delta, u) for (s, e, u) in sp.byte_spans],
                base_address=sp.base_address,
                raw_color_byte=sp.raw_color_byte,
                loaded_color=sp.loaded_color,
                c_is_2d=sp.c_is_2d,
                c_dims_span=(sp.c_dims_span[0] + delta, sp.c_dims_span[1] + delta) if sp.c_dims_span else None,
                c_dims_text=sp.c_dims_text,
                c_uppercase_hex=sp.c_uppercase_hex,
                py_art_top=sp.py_art_top,
                py_art_has_top_kw=sp.py_art_has_top_kw,
                py_art_inline_close=sp.py_art_inline_close,
                py_indent=sp.py_indent,
                py_quote=sp.py_quote,
                original_ascii_rows=list(sp.original_ascii_rows),
            )
        )
    new_start = group.group_start_offset + delta
    new_end = group.group_end_offset + delta
    return DiscoveredSpriteGroup(
        group_id=group.group_id,
        name=group.name,
        format_kind=group.format_kind,
        source_kind=group.source_kind,
        file_path=group.file_path,
        mode=group.mode,
        width=group.width,
        height=group.height,
        mc1=group.mc1,
        mc2=group.mc2,
        bg_color=group.bg_color,
        frames=list(group.frames),
        frame_spans=new_spans,
        group_start_offset=new_start,
        group_end_offset=new_end,
        line_number=_line_number_at(text, new_start),
        source_snapshot=text[new_start:new_end],
        origin_address=group.origin_address,
        bank_const_name=group.bank_const_name,
        bank_start_index=group.bank_start_index,
        bank_colours_span=group.bank_colours_span,
        bank_mc_span=group.bank_mc_span,
    )


def _cached_group_matches_source(source_text: str, group: DiscoveredSpriteGroup) -> bool:
    """Verify whether `group`'s cached character offsets still point to the exact expected code."""
    n = len(source_text)
    if not (0 <= group.group_start_offset <= group.group_end_offset <= n):
        return False

    if group.format_kind == "asm_addr_dump":
        for sp in group.frame_spans:
            if len(sp.byte_spans) != 64:
                return False
            for bi, (ts, te, _u) in enumerate(sp.byte_spans):
                if not (0 <= ts < te <= n):
                    return False
                if _parse_asm_byte_token(source_text[ts:te]) != sp.raw_bytes[bi]:
                    return False
        if group.source_snapshot:
            return source_text[group.group_start_offset : group.group_end_offset] == group.source_snapshot
        return True

    if group.source_snapshot:
        return source_text[group.group_start_offset : group.group_end_offset] == group.source_snapshot
    return True


def _resolve_live_group_in_source(
    source_text: str,
    group: DiscoveredSpriteGroup,
) -> Tuple[DiscoveredSpriteGroup, bool]:
    """
    Guarantee re-insertion lands at the exact right point in `source_text`.
    If the user edited lines elsewhere in the editor since scanning (shifting offsets),
    automatically re-locate the exact matching sprite group by RAM address, bank constant,
    label sequence, or unique source snapshot instead of splicing at a stale offset.
    """
    if _cached_group_matches_source(source_text, group):
        return group, False

    # 1. Address-tagged decompiled dump: relocate directly by exact RAM `base_address`!
    if group.format_kind == "asm_addr_dump":
        addr_map, use_upper = _parse_addr_comment_map(source_text)
        reloc_spans: List[FrameSpanInfo] = []
        for sp in group.frame_spans:
            if sp.base_address is None:
                raise ValueError(f"Cannot relocate address-dump sprite '{sp.label}' without base_address.")
            addr = sp.base_address
            if not all((addr + k) in addr_map for k in range(64)):
                raise ValueError(
                    f"Could not locate sprite ${addr:04X} in current source — its `.byte ... // $XXXX` block may have been removed."
                )
            b_spans = [(addr_map[addr + k][1], addr_map[addr + k][2], use_upper) for k in range(64)]
            live_raw = bytes(addr_map[addr + k][0] for k in range(64))
            reloc_spans.append(
                FrameSpanInfo(
                    label=sp.label,
                    start_offset=b_spans[0][0],
                    end_offset=b_spans[-1][1],
                    data_start_offset=b_spans[0][0],
                    data_end_offset=b_spans[-1][1],
                    raw_bytes=live_raw,
                    color=sp.color,
                    multicolor=sp.multicolor,
                    byte_spans=b_spans,
                    base_address=addr,
                )
            )
        new_start = reloc_spans[0].start_offset
        new_end = reloc_spans[-1].end_offset
        live_grp = DiscoveredSpriteGroup(
            group_id=group.group_id,
            name=group.name,
            format_kind=group.format_kind,
            source_kind=group.source_kind,
            file_path=group.file_path,
            mode=group.mode,
            width=group.width,
            height=group.height,
            mc1=group.mc1,
            mc2=group.mc2,
            bg_color=group.bg_color,
            frames=list(group.frames),
            frame_spans=reloc_spans,
            group_start_offset=new_start,
            group_end_offset=new_end,
            line_number=_line_number_at(source_text, new_start),
            source_snapshot=source_text[new_start:new_end],
        )
        return live_grp, True

    # 2. Re-scan with matching language scanner and match by stable identity
    if group.format_kind == "c_array":
        candidates = scan_c_sprites(source_text, source_kind=group.source_kind, file_path=group.file_path)
    elif group.format_kind in ("py_ascii_list", "py_ascii_art"):
        candidates = scan_python_sprites(source_text, source_kind=group.source_kind, file_path=group.file_path)
    else:
        candidates = scan_asm_sprites(source_text, source_kind=group.source_kind, file_path=group.file_path)

    same_kind = [c for c in candidates if c.format_kind == group.format_kind]

    # Priority A: exact `bank_const_name` (for `sprite_tool.py` banks)
    if group.bank_const_name:
        m = [c for c in same_kind if c.bank_const_name == group.bank_const_name]
        if len(m) == 1:
            return m[0], True

    # Priority B: exact `origin_address` (for `* = $XXXX` origin blocks)
    if group.origin_address is not None:
        m = [c for c in same_kind if c.origin_address == group.origin_address]
        if len(m) == 1:
            return m[0], True

    # Priority C: exact group name + frame label sequence
    orig_labels = [sp.label for sp in group.frame_spans]
    m = [c for c in same_kind if c.name == group.name and [sp.label for sp in c.frame_spans] == orig_labels]
    if len(m) == 1:
        return m[0], True

    # Priority D: unique group name match
    m = [c for c in same_kind if c.name == group.name]
    if len(m) == 1:
        return m[0], True

    # Priority E: unique raw_bytes fingerprint of frame 0
    if group.frame_spans:
        fp0 = group.frame_spans[0].raw_bytes
        m = [c for c in same_kind if c.frame_spans and c.frame_spans[0].raw_bytes == fp0]
        if len(m) == 1:
            return m[0], True

    # Priority F: unique exact snapshot substring search (e.g. if surrounding code shifted)
    if group.source_snapshot:
        first_pos = source_text.find(group.source_snapshot)
        if first_pos != -1 and source_text.find(group.source_snapshot, first_pos + 1) == -1:
            return _shift_group_offsets(group, first_pos - group.group_start_offset, source_text), True

    raise ValueError(
        f"Could not safely locate sprite group '{group.name}' in the current source — "
        f"it may have been deleted, renamed, or modified externally. Re-run 'Find in Game' first."
    )


def _infer_next_asm_label(existing_spans: Sequence[FrameSpanInfo], group_name: str, idx: int) -> str:
    """Match the existing label numbering pattern (`hero_frame_2` -> `hero_frame_3`, `spr_1` -> `spr_2`)."""
    if existing_spans:
        last_lbl = existing_spans[-1].label
        m = re.match(r"^(.*?)(\d+)$", last_lbl)
        if m:
            prefix = m.group(1)
            width = len(m.group(2))
            next_num = int(m.group(2)) + (idx - (len(existing_spans) - 1))
            return f"{prefix}{next_num:0{width}d}" if width > 1 and m.group(2).startswith("0") else f"{prefix}{next_num}"
    return f"{group_name}_frame_{idx}"


def _update_bank_tables_and_consts(
    text: str,
    group: DiscoveredSpriteGroup,
    updated_frames: List[MultiPlatformSpriteFrame],
    delta_frames: int,
    newline: str = "\n",
) -> str:
    """Update `sprite_colours`, `sprite_multicolor`, `SPR_COUNT`, `.const SPR_*`, header counts, and frame indices."""
    start_idx = group.bank_start_index
    old_cnt = len(group.frame_spans)
    new_cnt = len(updated_frames)

    # 1. Rebuild sprite_colours and sprite_multicolor tables if present (preserving $FF faction sentinels!)
    replacements: List[Tuple[int, int, str]] = []

    cols_vals, cols_span = _parse_byte_table_after_label(text, "sprite_colours")
    if cols_span is not None and start_idx + old_cnt <= len(cols_vals):
        all_faction = bool(group.frame_spans) and all(sp.raw_color_byte == 0xFF for sp in group.frame_spans)
        ref_loaded_col = group.frame_spans[-1].loaded_color if group.frame_spans else None
        new_cols: List[int] = []
        for fi, f in enumerate(updated_frames):
            slot_col = (
                f.color_slots[2]
                if (f.mode == "multicolor" and len(f.color_slots) > 2)
                else (f.color_slots[1] if len(f.color_slots) > 1 else 1)
            )
            if (
                fi < len(group.frame_spans)
                and group.frame_spans[fi].raw_color_byte == 0xFF
                and slot_col == group.frame_spans[fi].loaded_color
            ) or (fi >= len(group.frame_spans) and all_faction and slot_col == ref_loaded_col):
                new_cols.append(0xFF)
            else:
                new_cols.append(slot_col & 0x0F)
        merged_cols = cols_vals[:start_idx] + new_cols + cols_vals[start_idx + old_cnt :]
        replacements.append(
            (cols_span[0], cols_span[1], _format_byte_list_table(merged_cols, hex_mode=True, newline=newline))
        )

    mc_vals, mc_span = _parse_byte_table_after_label(text, "sprite_multicolor")
    if mc_span is not None and start_idx + old_cnt <= len(mc_vals):
        new_mcs = [1 if f.mode == "multicolor" else 0 for f in updated_frames]
        merged_mcs = mc_vals[:start_idx] + new_mcs + mc_vals[start_idx + old_cnt :]
        replacements.append(
            (mc_span[0], mc_span[1], _format_byte_list_table(merged_mcs, hex_mode=False, newline=newline))
        )

    # Apply table edits from bottom to top so offsets stay valid
    for s, e, rep in sorted(replacements, key=lambda r: r[0], reverse=True):
        text = text[:s] + rep + text[e:]

    # 2. If frame count changed, update SPR_COUNT, `.const SPR_*`, header byte count, and later frame index comments
    if delta_frames != 0:
        new_total: Optional[int] = None

        def _bump_const(m: re.Match) -> str:
            nonlocal new_total
            cname = m.group(1)
            val = int(m.group(2))
            if cname.upper() == "SPR_COUNT":
                new_total = max(0, val + delta_frames)
                return f".const {cname} = {new_total}"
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

        # Update `// 113 sprites x 64 bytes = 7232 bytes` header summary if present
        if new_total is not None:
            text = re.sub(
                r"(//\s*)\d+(\s+sprites\s+x\s+64\s+bytes\s*=\s*)\d+(\s+bytes)",
                rf"\g<1>{new_total}\g<2>{new_total * 64}\g<3>",
                text,
                count=1,
            )

        # Renumber `//  NNN  label` comments inside `sprite_bank:` for frames after the edited group
        m_bank = re.search(r"^[ \t]*sprite_bank:[ \t]*(?://[^\r\n]*)?\r?$", text, re.MULTILINE)
        if m_bank:
            bank_tail = text[m_bank.end() :]
            old_after_start = start_idx + old_cnt

            def _renumber_cmt(cm: re.Match) -> str:
                old_num = int(cm.group(2))
                if old_num >= old_after_start:
                    new_num = max(0, old_num + delta_frames)
                    return f"{cm.group(1)} {new_num:3d}{cm.group(3)}"
                return cm.group(0).rstrip("\r")

            bank_tail = re.sub(
                r"^([ \t]*//)[ \t]+(\d+)([ \t]+\S[^\r\n]*)\r?$",
                lambda cm: _renumber_cmt(cm) + ("\r" if cm.group(0).endswith("\r") else ""),
                bank_tail,
                flags=re.MULTILINE,
            )
            text = text[: m_bank.end()] + bank_tail

    return text


def _encode_py_ascii_row(
    frame: MultiPlatformSpriteFrame,
    y: int,
    ascii_chars: Tuple[str, str, str, str],
    orig_row: Optional[str] = None,
) -> str:
    """Encode one row of `frame` back to ASCII while preserving special legend chars (`t`/`s`) on untouched pixels."""
    c0, c1, c2, c3 = ascii_chars
    step = frame.step_x
    chars: List[str] = []
    for ci, x in enumerate(range(0, frame.width, step)):
        v = frame.get_pixel(x, y)
        if frame.mode == "multicolor":
            slot = v & 0x03
            if orig_row is not None and ci < len(orig_row):
                och = orig_row[ci]
                if (och == "t" and slot == 1) or (och == "s" and slot == 3):
                    chars.append(och)
                    continue
            chars.append((c0, c1, c2, c3)[slot])
        else:
            chars.append(c1 if v > 0 else c0)
    return "".join(chars)


def _update_c_dims_text(dims_text: str, old_frames: int, new_frames: int, is_2d: bool) -> str:
    """Update explicit numeric C array bounds when frame count changes (`[2][64]` -> `[3][64]`, `[64]` -> `[128]`)."""
    if old_frames == new_frames:
        return dims_text
    if is_2d:
        m = re.match(r"^\[\s*(\d+)\s*\](\[\s*\d*\s*\])$", dims_text)
        if m and int(m.group(1)) == old_frames:
            return f"[{new_frames}]{m.group(2)}"
        return dims_text
    m1 = re.match(r"^\[\s*(\d+)\s*\]$", dims_text)
    if m1 and int(m1.group(1)) in (old_frames * 64, old_frames * 64 - 1):
        return f"[{new_frames * 64}]"
    return dims_text


def reinsert_sprite_group_detailed(
    source_text: str,
    group: DiscoveredSpriteGroup,
    updated_frames: List[MultiPlatformSpriteFrame],
) -> ReinsertResult:
    """
    Verify & relocate `group` inside `source_text`, then surgically re-insert `updated_frames`
    at the exact right location — returning full line, relocation, and byte-diff metadata.
    """
    if not updated_frames:
        raise ValueError("Cannot re-insert an empty frame list.")

    live_group, relocated = _resolve_live_group_in_source(source_text, group)
    nl = _detect_newline(source_text)
    note = "auto-relocated after editor changes" if relocated else ""

    # --- Case 1: `sprite_tool.py` sprite bank group ---
    if live_group.format_kind == "asm_bank_group":
        ref_style = live_group.frame_spans[0].style if live_group.frame_spans else ByteFormatStyle()
        blocks: List[str] = []
        for idx, frame in enumerate(updated_frames):
            abs_idx = live_group.bank_start_index + idx
            if idx < len(live_group.frame_spans) and live_group.frame_spans[idx].comment_header:
                header = live_group.frame_spans[idx].comment_header
            else:
                header = f"// {abs_idx:3d}  {live_group.name} {frame.name or f'f{idx}'}"
            raw64 = frame.to_c64_bytes()[:64]
            blocks.append(f"{header}{nl}{_format_c64_bytes_block(raw64, ref_style, newline=nl)}")
        replacement = nl.join(blocks)
        updated = source_text[: live_group.group_start_offset] + replacement + source_text[live_group.group_end_offset :]
        delta = len(updated_frames) - len(live_group.frame_spans)
        updated = _update_bank_tables_and_consts(updated, live_group, updated_frames, delta, newline=nl)
        s_line = _line_number_at(updated, min(live_group.group_start_offset, len(updated)))
        e_line = s_line + replacement.count("\n")
        return ReinsertResult(
            updated_text=updated,
            start_line=s_line,
            end_line=e_line,
            bytes_changed=_count_changed_bytes(live_group.frame_spans, updated_frames),
            frames_written=len(updated_frames),
            relocated=relocated,
            note=note,
        )

    # --- Case 2: Standalone or consecutive labeled `.asm` sprite frames ---
    if live_group.format_kind == "asm_labeled_frames":
        ref_style = (
            live_group.frame_spans[0].style
            if live_group.frame_spans
            else ByteFormatStyle(bytes_per_line=3, row_comments=True)
        )
        single_label_block = (
            len(live_group.frame_spans) > 1
            and all(sp.data_start_offset == live_group.frame_spans[0].data_start_offset for sp in live_group.frame_spans)
        )
        if single_label_block:
            first_span = live_group.frame_spans[0]
            raw_blocks = [_format_c64_bytes_block(f.to_c64_bytes()[:64], ref_style, newline=nl) for f in updated_frames]
            rep = nl.join(raw_blocks)
            updated = source_text[: first_span.data_start_offset] + rep + source_text[first_span.data_end_offset :]
            s_line = _line_number_at(updated, first_span.start_offset)
            e_line = s_line + rep.count("\n") + 1
            return ReinsertResult(
                updated_text=updated,
                start_line=s_line,
                end_line=e_line,
                bytes_changed=_count_changed_bytes(live_group.frame_spans, updated_frames),
                frames_written=len(updated_frames),
                relocated=relocated,
                note=note,
            )

        # Surgical per-frame replacement: preserves EVERY label, inline comment, `.align 64`, and inter-frame gap!
        spans = live_group.frame_spans
        old_cnt = len(spans)
        new_cnt = len(updated_frames)
        edits: List[Tuple[int, int, str]] = []

        # 1) Patch existing frames in-place at `data_start_offset..data_end_offset`
        for idx in range(min(old_cnt, new_cnt)):
            sp = spans[idx]
            raw64 = updated_frames[idx].to_c64_bytes()[:64]
            edits.append((sp.data_start_offset, sp.data_end_offset, _format_c64_bytes_block(raw64, sp.style, newline=nl)))

        # 2) Append newly added frames immediately after the last existing frame (matching inter-frame `.align 64` if used)
        if new_cnt > old_cnt:
            colon = "" if ref_style.directive.startswith("!") else ":"
            inter_prefix = nl
            if old_cnt >= 2:
                gap = source_text[spans[-2].end_offset : spans[-1].start_offset]
                m_align = re.search(r"^[ \t]*\.align\s+64[ \t]*\r?$", gap, re.MULTILINE | re.IGNORECASE)
                if m_align:
                    inter_prefix = f"{nl}{m_align.group(0).rstrip()}{nl}"
                elif gap.count("\n") >= 2:
                    inter_prefix = nl + nl
            extra_blocks: List[str] = []
            for idx in range(old_cnt, new_cnt):
                lbl = _infer_next_asm_label(spans, live_group.name, idx)
                raw64 = updated_frames[idx].to_c64_bytes()[:64]
                extra_blocks.append(f"{inter_prefix}{lbl}{colon}{nl}{_format_c64_bytes_block(raw64, ref_style, newline=nl)}")
            last_end = spans[-1].data_end_offset
            edits.append((last_end, last_end, "".join(extra_blocks)))

        # 3) Cleanly remove trailing frames if user deleted frames from the animation
        if new_cnt < old_cnt:
            del_start = spans[new_cnt - 1].end_offset
            del_end = spans[-1].end_offset
            edits.append((del_start, del_end, ""))

        updated = source_text
        for s, e, rep in sorted(edits, key=lambda item: (item[0], item[1]), reverse=True):
            updated = updated[:s] + rep + updated[e:]

        s_line = _line_number_at(updated, spans[0].start_offset)
        e_line = _line_number_at(updated, min(len(updated), spans[min(old_cnt, new_cnt) - 1].data_end_offset))
        return ReinsertResult(
            updated_text=updated,
            start_line=s_line,
            end_line=max(s_line, e_line),
            bytes_changed=_count_changed_bytes(spans, updated_frames),
            frames_written=new_cnt,
            relocated=relocated,
            note=note,
        )

    # --- Case 2b: Unlabeled `* = $XXXX "Sprites"` / `.pc = $XXXX` origin block ---
    if live_group.format_kind == "asm_origin_block":
        spans = live_group.frame_spans
        old_cnt = len(spans)
        new_cnt = len(updated_frames)
        ref_style = spans[0].style if spans else ByteFormatStyle(bytes_per_line=3)
        edits = []
        for idx in range(min(old_cnt, new_cnt)):
            sp = spans[idx]
            raw64 = updated_frames[idx].to_c64_bytes()[:64]
            edits.append((sp.data_start_offset, sp.data_end_offset, _format_c64_bytes_block(raw64, sp.style, newline=nl)))
        if new_cnt > old_cnt:
            extra_blocks = []
            for idx in range(old_cnt, new_cnt):
                raw64 = updated_frames[idx].to_c64_bytes()[:64]
                extra_blocks.append(f"{nl}{nl}// Frame {idx}{nl}{_format_c64_bytes_block(raw64, ref_style, newline=nl)}")
            last_end = spans[-1].data_end_offset
            edits.append((last_end, last_end, "".join(extra_blocks)))
        if new_cnt < old_cnt:
            del_start = spans[new_cnt - 1].data_end_offset
            del_end = spans[-1].data_end_offset
            edits.append((del_start, del_end, ""))
        updated = source_text
        for s, e, rep in sorted(edits, key=lambda item: (item[0], item[1]), reverse=True):
            updated = updated[:s] + rep + updated[e:]
        s_line = _line_number_at(updated, spans[0].data_start_offset)
        e_line = _line_number_at(updated, min(len(updated), spans[min(old_cnt, new_cnt) - 1].data_end_offset))
        return ReinsertResult(
            updated_text=updated,
            start_line=s_line,
            end_line=max(s_line, e_line),
            bytes_changed=_count_changed_bytes(spans, updated_frames),
            frames_written=new_cnt,
            relocated=relocated,
            note=note,
        )

    # --- Case 2c: Decompiled address-tagged `.byte ... // $XXXX` memory dump ---
    if live_group.format_kind == "asm_addr_dump":
        edits = []
        count = min(len(updated_frames), len(live_group.frame_spans))
        changed_bytes = 0
        for fi in range(count):
            span = live_group.frame_spans[fi]
            if len(span.byte_spans) != 64:
                raise ValueError(
                    f"Cannot re-insert '{span.label}': expected 64 byte token spans, found {len(span.byte_spans)}."
                )
            raw64 = updated_frames[fi].to_c64_bytes()[:64]
            for bi in range(64):
                t_start, t_end, is_upper = span.byte_spans[bi]
                b = raw64[bi]
                if b != span.raw_bytes[bi]:
                    changed_bytes += 1
                tok = f"${b:02X}" if is_upper else f"${b:02x}"
                edits.append((t_start, t_end, tok))
        updated = source_text
        for s, e, rep in sorted(edits, key=lambda item: item[0], reverse=True):
            updated = updated[:s] + rep + updated[e:]
        s_line = _line_number_at(updated, live_group.group_start_offset)
        e_line = _line_number_at(updated, live_group.group_end_offset)
        if len(updated_frames) > len(live_group.frame_spans):
            extra_note = f"patched first {count} of {len(updated_frames)} frames in-place to preserve fixed RAM addresses"
            note = f"{note}; {extra_note}" if note else extra_note
        return ReinsertResult(
            updated_text=updated,
            start_line=s_line,
            end_line=e_line,
            bytes_changed=changed_bytes,
            frames_written=count,
            relocated=relocated,
            note=note,
        )

    # --- Case 3: C / Oscar64 sprite array ---
    if live_group.format_kind == "c_array":
        first = live_group.frame_spans[0]
        fmt_hex = (lambda b: f"0x{b:02X}") if first.c_uppercase_hex else (lambda b: f"0x{b:02x}")
        if not first.c_is_2d:
            # Flat 1D C array (single or multi-frame)
            all_rows: List[str] = []
            for fi, fr in enumerate(updated_frames):
                raw64 = fr.to_c64_bytes()[:64]
                for r in range(0, 64, 8):
                    all_rows.append("    " + ", ".join(fmt_hex(b) for b in raw64[r : r + 8]))
            inner = nl + ("," + nl).join(all_rows) + nl
        else:
            # Nested 2D C array `[N][64]`
            f_blocks = []
            for fr in updated_frames:
                raw64 = fr.to_c64_bytes()[:64]
                rows = []
                for r in range(0, 64, 8):
                    rows.append("        " + ", ".join(fmt_hex(b) for b in raw64[r : r + 8]))
                f_blocks.append("    {" + nl + ("," + nl).join(rows) + nl + "    }")
            inner = nl + ("," + nl).join(f_blocks) + nl

        edits = [(first.data_start_offset, first.data_end_offset, inner)]
        if first.c_dims_span is not None and len(updated_frames) != len(live_group.frame_spans):
            new_dims = _update_c_dims_text(first.c_dims_text, len(live_group.frame_spans), len(updated_frames), first.c_is_2d)
            if new_dims != first.c_dims_text:
                edits.append((first.c_dims_span[0], first.c_dims_span[1], new_dims))

        updated = source_text
        for s, e, rep in sorted(edits, key=lambda item: item[0], reverse=True):
            updated = updated[:s] + rep + updated[e:]
        s_line = _line_number_at(updated, first.start_offset)
        e_line = s_line + inner.count("\n")
        return ReinsertResult(
            updated_text=updated,
            start_line=s_line,
            end_line=e_line,
            bytes_changed=_count_changed_bytes(live_group.frame_spans, updated_frames),
            frames_written=len(updated_frames),
            relocated=relocated,
            note=note,
        )

    # --- Case 4: Python ASCII sprite list ---
    if live_group.format_kind == "py_ascii_list":
        first = live_group.frame_spans[0]
        frame = updated_frames[0]
        q = first.py_quote or '"'
        ind = first.py_indent or "    "
        out_rows = []
        for y in range(21):
            orig_r = first.original_ascii_rows[y] if y < len(first.original_ascii_rows) else None
            row_str = _encode_py_ascii_row(frame, y, first.ascii_chars, orig_row=orig_r)
            out_rows.append(f"{ind}{q}{row_str}{q},")
        inner = nl + nl.join(out_rows) + nl
        updated = source_text[: first.data_start_offset] + inner + source_text[first.data_end_offset :]
        s_line = _line_number_at(updated, first.start_offset)
        e_line = s_line + inner.count("\n")
        return ReinsertResult(
            updated_text=updated,
            start_line=s_line,
            end_line=e_line,
            bytes_changed=_count_changed_bytes(live_group.frame_spans[:1], [frame]),
            frames_written=1,
            relocated=relocated,
            note=note,
        )

    # --- Case 5: Python `sprite_tool.py` `art(...)` dictionary blocks ---
    if live_group.format_kind == "py_ascii_art":
        edits = []
        count = min(len(updated_frames), len(live_group.frame_spans))
        for fi in range(count):
            sp = live_group.frame_spans[fi]
            frame = updated_frames[fi]
            q = sp.py_quote or '"'
            ind = sp.py_indent or "        "
            orig_top = sp.py_art_top
            orig_n = len(sp.original_ascii_rows) or 21
            orig_bot = min(20, orig_top + orig_n - 1)

            # Determine active vertical bounds so pixels drawn outside original top..bot are never clipped
            active_ys = [
                y for y in range(21) if any(frame.get_pixel(x, y) != 0 for x in range(0, frame.width, frame.step_x))
            ]
            if active_ys:
                new_top = min(orig_top, active_ys[0])
                new_bot = max(orig_bot, active_ys[-1])
            else:
                new_top, new_bot = orig_top, orig_bot

            out_rows = []
            for y in range(new_top, new_bot + 1):
                orig_idx = y - orig_top
                orig_r = sp.original_ascii_rows[orig_idx] if 0 <= orig_idx < len(sp.original_ascii_rows) else None
                row_str = _encode_py_ascii_row(frame, y, sp.ascii_chars, orig_row=orig_r)
                out_rows.append(f"{ind}{q}{row_str}{q},")

            if new_top > 0 or sp.py_art_has_top_kw:
                inner = nl + nl.join(out_rows) + f"{nl}{ind}top={new_top}"
            elif sp.py_art_inline_close and out_rows:
                out_rows[-1] = out_rows[-1].rstrip(",")
                inner = nl + nl.join(out_rows)
            else:
                inner = nl + nl.join(out_rows) + nl
            edits.append((sp.data_start_offset, sp.data_end_offset, inner))

        updated = source_text
        for s, e, rep in sorted(edits, key=lambda item: item[0], reverse=True):
            updated = updated[:s] + rep + updated[e:]
        s_line = _line_number_at(updated, live_group.group_start_offset)
        e_line = _line_number_at(updated, min(len(updated), live_group.group_end_offset))
        return ReinsertResult(
            updated_text=updated,
            start_line=s_line,
            end_line=max(s_line, e_line),
            bytes_changed=_count_changed_bytes(live_group.frame_spans, updated_frames, limit_count=count),
            frames_written=count,
            relocated=relocated,
            note=note,
        )

    raise ValueError(f"Unsupported sprite group format_kind: {live_group.format_kind}")


def reinsert_sprite_group(
    source_text: str,
    group: DiscoveredSpriteGroup,
    updated_frames: List[MultiPlatformSpriteFrame],
) -> str:
    """
    Re-insert edited sprite frames back into the exact location of `group` inside `source_text`,
    preserving all surrounding code, labels, directives, and formatting style.
    """
    return reinsert_sprite_group_detailed(source_text, group, updated_frames).updated_text
