"""
Per-Scanline Cycle Budget & VIC-II Bad-Line Profiler for C64U Studio.

Analyzes 6502 Assembly, Python-to-6502 (`wait_raster`) scripts, and Oscar64/CC65 C
(`VIC_RASTER` / `0xD012`) loops to estimate exact 6502 cycle counts per raster split,
detect VIC-II bad lines (`48 <= line <= 247` and `line % 8 == yscroll`), account for
active sprite DMA steals, and flag PAL (63 cyc/line) / NTSC (65 cyc/line) overflows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union


PAL_CYCLES_PER_LINE = 63
NTSC_CYCLES_PER_LINE = 65
PAL_LINES_PER_FRAME = 312
NTSC_LINES_PER_FRAME = 263
BAD_LINE_STEAL_CYCLES = 40
BAD_LINE_MIN = 48
BAD_LINE_MAX = 247


def is_bad_line(raster_line: int, yscroll: int = 3) -> bool:
    """Return True if `raster_line` triggers a 40-cycle VIC-II bad-line DMA fetch."""
    return BAD_LINE_MIN <= raster_line <= BAD_LINE_MAX and (raster_line & 7) == (yscroll & 7)


def sprite_dma_cycles(active_sprites: int) -> int:
    """Cycles stolen per scanline by `active_sprites` (0..8) overlapping the current line."""
    n = max(0, min(8, int(active_sprites)))
    return (3 + 2 * n) if n > 0 else 0


def available_cycles_for_line(
    raster_line: int,
    *,
    video_standard: str = "PAL",
    yscroll: int = 3,
    active_sprites: int = 0,
) -> int:
    """Compute usable 6510 CPU cycles on `raster_line` after VIC-II bad-line and sprite steals."""
    base = NTSC_CYCLES_PER_LINE if video_standard.upper().startswith("NTSC") else PAL_CYCLES_PER_LINE
    if is_bad_line(raster_line, yscroll=yscroll):
        base -= BAD_LINE_STEAL_CYCLES
    base -= sprite_dma_cycles(active_sprites)
    return max(0, base)


# ---------------------------------------------------------------------------
# 6502 Instruction Cycle Estimator
# ---------------------------------------------------------------------------

_IMPLIED_2 = {
    "clc", "sec", "cli", "sei", "clv", "cld", "sed", "nop",
    "tax", "txa", "tay", "tya", "tsx", "txs", "inx", "dex", "iny", "dey",
}
_STACK_3 = {"pha", "php"}
_STACK_4 = {"pla", "plp"}
_BRANCHES = {"bcc", "bcs", "beq", "bne", "bmi", "bpl", "bvc", "bvs"}
_RMW_OPS = {"inc", "dec", "asl", "lsr", "rol", "ror"}
_ALU_OPS = {"lda", "ldx", "ldy", "sta", "stx", "sty", "adc", "sbc", "and", "ora", "eor", "cmp", "cpx", "cpy", "bit"}

_HEX_OR_DEC_RE = re.compile(r"^(?:\$([0-9a-fA-F]+)|0x([0-9a-fA-F]+)|(\d+))$")


def _is_zero_page_operand(op: str) -> bool:
    clean = op.split(",")[0].strip().lstrip("<>")
    m = _HEX_OR_DEC_RE.match(clean)
    if not m:
        return False
    val = int(m.group(1) or m.group(2), 16) if (m.group(1) or m.group(2)) else int(m.group(3), 10)
    return 0 <= val <= 0xFF


def estimate_6502_instruction_cycles(line: str) -> Tuple[Optional[str], int]:
    """Return `(mnemonic, worst_case_cycles)` for a single 6502 assembly line, or `(None, 0)`."""
    # Strip comments
    code = re.split(r"//|;", line, maxsplit=1)[0].strip()
    if not code:
        return (None, 0)
    # Strip leading label (e.g. `loop:` or `!wait:`)
    if ":" in code:
        parts = code.split(":", 1)
        if not parts[0].strip().startswith("."):
            code = parts[1].strip()
    if not code or code.startswith(".") or code.startswith("*") or "=" in code:
        return (None, 0)

    tokens = code.split(None, 1)
    op = tokens[0].lower()
    arg = tokens[1].strip() if len(tokens) > 1 else ""

    if op in _IMPLIED_2:
        return (op, 2)
    if op in _STACK_3:
        return (op, 3)
    if op in _STACK_4:
        return (op, 4)
    if op in ("rts", "rti", "jsr"):
        return (op, 6)
    if op == "brk":
        return (op, 7)
    if op == "jmp":
        return (op, 5 if arg.startswith("(") else 3)
    if op in _BRANCHES:
        return (op, 3)  # branch taken (same page)

    if op in _RMW_OPS:
        if not arg or arg.lower() == "a":
            return (op, 2)
        if "," in arg:
            return (op, 6 if _is_zero_page_operand(arg) else 7)
        return (op, 5 if _is_zero_page_operand(arg) else 6)

    if op in _ALU_OPS:
        if arg.startswith("#"):
            return (op, 2)
        if arg.startswith("("):
            return (op, 6)  # (zp,X) or (zp),Y worst case
        if "," in arg:
            return (op, 4 if _is_zero_page_operand(arg) else 5)
        return (op, 3 if _is_zero_page_operand(arg) else 4)

    return (None, 0)


# ---------------------------------------------------------------------------
# Profiler Data Models
# ---------------------------------------------------------------------------

@dataclass
class RasterSegmentProfile:
    """Cycle budget analysis for one raster-synchronized code segment."""

    label: str
    raster_line: int
    end_line: Optional[int]
    instruction_count: int
    estimated_cycles: int
    is_bad_line: bool
    bad_lines_in_span: int
    pal_budget_cycles: int
    ntsc_budget_cycles: int
    overflow_pal: bool
    overflow_ntsc: bool
    notes: List[str] = field(default_factory=list)


@dataclass
class RasterProfileReport:
    """Aggregate per-scanline cycle budget and bad-line profiler report."""

    source_name: str
    language: str
    yscroll: int = 3
    active_sprites: int = 0
    segments: List[RasterSegmentProfile] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def has_overflow(self) -> bool:
        return any(seg.overflow_pal or seg.overflow_ntsc for seg in self.segments)

    @property
    def pal_overflows(self) -> int:
        return sum(1 for seg in self.segments if seg.overflow_pal)

    @property
    def ntsc_overflows(self) -> int:
        return sum(1 for seg in self.segments if seg.overflow_ntsc)

    @property
    def segment_count(self) -> int:
        return len(self.segments)

    def to_dict(self) -> Dict[str, object]:
        return {
            "source_name": self.source_name,
            "language": self.language,
            "yscroll": self.yscroll,
            "active_sprites": self.active_sprites,
            "segment_count": self.segment_count,
            "pal_overflows": self.pal_overflows,
            "ntsc_overflows": self.ntsc_overflows,
            "has_overflow": self.has_overflow,
            "warnings": list(self.warnings),
            "segments": [
                {
                    "label": s.label,
                    "raster_line": s.raster_line,
                    "end_line": s.end_line,
                    "instruction_count": s.instruction_count,
                    "estimated_cycles": s.estimated_cycles,
                    "is_bad_line": s.is_bad_line,
                    "bad_lines_in_span": s.bad_lines_in_span,
                    "pal_budget_cycles": s.pal_budget_cycles,
                    "ntsc_budget_cycles": s.ntsc_budget_cycles,
                    "overflow_pal": s.overflow_pal,
                    "overflow_ntsc": s.overflow_ntsc,
                    "notes": list(s.notes),
                }
                for s in self.segments
            ],
        }

    def format_report(self) -> str:
        status = "OVERFLOW DETECTED" if self.has_overflow else "OK"
        lines = [
            f"Per-Scanline Cycle Budget & Bad-Line Profiler ({self.language.upper()}): {status}",
            f"  Settings: YSCROLL={self.yscroll} (bad lines at 48..247 where line%8=={self.yscroll}), Active Sprites={self.active_sprites}",
        ]
        if not self.segments:
            lines.append("  No raster-synchronized splits (`wait_raster` / `$D012` / `VIC_RASTER`) detected.")
            return "\n".join(lines)

        for seg in self.segments:
            bl_tag = " [BAD LINE!]" if seg.is_bad_line else ""
            span_txt = (
                f"line {seg.raster_line}..{seg.end_line}"
                if seg.end_line is not None and seg.end_line != seg.raster_line
                else f"line {seg.raster_line}"
            )
            ov = []
            if seg.overflow_pal:
                ov.append("PAL OVERFLOW")
            if seg.overflow_ntsc:
                ov.append("NTSC OVERFLOW")
            ov_tag = f" !! {' + '.join(ov)}" if ov else " OK"
            lines.append(
                f"  * {seg.label} ({span_txt}{bl_tag}): {seg.estimated_cycles} cyc "
                f"({seg.instruction_count} ops) vs budget PAL={seg.pal_budget_cycles} / NTSC={seg.ntsc_budget_cycles} cyc ->{ov_tag}"
            )
            for note in seg.notes:
                lines.append(f"      - {note}")
        for w in self.warnings:
            lines.append(f"  ! {w}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Analyzers for 6502 ASM, Python-to-6502, and Oscar64/CC65 C
# ---------------------------------------------------------------------------

_ASM_RASTER_CMP_RE = re.compile(r"cmp\s+#\$([0-9a-fA-F]+)|cmp\s+#(\d+)", re.IGNORECASE)
_ASM_RASTER_LDA_RE = re.compile(r"lda\s+#\$([0-9a-fA-F]+)|lda\s+#(\d+)", re.IGNORECASE)
_ASM_D012_RE = re.compile(r"(?:\$d012|vic_raster(?:_line)?)", re.IGNORECASE)


def _extract_imm(match: re.Match[str]) -> int:
    return int(match.group(1), 16) if match.group(1) else int(match.group(2), 10)


def profile_6502_asm(
    asm_source: str,
    *,
    source_name: str = "program.asm",
    language: str = "asm",
    yscroll: int = 3,
    active_sprites: int = 0,
) -> RasterProfileReport:
    """Profile raster-wait / raster-split segments in 6502 assembly."""
    report = RasterProfileReport(
        source_name=source_name,
        language=language,
        yscroll=yscroll,
        active_sprites=active_sprites,
    )
    lines = asm_source.splitlines()

    # Locate every raster wait sync point:
    # Pattern A (Python transpiler): `lda $D012` then `cmp #$NN` then `bne ...`
    # Pattern B (KickAss style): `lda #$NN` then `cmp $D012` / `cmp VIC_RASTER` then `bne ...`
    sync_points: List[Tuple[int, int, str]] = []  # (body_start_line_idx, raster_line, label)
    i = 0
    while i < len(lines):
        cur = re.split(r"//|;", lines[i], maxsplit=1)[0].strip()
        nxt = re.split(r"//|;", lines[i + 1], maxsplit=1)[0].strip() if i + 1 < len(lines) else ""
        nxt2 = re.split(r"//|;", lines[i + 2], maxsplit=1)[0].strip() if i + 2 < len(lines) else ""

        if _ASM_D012_RE.search(cur) and "lda" in cur.lower():
            m_cmp = _ASM_RASTER_CMP_RE.search(nxt)
            if m_cmp and "bne" in nxt2.lower():
                r_line = _extract_imm(m_cmp)
                sync_points.append((i + 3, r_line, f"raster_line_{r_line}"))
                i += 3
                continue
        else:
            m_lda = _ASM_RASTER_LDA_RE.search(cur)
            if m_lda:
                # Look ahead up to 2 lines (allowing an intermediate label like `!wait:`)
                for off in (1, 2):
                    if i + off < len(lines) and _ASM_D012_RE.search(lines[i + off]) and "cmp" in lines[i + off].lower():
                        r_line = _extract_imm(m_lda)
                        body_idx = i + off + 2 if (i + off + 1 < len(lines) and "bne" in lines[i + off + 1].lower()) else i + off + 1
                        sync_points.append((body_idx, r_line, f"raster_line_{r_line}"))
                        i = body_idx
                        break
                else:
                    i += 1
                    continue
                continue
        i += 1

    if not sync_points:
        return report

    for idx, (body_start, r_line, seg_label) in enumerate(sync_points):
        if idx + 1 < len(sync_points):
            body_end = max(body_start, sync_points[idx + 1][0] - 3)
            next_r_line = sync_points[idx + 1][1]
        else:
            body_end = len(lines)
            next_r_line = None

        op_count = 0
        cyc_total = 0
        for ln_idx in range(body_start, body_end):
            mnem, cyc = estimate_6502_instruction_cycles(lines[ln_idx])
            if mnem is not None:
                op_count += 1
                cyc_total += cyc
                if mnem in ("jmp", "rts", "rti"):
                    break

        # Compute single-line budget AND full inter-split window budget
        first_is_bad = is_bad_line(r_line, yscroll=yscroll)
        # Single-line split check: critical when modifying VIC registers right after a raster wait!
        # If next_r_line is > r_line, also calculate total window budget across the span.
        if next_r_line is not None and next_r_line > r_line:
            span = next_r_line - r_line
            end_line = next_r_line - 1
        else:
            span = 1
            end_line = r_line

        pal_budget = sum(
            available_cycles_for_line(r_line + k, video_standard="PAL", yscroll=yscroll, active_sprites=active_sprites)
            for k in range(span)
        )
        ntsc_budget = sum(
            available_cycles_for_line(r_line + k, video_standard="NTSC", yscroll=yscroll, active_sprites=active_sprites)
            for k in range(span)
        )
        bad_count = sum(1 for k in range(span) if is_bad_line(r_line + k, yscroll=yscroll))

        # Check both span overflow and single-scanline overflow for single-line / tight splits
        single_pal = available_cycles_for_line(r_line, video_standard="PAL", yscroll=yscroll, active_sprites=active_sprites)
        single_ntsc = available_cycles_for_line(r_line, video_standard="NTSC", yscroll=yscroll, active_sprites=active_sprites)

        ov_pal = cyc_total > pal_budget
        ov_ntsc = cyc_total > ntsc_budget
        notes: List[str] = []
        if first_is_bad and cyc_total > single_pal:
            notes.append(
                f"Starts on VIC-II BAD LINE {r_line} (only {single_pal} PAL / {single_ntsc} NTSC cyc on line {r_line}; "
                f"segment needs {cyc_total} cyc and spills across scanline boundary)."
            )
            if span == 1:
                ov_pal = True
                ov_ntsc = cyc_total > single_ntsc
        elif first_is_bad:
            notes.append(f"Raster line {r_line} is a VIC-II bad line (-40 cyc DMA steal for YSCROLL={yscroll}).")

        if next_r_line is not None and next_r_line >= NTSC_LINES_PER_FRAME:
            notes.append(
                f"Target raster line {next_r_line} exceeds NTSC frame height ({NTSC_LINES_PER_FRAME} lines) — will hang on NTSC!"
            )
            ov_ntsc = True
        if r_line >= NTSC_LINES_PER_FRAME:
            notes.append(
                f"Raster wait line {r_line} >= {NTSC_LINES_PER_FRAME} is unreachable on NTSC (263 lines)!"
            )
            ov_ntsc = True

        seg = RasterSegmentProfile(
            label=seg_label,
            raster_line=r_line,
            end_line=end_line,
            instruction_count=op_count,
            estimated_cycles=cyc_total,
            is_bad_line=first_is_bad,
            bad_lines_in_span=bad_count,
            pal_budget_cycles=pal_budget,
            ntsc_budget_cycles=ntsc_budget,
            overflow_pal=ov_pal,
            overflow_ntsc=ov_ntsc,
            notes=notes,
        )
        report.segments.append(seg)
        if ov_pal:
            report.warnings.append(
                f"PAL scanline budget overflow at {seg_label}: {cyc_total} cyc > {pal_budget} cyc available."
            )
        if ov_ntsc:
            report.warnings.append(
                f"NTSC scanline budget overflow at {seg_label}: {cyc_total} cyc > {ntsc_budget} cyc available."
            )

    return report


def profile_python_c64(
    py_source: str,
    *,
    source_name: str = "program.py",
    yscroll: int = 3,
    active_sprites: int = 0,
) -> RasterProfileReport:
    """Transpile Python-to-6502 source and run exact 6502 scanline cycle profiling on `wait_raster` splits."""
    from .transpiler import PythonTo6502Transpiler

    trans = PythonTo6502Transpiler()
    res = trans.transpile(py_source)
    if res.success and res.assembly:
        return profile_6502_asm(
            res.assembly,
            source_name=source_name,
            language="python-6502",
            yscroll=yscroll,
            active_sprites=active_sprites,
        )
    rep = RasterProfileReport(
        source_name=source_name,
        language="python-6502",
        yscroll=yscroll,
        active_sprites=active_sprites,
    )
    rep.warnings.append("Transpilation did not succeed; skipped scanline cycle profiling.")
    return rep


_C_RASTER_WAIT_RE = re.compile(
    r"(?:while\s*\([^)]*(?:VIC_RASTER|0x[dD]012|vic\.raster)[^)]*?(?:!=|==|<)\s*(0x[0-9a-fA-F]+|\d+)[^)]*\)"
    r"|vic_wait(?:Line|Range)\s*\(\s*(0x[0-9a-fA-F]+|\d+))",
    re.IGNORECASE,
)
_C_FOR_BOUND_RE = re.compile(r"for\s*\([^;]*;\s*\w+\s*<\s*(\d+)\s*;")


def profile_oscar64_c(
    c_source: str,
    *,
    source_name: str = "program.c",
    asm_listing: Optional[str] = None,
    yscroll: int = 3,
    active_sprites: int = 0,
) -> RasterProfileReport:
    """
    Profile Oscar64 / CC65 C raster loops (`while (VIC_RASTER != N) {}`).
    Uses generated 6502 ASM listing when available; otherwise estimates worst-case 6502 cycles
    from the C statements between raster sync points.
    """
    if asm_listing:
        asm_rep = profile_6502_asm(
            asm_listing,
            source_name=source_name,
            language="oscar64-c",
            yscroll=yscroll,
            active_sprites=active_sprites,
        )
        if asm_rep.segments:
            return asm_rep

    report = RasterProfileReport(
        source_name=source_name,
        language="oscar64-c",
        yscroll=yscroll,
        active_sprites=active_sprites,
    )
    matches = list(_C_RASTER_WAIT_RE.finditer(c_source))
    if not matches:
        return report

    for idx, m in enumerate(matches):
        raw_val = m.group(1) or m.group(2)
        r_line = int(raw_val, 16) if raw_val.lower().startswith("0x") else int(raw_val, 10)
        body_start = m.end()
        body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(c_source)
        next_r_line: Optional[int] = None
        if idx + 1 < len(matches):
            nv = matches[idx + 1].group(1) or matches[idx + 1].group(2)
            next_r_line = int(nv, 16) if nv.lower().startswith("0x") else int(nv, 10)

        snippet = c_source[body_start:body_end]
        # Strip braces and comments
        snippet = re.sub(r"//.*", "", snippet)
        snippet = re.sub(r"/\*.*?\*/", "", snippet, flags=re.DOTALL)

        # Estimate 6502 cycles for C statements inside the raster split
        est_cycles = 0
        op_count = 0
        # Detect bounded inner `for` loops (common source of scanline overflow in C!)
        loop_mult = 1
        for lm in _C_FOR_BOUND_RE.finditer(snippet):
            iters = int(lm.group(1))
            est_cycles += iters * 14  # indexed load/store + inx + cpx + bne (~14 cyc/iter in Oscar64)
            op_count += iters * 4
            loop_mult = max(loop_mult, 1)

        for stmt in snippet.split(";"):
            st = stmt.strip().strip("{}").strip()
            if not st or st.startswith(("for", "while", "return", "break")):
                continue
            if "=" in st:
                op_count += 2
                # Indexed write or arithmetic costs ~11 cyc, direct MMIO write costs ~6 cyc
                est_cycles += 11 if ("[" in st or "+" in st or "-" in st) else 6
            elif "(" in st and ")" in st:
                op_count += 4
                est_cycles += 18  # function call overhead + body minimum

        first_is_bad = is_bad_line(r_line, yscroll=yscroll)
        if next_r_line is not None and next_r_line > r_line:
            span = next_r_line - r_line
            end_line = next_r_line - 1
        else:
            span = 1
            end_line = r_line

        pal_budget = sum(
            available_cycles_for_line(r_line + k, video_standard="PAL", yscroll=yscroll, active_sprites=active_sprites)
            for k in range(span)
        )
        ntsc_budget = sum(
            available_cycles_for_line(r_line + k, video_standard="NTSC", yscroll=yscroll, active_sprites=active_sprites)
            for k in range(span)
        )
        bad_count = sum(1 for k in range(span) if is_bad_line(r_line + k, yscroll=yscroll))
        ov_pal = est_cycles > pal_budget
        ov_ntsc = est_cycles > ntsc_budget or r_line >= NTSC_LINES_PER_FRAME
        notes: List[str] = []
        if first_is_bad:
            notes.append(f"Raster line {r_line} is a VIC-II bad line (-40 cyc steal for YSCROLL={yscroll}).")
        if r_line >= NTSC_LINES_PER_FRAME:
            notes.append(f"Raster line {r_line} exceeds NTSC 263-line frame.")

        seg = RasterSegmentProfile(
            label=f"c_raster_line_{r_line}",
            raster_line=r_line,
            end_line=end_line,
            instruction_count=op_count,
            estimated_cycles=est_cycles,
            is_bad_line=first_is_bad,
            bad_lines_in_span=bad_count,
            pal_budget_cycles=pal_budget,
            ntsc_budget_cycles=ntsc_budget,
            overflow_pal=ov_pal,
            overflow_ntsc=ov_ntsc,
            notes=notes,
        )
        report.segments.append(seg)
        if ov_pal:
            report.warnings.append(
                f"PAL scanline budget overflow at line {r_line}: ~{est_cycles} cyc > {pal_budget} cyc."
            )
        if ov_ntsc:
            report.warnings.append(
                f"NTSC scanline budget overflow at line {r_line}: ~{est_cycles} cyc > {ntsc_budget} cyc."
            )

    return report


def profile_source_file(
    path: Union[str, Path],
    *,
    yscroll: int = 3,
    active_sprites: int = 0,
) -> RasterProfileReport:
    """Auto-detect source language (`.asm`, `.py`, `.c`/`.cpp`) and run scanline cycle profiling."""
    p = Path(path).resolve()
    text = p.read_text(encoding="utf-8", errors="ignore")
    ext = p.suffix.lower()
    if ext == ".py":
        return profile_python_c64(text, source_name=p.name, yscroll=yscroll, active_sprites=active_sprites)
    if ext in (".c", ".cpp", ".cc", ".cxx"):
        asm_sib = p.with_suffix(".asm")
        asm_txt = asm_sib.read_text(encoding="utf-8", errors="ignore") if asm_sib.is_file() else None
        return profile_oscar64_c(
            text,
            source_name=p.name,
            asm_listing=asm_txt,
            yscroll=yscroll,
            active_sprites=active_sprites,
        )
    return profile_6502_asm(text, source_name=p.name, language="asm", yscroll=yscroll, active_sprites=active_sprites)


__all__ = [
    "BAD_LINE_STEAL_CYCLES",
    "NTSC_CYCLES_PER_LINE",
    "NTSC_LINES_PER_FRAME",
    "PAL_CYCLES_PER_LINE",
    "PAL_LINES_PER_FRAME",
    "RasterProfileReport",
    "RasterSegmentProfile",
    "available_cycles_for_line",
    "estimate_6502_instruction_cycles",
    "is_bad_line",
    "profile_6502_asm",
    "profile_oscar64_c",
    "profile_python_c64",
    "profile_source_file",
    "sprite_dma_cycles",
]
