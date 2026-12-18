"""
6502/6510 Assembly Speed & Size Optimization Advisor for C64U Studio.

Analyzes KickAssembler and ACME 6502/6510 source code for concrete cycle and
byte savings — respecting label boundaries, C64 memory-mapped I/O ($D000-$DFFF),
and 6502 processor flag semantics (e.g. Carry preservation around CMP #$00).

Integrates with:
- ``branch_viewer.analyze_branches`` for branch range and page-crossing (+1 cyc) hints.
- ``raster_profiler.profile_6502_asm`` for VIC-II bad-line & scanline budget warnings.
- One-click safe auto-fixes (``apply_optimization_fix`` / ``apply_all_safe_fixes``)
  directly in C64U Studio's ASM editor.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .branch_viewer import (
    BRANCH_MNEMONICS,
    _ALL_6502_OPS,
    _CONST_RE,
    _LABEL_DEF_RE,
    _parse_int_expr,
    _strip_asm_comment,
    analyze_branches,
)
from .raster_profiler import estimate_6502_instruction_cycles, profile_6502_asm
from .symbols import DebugSymbol


_BRANCH_INVERT: Dict[str, str] = {
    "beq": "bne",
    "bne": "beq",
    "bcc": "bcs",
    "bcs": "bcc",
    "bmi": "bpl",
    "bpl": "bmi",
    "bvc": "bvs",
    "bvs": "bvc",
}

_A_FLAG_SETTERS = frozenset({"lda", "and", "ora", "eor", "adc", "sbc", "pla", "txa", "tya"})
_X_FLAG_SETTERS = frozenset({"ldx", "inx", "dex", "tax", "tsx"})
_Y_FLAG_SETTERS = frozenset({"ldy", "iny", "dey", "tay"})

_A_CLOBBER = frozenset({"lda", "adc", "sbc", "and", "ora", "eor", "pla", "txa", "tya", "jsr", "rti", "rts"})
_X_CLOBBER = frozenset({"ldx", "inx", "dex", "tax", "tsx", "jsr", "rti", "rts"})
_Y_CLOBBER = frozenset({"ldy", "iny", "dey", "tay", "jsr", "rti", "rts"})
_A_SHIFT_ACC = frozenset({"asl", "lsr", "rol", "ror"})


@dataclass
class _ParsedOp:
    line_no: int
    raw_line: str
    indent: str
    label_prefix: Optional[str]
    op: str  # lowercase mnemonic
    arg: str
    cycles: int
    has_label_before: bool = False  # True if a label was defined on or right before this op


@dataclass
class OptimizationHint:
    """Single actionable 6502 optimization suggestion with cycle/byte savings."""

    rule_id: str
    category: str  # "speed", "size", "warning"
    line_start: int
    line_end: int
    title: str
    explanation: str
    original_code: str
    suggested_code: str
    cycles_saved: int = 0
    bytes_saved: int = 0
    auto_fixable: bool = False
    replacement_lines: Optional[List[str]] = None

    @property
    def savings_label(self) -> str:
        parts = []
        if self.cycles_saved > 0:
            parts.append(f"-{self.cycles_saved} cyc")
        if self.bytes_saved > 0:
            parts.append(f"-{self.bytes_saved} B")
        return " / ".join(parts) if parts else "advisory"

    def to_dict(self) -> Dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "category": self.category,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "title": self.title,
            "explanation": self.explanation,
            "original_code": self.original_code,
            "suggested_code": self.suggested_code,
            "cycles_saved": self.cycles_saved,
            "bytes_saved": self.bytes_saved,
            "auto_fixable": self.auto_fixable,
            "savings_label": self.savings_label,
        }


@dataclass
class OptimizationReport:
    """Aggregate 6502 Assembly Speed & Size Optimization Advisor report."""

    hints: List[OptimizationHint] = field(default_factory=list)
    instruction_count: int = 0
    estimated_total_cycles: int = 0

    @property
    def total_cycles_saved(self) -> int:
        return sum(h.cycles_saved for h in self.hints)

    @property
    def total_bytes_saved(self) -> int:
        return sum(h.bytes_saved for h in self.hints)

    @property
    def auto_fixable_count(self) -> int:
        return sum(1 for h in self.hints if h.auto_fixable)

    def summary(self) -> str:
        if not self.hints:
            return f"Clean! {self.instruction_count} ops (~{self.estimated_total_cycles} cyc) — 0 optimization hints."
        return (
            f"{len(self.hints)} hint(s) | save up to {self.total_cycles_saved} cyc & "
            f"{self.total_bytes_saved} B ({self.auto_fixable_count} auto-fixable) "
            f"across {self.instruction_count} ops"
        )

    def format_report(self) -> str:
        lines = [f"6502 Assembly Optimization Advisor: {self.summary()}"]
        for h in self.hints:
            span = f"L{h.line_start}" if h.line_start == h.line_end else f"L{h.line_start}-{h.line_end}"
            fix_tag = " [AUTO-FIX]" if h.auto_fixable else ""
            lines.append(f"  * {span} [{h.rule_id}] ({h.savings_label}){fix_tag}: {h.title}")
            lines.append(f"      {h.explanation}")
        return "\n".join(lines)

    def to_dict(self) -> Dict[str, object]:
        return {
            "summary": self.summary(),
            "instruction_count": self.instruction_count,
            "estimated_total_cycles": self.estimated_total_cycles,
            "hint_count": len(self.hints),
            "total_cycles_saved": self.total_cycles_saved,
            "total_bytes_saved": self.total_bytes_saved,
            "auto_fixable_count": self.auto_fixable_count,
            "hints": [h.to_dict() for h in self.hints],
        }


def _is_io_address(operand: str, consts: Dict[str, int]) -> bool:
    """Return True if operand targets C64 memory-mapped I/O ($D000-$DFFF) or CPU port ($00/$01)."""
    base = operand.split(",")[0].strip().lstrip("(").rstrip(")")
    if not base or base.startswith("#"):
        return False
    low = base.lower()
    if any(tok in low for tok in ("vic", "sid", "cia", "d0", "d4", "dc", "dd", "reu", "df0")):
        val = _parse_int_expr(base, consts)
        if val is None:
            # Conservative: assume VIC/SID/CIA named constants are volatile I/O
            if any(low.startswith(p) for p in ("vic_", "sid_", "cia", "reu_")):
                return True
    val = _parse_int_expr(base, consts)
    if val is not None:
        return val in (0, 1) or (0xD000 <= val <= 0xDFFF)
    return False


def _is_zero_literal(arg: str) -> bool:
    a = arg.strip().lower()
    return a in ("#0", "#$0", "#$00", "#0x0", "#0x00", "#%0", "#%00000000")


def _is_one_literal(arg: str) -> bool:
    a = arg.strip().lower()
    return a in ("#1", "#$1", "#$01", "#0x1", "#0x01", "#%1", "#%00000001")


def _can_ldx_addressing(arg: str, consts: Dict[str, int]) -> bool:
    """Return True if operand addressing mode is supported by LDX (imm, zp, zpy, abs, aby)."""
    a = arg.strip()
    if not a or a.startswith("("):
        return False
    if a.startswith("#"):
        return True
    if "," in a:
        reg = a.split(",", 1)[1].strip().lower()
        return reg == "y"
    return True


def _can_ldy_addressing(arg: str, consts: Dict[str, int]) -> bool:
    """Return True if operand addressing mode is supported by LDY (imm, zp, zpx, abs, abx)."""
    a = arg.strip()
    if not a or a.startswith("("):
        return False
    if a.startswith("#"):
        return True
    if "," in a:
        reg = a.split(",", 1)[1].strip().lower()
        return reg == "x"
    return True


def _can_inc_addressing(arg: str) -> bool:
    """Return True if operand addressing mode is supported by INC/DEC (zp, zpx, abs, abx)."""
    a = arg.strip()
    if not a or a.startswith("#") or a.startswith("("):
        return False
    if "," in a:
        return a.split(",", 1)[1].strip().lower() == "x"
    return True


def _parse_ops(source_text: str) -> Tuple[List[_ParsedOp], Dict[str, int], Dict[int, str]]:
    """Parse 6502 instructions alongside constants and line-level labels."""
    lines = source_text.splitlines()
    consts: Dict[str, int] = {}
    ops: List[_ParsedOp] = []
    line_labels: Dict[int, str] = {}
    pending_label = False

    for line_no, raw in enumerate(lines, start=1):
        code = _strip_asm_comment(raw)
        if not code:
            continue

        m_const = _CONST_RE.match(code)
        if m_const and not code.lstrip().startswith(("*", ".pc")):
            val = _parse_int_expr(m_const.group(2), consts)
            if val is not None:
                consts[m_const.group(1).lower()] = val
            continue

        indent = raw[: len(raw) - len(raw.lstrip(" \t"))]
        rest = code
        inline_label: Optional[str] = None
        while True:
            m_lbl = _LABEL_DEF_RE.match(rest)
            if m_lbl:
                inline_label = m_lbl.group(1)
                line_labels[line_no] = inline_label
                pending_label = True
                rest = m_lbl.group(2).strip()
                continue
            break

        if not rest or rest.startswith((".", "*", "!", "{", "}")) or rest.lower().startswith("basicupstart"):
            if rest.startswith(("*", ".pc")):
                pending_label = True
            continue

        tokens = rest.split(None, 1)
        mnem = tokens[0].lower()
        arg = tokens[1].strip() if len(tokens) > 1 else ""
        if mnem in _ALL_6502_OPS:
            _, cyc = estimate_6502_instruction_cycles(raw)
            ops.append(
                _ParsedOp(
                    line_no=line_no,
                    raw_line=raw,
                    indent=indent if not inline_label else "    ",
                    label_prefix=inline_label,
                    op=mnem,
                    arg=arg,
                    cycles=cyc,
                    has_label_before=pending_label,
                )
            )
            pending_label = False

    return ops, consts, line_labels


def analyze_assembly(
    source_text: str,
    *,
    symbols: Sequence[DebugSymbol] = (),
    include_raster: bool = True,
) -> OptimizationReport:
    """
    Analyze 6502/6510 assembly source and return an ``OptimizationReport`` with
    ranked speed/size optimization hints and safe auto-fix replacements.
    """
    ops, consts, line_labels = _parse_ops(source_text)
    hints: List[OptimizationHint] = []
    n = len(ops)

    # Track register immediate values within straight-line basic blocks
    known_imm: Dict[str, Optional[str]] = {"a": None, "x": None, "y": None}
    mem_access_counts: Counter[str] = Counter()
    mem_first_line: Dict[str, int] = {}

    for i, cur in enumerate(ops):
        nxt = ops[i + 1] if i + 1 < n else None
        nxt2 = ops[i + 2] if i + 2 < n else None
        nxt3 = ops[i + 3] if i + 3 < n else None

        # Reset straight-line register knowledge at any branch target label
        if cur.has_label_before:
            known_imm["a"] = None
            known_imm["x"] = None
            known_imm["y"] = None

        # Track non-I/O absolute RAM accesses for Zero-Page promotion candidates
        if cur.arg and not cur.arg.startswith("#") and not cur.arg.startswith("(") and cur.op not in ("jmp", "jsr") and cur.op not in BRANCH_MNEMONICS:
            base = cur.arg.split(",")[0].strip()
            val = _parse_int_expr(base, consts)
            if val is not None and 0x0200 <= val <= 0xCFFF:
                key = base
                mem_access_counts[key] += 1
                mem_first_line.setdefault(key, cur.line_no)

        # Rule 1: Tail-call elimination (JSR target + RTS -> JMP target)
        if cur.op == "jsr" and nxt is not None and nxt.op == "rts" and not nxt.has_label_before:
            prefix = f"{cur.label_prefix}: " if cur.label_prefix else cur.indent
            hints.append(
                OptimizationHint(
                    rule_id="TAIL_CALL",
                    category="speed",
                    line_start=cur.line_no,
                    line_end=nxt.line_no,
                    title=f"Tail-call elimination: JSR {cur.arg} + RTS -> JMP {cur.arg}",
                    explanation=(
                        "Calling a subroutine immediately before returning pushes a return address "
                        "only to pop it right back. Replacing JSR+RTS with JMP saves 6 cycles and 1 byte "
                        "(and 2 stack bytes)."
                    ),
                    original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                    suggested_code=f"jmp {cur.arg}",
                    cycles_saved=6,
                    bytes_saved=1,
                    auto_fixable=True,
                    replacement_lines=[f"{prefix}jmp {cur.arg}"],
                )
            )

        # Rule 2: Redundant CMP #$00 / CPX #$00 / CPY #$00 after flag-setting op
        if nxt is not None and not nxt.has_label_before and _is_zero_literal(nxt.arg):
            redundant_cmp = (
                (nxt.op == "cmp" and cur.op in _A_FLAG_SETTERS)
                or (nxt.op == "cpx" and cur.op in _X_FLAG_SETTERS)
                or (nxt.op == "cpy" and cur.op in _Y_FLAG_SETTERS)
            )
            # Safety: CMP #$00 sets Carry=1; never remove if followed by BCC/BCS/ADC/SBC/ROL/ROR
            next_uses_carry = nxt2 is not None and nxt2.op in ("bcc", "bcs", "adc", "sbc", "rol", "ror")
            if redundant_cmp and not next_uses_carry:
                hints.append(
                    OptimizationHint(
                        rule_id="REDUNDANT_CMP_ZERO",
                        category="speed",
                        line_start=nxt.line_no,
                        line_end=nxt.line_no,
                        title=f"Redundant {nxt.op.upper()} {nxt.arg} after {cur.op.upper()}",
                        explanation=(
                            f"{cur.op.upper()} already updates the Zero (Z) and Negative (N) flags for that "
                            f"register, so {nxt.op.upper()} {nxt.arg} can be removed (Carry is not used next)."
                        ),
                        original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                        suggested_code=cur.raw_line.strip(),
                        cycles_saved=2,
                        bytes_saved=2,
                        auto_fixable=True,
                        replacement_lines=[],
                    )
                )

        # Rule 3: Redundant store-then-reload (STA x -> LDA x) on non-I/O RAM
        if nxt is not None and not nxt.has_label_before:
            pair_match = (
                (cur.op == "sta" and nxt.op == "lda")
                or (cur.op == "stx" and nxt.op == "ldx")
                or (cur.op == "sty" and nxt.op == "ldy")
            )
            if pair_match and cur.arg.lower() == nxt.arg.lower() and not _is_io_address(cur.arg, consts):
                # Safe to remove if reload isn't solely there to refresh Z/N before a branch
                next_branches = nxt2 is not None and nxt2.op in ("beq", "bne", "bmi", "bpl")
                if not next_branches:
                    is_zp = (_parse_int_expr(cur.arg.split(",")[0], consts) or 0x100) <= 0xFF
                    hints.append(
                        OptimizationHint(
                            rule_id="REDUNDANT_RELOAD",
                            category="speed",
                            line_start=nxt.line_no,
                            line_end=nxt.line_no,
                            title=f"Redundant {nxt.op.upper()} {nxt.arg} right after {cur.op.upper()} {cur.arg}",
                            explanation=(
                                "The register already holds the value just stored to RAM. Removing the "
                                "immediate reload saves cycles and bytes without changing behavior."
                            ),
                            original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                            suggested_code=cur.raw_line.strip(),
                            cycles_saved=3 if is_zp else 4,
                            bytes_saved=2 if is_zp else 3,
                            auto_fixable=True,
                            replacement_lines=[],
                        )
                    )

        # Rule 4: Redundant immediate load of the exact same constant
        if cur.op in ("lda", "ldx", "ldy") and cur.arg.startswith("#"):
            reg = cur.op[2]
            norm_imm = cur.arg.strip().lower()
            prev_val = known_imm[reg]
            next_branches = nxt is not None and nxt.op in ("beq", "bne", "bmi", "bpl")
            if prev_val is not None and prev_val == norm_imm and not cur.label_prefix and not next_branches:
                hints.append(
                    OptimizationHint(
                        rule_id="REDUNDANT_IMM_LOAD",
                        category="speed",
                        line_start=cur.line_no,
                        line_end=cur.line_no,
                        title=f"Register {reg.upper()} already holds {cur.arg}",
                        explanation=(
                            f"{cur.op.upper()} {cur.arg} reloads the exact same immediate constant still in "
                            f"{reg.upper()} with no intervening modification or branch label."
                        ),
                        original_code=cur.raw_line.strip(),
                        suggested_code="; (remove redundant load)",
                        cycles_saved=2,
                        bytes_saved=2,
                        auto_fixable=True,
                        replacement_lines=[],
                    )
                )
            known_imm[reg] = norm_imm
        else:
            # Update register knowledge when modified
            if cur.op in _A_CLOBBER or (cur.op in _A_SHIFT_ACC and (not cur.arg or cur.arg.lower() == "a")):
                known_imm["a"] = None
            if cur.op in _X_CLOBBER:
                known_imm["x"] = None
            if cur.op in _Y_CLOBBER:
                known_imm["y"] = None
            if cur.op in BRANCH_MNEMONICS or cur.op == "jmp":
                pass

        # Rule 5: LDA op + TAX -> LDX op  /  LDA op + TAY -> LDY op
        if cur.op == "lda" and nxt is not None and not nxt.has_label_before:
            if nxt.op == "tax" and _can_ldx_addressing(cur.arg, consts):
                hints.append(
                    OptimizationHint(
                        rule_id="LOAD_THEN_TRANSFER",
                        category="speed",
                        line_start=cur.line_no,
                        line_end=nxt.line_no,
                        title=f"Combine LDA {cur.arg} + TAX into LDX {cur.arg}",
                        explanation=(
                            "If A does not also need this value, loading directly into X with LDX "
                            "saves 2 cycles and 1 byte (verify A is not needed afterwards)."
                        ),
                        original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                        suggested_code=f"ldx {cur.arg}",
                        cycles_saved=2,
                        bytes_saved=1,
                        auto_fixable=False,
                    )
                )
            elif nxt.op == "tay" and _can_ldy_addressing(cur.arg, consts):
                hints.append(
                    OptimizationHint(
                        rule_id="LOAD_THEN_TRANSFER",
                        category="speed",
                        line_start=cur.line_no,
                        line_end=nxt.line_no,
                        title=f"Combine LDA {cur.arg} + TAY into LDY {cur.arg}",
                        explanation=(
                            "If A does not also need this value, loading directly into Y with LDY "
                            "saves 2 cycles and 1 byte (verify A is not needed afterwards)."
                        ),
                        original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                        suggested_code=f"ldy {cur.arg}",
                        cycles_saved=2,
                        bytes_saved=1,
                        auto_fixable=False,
                    )
                )

        # Rule 6: LDA addr / CLC / ADC #$01 / STA addr -> INC addr (and SBC #$01 -> DEC addr)
        if (
            cur.op == "lda"
            and nxt is not None
            and nxt2 is not None
            and nxt3 is not None
            and not nxt.has_label_before
            and not nxt2.has_label_before
            and not nxt3.has_label_before
            and nxt3.op == "sta"
            and cur.arg.lower() == nxt3.arg.lower()
            and _can_inc_addressing(cur.arg)
            and not _is_io_address(cur.arg, consts)
        ):
            if nxt.op == "clc" and nxt2.op == "adc" and _is_one_literal(nxt2.arg):
                hints.append(
                    OptimizationHint(
                        rule_id="INC_MEM_DIRECT",
                        category="speed",
                        line_start=cur.line_no,
                        line_end=nxt3.line_no,
                        title=f"Replace LDA/CLC/ADC #1/STA with INC {cur.arg}",
                        explanation=(
                            f"Incrementing {cur.arg} directly in memory with INC saves 6 cycles and "
                            "4–5 bytes (verify A and Carry are not needed afterwards)."
                        ),
                        original_code="\n".join(o.raw_line.strip() for o in (cur, nxt, nxt2, nxt3)),
                        suggested_code=f"inc {cur.arg}",
                        cycles_saved=6,
                        bytes_saved=4,
                        auto_fixable=False,
                    )
                )
            elif nxt.op == "sec" and nxt2.op == "sbc" and _is_one_literal(nxt2.arg):
                hints.append(
                    OptimizationHint(
                        rule_id="DEC_MEM_DIRECT",
                        category="speed",
                        line_start=cur.line_no,
                        line_end=nxt3.line_no,
                        title=f"Replace LDA/SEC/SBC #1/STA with DEC {cur.arg}",
                        explanation=(
                            f"Decrementing {cur.arg} directly in memory with DEC saves 6 cycles and "
                            "4–5 bytes (verify A and Carry are not needed afterwards)."
                        ),
                        original_code="\n".join(o.raw_line.strip() for o in (cur, nxt, nxt2, nxt3)),
                        suggested_code=f"dec {cur.arg}",
                        cycles_saved=6,
                        bytes_saved=4,
                        auto_fixable=False,
                    )
                )

        # Rule 7: Duplicate flag ops (CLC/CLC, SEC/SEC, SEI/SEI...) and PHA/PLA NOPs
        if nxt is not None and not nxt.has_label_before:
            if cur.op in ("clc", "sec", "sei", "cli", "cld", "sed", "clv") and nxt.op == cur.op:
                hints.append(
                    OptimizationHint(
                        rule_id="DUPLICATE_FLAG_OP",
                        category="size",
                        line_start=nxt.line_no,
                        line_end=nxt.line_no,
                        title=f"Duplicate {cur.op.upper()} instruction",
                        explanation=f"Back-to-back {cur.op.upper()} instructions have no extra effect.",
                        original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                        suggested_code=cur.raw_line.strip(),
                        cycles_saved=2,
                        bytes_saved=1,
                        auto_fixable=True,
                        replacement_lines=[],
                    )
                )
            elif cur.op == "pha" and nxt.op == "pla":
                hints.append(
                    OptimizationHint(
                        rule_id="PHA_PLA_NOP",
                        category="speed",
                        line_start=cur.line_no,
                        line_end=nxt.line_no,
                        title="Redundant PHA immediately followed by PLA",
                        explanation="Pushing A and immediately pulling A wastes 7 cycles and 2 bytes.",
                        original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                        suggested_code="; (remove PHA / PLA pair)",
                        cycles_saved=7,
                        bytes_saved=2,
                        auto_fixable=False,
                    )
                )

        # Rule 8: Explicit 4-digit hex zero-page address ($00xx -> $xx)
        if cur.arg and not cur.arg.startswith("#"):
            m_zp4 = re.match(r"^\$00([0-9a-fA-F]{2})(.*)$", cur.arg)
            if m_zp4 and cur.op not in ("jmp", "jsr"):
                short_arg = f"${m_zp4.group(1)}{m_zp4.group(2)}"
                new_line = cur.raw_line.replace(f"$00{m_zp4.group(1)}", f"${m_zp4.group(1)}", 1)
                hints.append(
                    OptimizationHint(
                        rule_id="ABS_ZERO_PAGE",
                        category="speed",
                        line_start=cur.line_no,
                        line_end=cur.line_no,
                        title=f"Use Zero-Page addressing: {cur.op.upper()} {short_arg}",
                        explanation=(
                            f"Address $00{m_zp4.group(1)} is in Zero Page ($00-$FF). Writing ${m_zp4.group(1)} "
                            "ensures 2-byte Zero-Page addressing, saving 1 cycle and 1 byte."
                        ),
                        original_code=cur.raw_line.strip(),
                        suggested_code=f"{cur.op} {short_arg}",
                        cycles_saved=1,
                        bytes_saved=1,
                        auto_fixable=True,
                        replacement_lines=[new_line],
                    )
                )

        # Rule 9: Up-counting loop INX + CPX #N + BNE loop -> suggest DEX countdown
        if (
            cur.op in ("inx", "iny")
            and nxt is not None
            and nxt2 is not None
            and not nxt.has_label_before
            and not nxt2.has_label_before
            and ((cur.op == "inx" and nxt.op == "cpx") or (cur.op == "iny" and nxt.op == "cpy"))
            and nxt.arg.startswith("#")
            and nxt2.op in ("bne", "bcc")
        ):
            reg = "X" if cur.op == "inx" else "Y"
            dec_op = "dex" if cur.op == "inx" else "dey"
            hints.append(
                OptimizationHint(
                    rule_id="COUNTDOWN_LOOP",
                    category="speed",
                    line_start=cur.line_no,
                    line_end=nxt2.line_no,
                    title=f"Countdown loop: replace {cur.op.upper()}/{nxt.op.upper()} {nxt.arg} with {dec_op.upper()}",
                    explanation=(
                        f"Counting {reg} down from {nxt.arg} to 0 lets {dec_op.upper()} set the Zero flag "
                        f"directly, eliminating {nxt.op.upper()} {nxt.arg} on every iteration (-2 cycles/iter, -2 bytes)."
                    ),
                    original_code="\n".join(o.raw_line.strip() for o in (cur, nxt, nxt2)),
                    suggested_code=f"{dec_op}\n{nxt2.op} {nxt2.arg}",
                    cycles_saved=2,
                    bytes_saved=2,
                    auto_fixable=False,
                )
            )

        # Rule 10: Dead / unreachable code after unconditional JMP / RTS / RTI
        if cur.op in ("jmp", "rts", "rti") and nxt is not None and not nxt.has_label_before:
            hints.append(
                OptimizationHint(
                    rule_id="DEAD_CODE",
                    category="warning",
                    line_start=nxt.line_no,
                    line_end=nxt.line_no,
                    title=f"Unreachable instruction '{nxt.op.upper()}' after unconditional {cur.op.upper()}",
                    explanation=(
                        f"No label precedes line {nxt.line_no} after {cur.op.upper()}, so this instruction "
                        "can never be reached by normal execution."
                    ),
                    original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                    suggested_code="; Add a label or remove dead code",
                    cycles_saved=0,
                    bytes_saved=2,
                    auto_fixable=False,
                )
            )

        # Rule 11: Long consecutive ASL/LSR shift chain (4+ in a row)
        if cur.op in ("asl", "lsr") and (not cur.arg or cur.arg.lower() == "a"):
            if i == 0 or ops[i - 1].op != cur.op or ops[i - 1].has_label_before:
                run_end = i
                while (
                    run_end + 1 < n
                    and ops[run_end + 1].op == cur.op
                    and (not ops[run_end + 1].arg or ops[run_end + 1].arg.lower() == "a")
                    and not ops[run_end + 1].has_label_before
                ):
                    run_end += 1
                run_len = run_end - i + 1
                if run_len >= 4:
                    hints.append(
                        OptimizationHint(
                            rule_id="SHIFT_CHAIN",
                            category="speed",
                            line_start=cur.line_no,
                            line_end=ops[run_end].line_no,
                            title=f"{run_len}x consecutive {cur.op.upper()} on accumulator ({run_len * 2} cyc)",
                            explanation=(
                                f"Using a 256-byte lookup table (e.g. `lda shift_tbl,x`, 4 cyc) or nibble-swap "
                                f"table replaces {run_len} shifts ({run_len * 2} cycles) in hot inner loops."
                            ),
                            original_code="\n".join(ops[k].raw_line.strip() for k in range(i, run_end + 1)),
                            suggested_code=f"tax\nlda {cur.op}{run_len}_table,x  // 6 cyc total",
                            cycles_saved=max(0, run_len * 2 - 6),
                            bytes_saved=0,
                            auto_fixable=False,
                        )
                    )

    # Rule 12: Branch Viewer integration — out-of-range, page crossings, and branch-over-JMP
    branch_report = analyze_branches(source_text, symbols=symbols)
    branch_by_line = {b.source_line: b for b in branch_report.branches}

    for b in branch_report.branches:
        if b.out_of_range:
            hints.append(
                OptimizationHint(
                    rule_id="BRANCH_OUT_OF_RANGE",
                    category="warning",
                    line_start=b.source_line,
                    line_end=b.source_line,
                    title=f"Branch {b.mnemonic} {b.operand} out of 6502 range ({b.byte_offset:+d} bytes)",
                    explanation=(
                        "6502 conditional branches only reach -128..+127 bytes. Invert the branch "
                        "to skip over a JMP, or move the target closer."
                    ),
                    original_code=f"{b.mnemonic.lower()} {b.operand}",
                    suggested_code=f"{_BRANCH_INVERT.get(b.mnemonic.lower(), 'bne')} !skip+\njmp {b.operand}\n!skip:",
                    cycles_saved=0,
                    bytes_saved=0,
                    auto_fixable=False,
                )
            )
        elif b.kind == "branch" and b.crosses_page:
            loop_note = " (inside a backward loop!)" if b.direction == "up" else ""
            hints.append(
                OptimizationHint(
                    rule_id="BRANCH_PAGE_CROSS",
                    category="speed",
                    line_start=b.source_line,
                    line_end=b.source_line,
                    title=f"Page-crossing branch {b.mnemonic} {b.operand} (+1 cycle penalty){loop_note}",
                    explanation=(
                        f"Branch at ${b.source_address:04X} crosses a 256-byte page boundary to "
                        f"${b.target_address:04X}, costing 4 cycles instead of 3 whenever taken. "
                        "Consider `.align $100` or reordering routines if this loop is timing-critical."
                    ),
                    original_code=f"{b.mnemonic.lower()} {b.operand}",
                    suggested_code=".align $100  // align hot loop to avoid page crossing",
                    cycles_saved=1,
                    bytes_saved=0,
                    auto_fixable=False,
                )
            )

    # Rule 13: Branch-over-JMP when JMP target is actually within short branch range
    for i, cur in enumerate(ops):
        if cur.op in BRANCH_MNEMONICS and i + 2 < n:
            nxt = ops[i + 1]
            nxt2 = ops[i + 2]
            if nxt.op == "jmp" and not nxt.has_label_before and not nxt.arg.startswith("("):
                br = branch_by_line.get(cur.line_no)
                jmp_br = branch_by_line.get(nxt.line_no)
                if (
                    br is not None
                    and jmp_br is not None
                    and br.target_line == nxt2.line_no
                    and jmp_br.target_address is not None
                ):
                    short_offset = jmp_br.target_address - ((br.source_address + 2) & 0xFFFF)
                    if -120 <= short_offset <= 120:
                        inv = _BRANCH_INVERT[cur.op]
                        prefix = f"{cur.label_prefix}: " if cur.label_prefix else cur.indent
                        hints.append(
                            OptimizationHint(
                                rule_id="BRANCH_OVER_JMP",
                                category="speed",
                                line_start=cur.line_no,
                                line_end=nxt.line_no,
                                title=f"Shorten {cur.op.upper()}+JMP to direct {inv.upper()} {nxt.arg}",
                                explanation=(
                                    f"Target '{nxt.arg}' is only {short_offset:+d} bytes away (within ±127 B). "
                                    f"Inverting to {inv.upper()} {nxt.arg} saves 3 cycles and 3 bytes."
                                ),
                                original_code=f"{cur.raw_line.strip()}\n{nxt.raw_line.strip()}",
                                suggested_code=f"{inv} {nxt.arg}",
                                cycles_saved=3,
                                bytes_saved=3,
                                auto_fixable=True,
                                replacement_lines=[f"{prefix}{inv} {nxt.arg}"],
                            )
                        )

    # Rule 14: Zero-page promotion candidates for frequently accessed absolute RAM variables
    for var_name, cnt in mem_access_counts.most_common(5):
        if cnt >= 4:
            first_ln = mem_first_line[var_name]
            hints.append(
                OptimizationHint(
                    rule_id="ZP_PROMOTION",
                    category="speed",
                    line_start=first_ln,
                    line_end=first_ln,
                    title=f"Promote '{var_name}' to Zero Page ({cnt} accesses)",
                    explanation=(
                        f"'{var_name}' is referenced {cnt} times in absolute RAM ($0200-$CFFF). "
                        f"Moving it to free Zero Page ($02-$FB) saves {cnt} cycles and {cnt} bytes total."
                    ),
                    original_code=f"{var_name} (absolute RAM, 3 bytes / 4 cyc)",
                    suggested_code=f".const {var_name} = $fb  // Zero Page (2 bytes / 3 cyc)",
                    cycles_saved=cnt,
                    bytes_saved=cnt,
                    auto_fixable=False,
                )
            )

    # Rule 15: Raster cycle budget & VIC-II bad-line overflow warnings
    if include_raster:
        try:
            rprof = profile_6502_asm(source_text, source_name="editor.asm")
            for seg in rprof.segments:
                if seg.overflow_pal or seg.overflow_ntsc:
                    std = "PAL/NTSC" if (seg.overflow_pal and seg.overflow_ntsc) else ("PAL" if seg.overflow_pal else "NTSC")
                    hints.append(
                        OptimizationHint(
                            rule_id="RASTER_OVERFLOW",
                            category="warning",
                            line_start=1,
                            line_end=1,
                            title=f"{std} raster cycle overflow in {seg.label} (line {seg.raster_line})",
                            explanation=(
                                f"Segment uses ~{seg.estimated_cycles} cycles vs budget "
                                f"PAL={seg.pal_budget_cycles} / NTSC={seg.ntsc_budget_cycles} cyc"
                                + (" on a VIC-II BAD LINE (-40 cyc DMA steal)!" if seg.is_bad_line else ".")
                            ),
                            original_code=f"{seg.label}: {seg.estimated_cycles} cyc",
                            suggested_code="Move non-visual work outside the raster split or shift split off bad line.",
                            cycles_saved=0,
                            bytes_saved=0,
                            auto_fixable=False,
                        )
                    )
        except Exception:
            pass

    # Sort hints by line number, then highest savings first
    hints.sort(key=lambda h: (h.line_start, -(h.cycles_saved + h.bytes_saved), h.rule_id))
    total_cycles = sum(o.cycles for o in ops)
    return OptimizationReport(
        hints=hints,
        instruction_count=len(ops),
        estimated_total_cycles=total_cycles,
    )


def apply_optimization_fix(source_text: str, hint: OptimizationHint) -> Tuple[str, bool]:
    """
    Apply a single safe auto-fixable ``OptimizationHint`` to ``source_text``.
    Returns ``(updated_source, applied)``.
    """
    if not hint.auto_fixable or hint.replacement_lines is None:
        return source_text, False
    lines = source_text.splitlines()
    start_idx = hint.line_start - 1
    end_idx = hint.line_end  # exclusive
    if start_idx < 0 or end_idx > len(lines) or start_idx >= end_idx:
        return source_text, False
    trailing_nl = "\n" if source_text.endswith("\n") else ""
    new_lines = lines[:start_idx] + list(hint.replacement_lines) + lines[end_idx:]
    return "\n".join(new_lines) + trailing_nl, True


def apply_all_safe_fixes(source_text: str, report: Optional[OptimizationReport] = None) -> Tuple[str, int]:
    """
    Apply all non-overlapping safe auto-fixable hints from bottom to top so line
    numbers stay valid. Returns ``(updated_source, applied_count)``.
    """
    rep = report if report is not None else analyze_assembly(source_text)
    fixable = [h for h in rep.hints if h.auto_fixable and h.replacement_lines is not None]
    # Apply from bottom of file upwards, skipping overlapping line ranges
    fixable.sort(key=lambda h: (h.line_start, h.line_end), reverse=True)
    current = source_text
    applied = 0
    lowest_touched = 10**9
    for h in fixable:
        if h.line_end >= lowest_touched:
            continue
        updated, ok = apply_optimization_fix(current, h)
        if ok:
            current = updated
            lowest_touched = h.line_start
            applied += 1
    return current, applied
