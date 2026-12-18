"""
6502/6510 Branch & Jump Control-Flow Analyzer for C64U Studio.

Inspired by CBM prg Studio's Branch Viewer and tailored for KickAssembler v5.x
and ACME 6502 assembly:
- Estimates exact byte sizes and program counter (PC) addresses for every source
  line, tracking `* = $xxxx`, `.pc = $xxxx`, `BasicUpstart2(...)`, `.const` /
  `.label` zero-page constants, data directives (`.byte`, `.word`, `.fill`,
  `.text`), named labels, KickAssembler `!local:` multi-labels (`!wait-` /
  `!wait+`), and ACME anonymous labels (`-`, `+`).
- Optionally merges exact symbol addresses from `.sym` / `.vs` / `.lbl` files.
- Resolves every conditional branch (`BCC`, `BCS`, `BEQ`, `BMI`, `BNE`, `BPL`,
  `BVC`, `BVS`), jump (`JMP`), and call (`JSR`) to its target line & address.
- Computes signed relative byte offsets (`-128..+127`), flags **out-of-range**
  conditional branches before assembly, detects **page-crossing (+1 cycle)**
  penalties across `$xx00` boundaries, and assigns non-overlapping visual lanes
  for rendering jump arcs in C64U Studio's Branch Viewer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .symbols import DebugSymbol


BRANCH_MNEMONICS = frozenset({"bcc", "bcs", "beq", "bmi", "bne", "bpl", "bvc", "bvs"})
JUMP_MNEMONICS = frozenset({"jmp"})
CALL_MNEMONICS = frozenset({"jsr"})
CONTROL_FLOW_MNEMONICS = BRANCH_MNEMONICS | JUMP_MNEMONICS | CALL_MNEMONICS

_IMPLIED_OPS = frozenset(
    {
        "brk", "clc", "cld", "cli", "clv", "dex", "dey", "inx", "iny",
        "nop", "pha", "php", "pla", "plp", "rti", "rts", "sec", "sed",
        "sei", "tax", "tay", "tsx", "txa", "txs", "tya",
    }
)
_ACC_OR_MEM_OPS = frozenset({"asl", "lsr", "rol", "ror"})
_ALL_6502_OPS = (
    _IMPLIED_OPS
    | _ACC_OR_MEM_OPS
    | CONTROL_FLOW_MNEMONICS
    | frozenset(
        {
            "adc", "and", "bit", "cmp", "cpx", "cpy", "dec", "eor",
            "inc", "lda", "ldx", "ldy", "ora", "sbc", "sta", "stx", "sty",
        }
    )
)

_ORIGIN_RE = re.compile(r"^(?:\*|\.pc)\s*=\s*(\$[0-9a-fA-F]+|0x[0-9a-fA-F]+|\d+)", re.IGNORECASE)
_CONST_RE = re.compile(
    r"^(?:\.const|\.label|\.var|!set)?\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\$[0-9a-fA-F]+|0x[0-9a-fA-F]+|%[01]+|\d+)",
    re.IGNORECASE,
)
_LABEL_DEF_RE = re.compile(r"^(!?[A-Za-z_][A-Za-z0-9_]*):(.*)$")
_ANON_LABEL_RE = re.compile(r"^([+-]+)\s*(.*)$")
_HEX_DEC_RE = re.compile(r"^(?:\$([0-9a-fA-F]+)|0x([0-9a-fA-F]+)|%([01]+)|(\d+))$", re.IGNORECASE)


def _strip_asm_comment(line: str) -> str:
    in_quote = False
    quote_ch = ""
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if in_quote:
            if ch == quote_ch:
                in_quote = False
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = True
            quote_ch = ch
            i += 1
            continue
        if ch == ";":
            return line[:i].strip()
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            return line[:i].strip()
        i += 1
    return line.strip()


def _parse_int_expr(tok: str, consts: Dict[str, int]) -> Optional[int]:
    t = tok.strip()
    if not t:
        return None
    m = _HEX_DEC_RE.match(t)
    if m:
        if m.group(1):
            return int(m.group(1), 16)
        if m.group(2):
            return int(m.group(2), 16)
        if m.group(3):
            return int(m.group(3), 2)
        return int(m.group(4), 10)
    if t.lower() in consts:
        return consts[t.lower()]
    # Simple `SYMBOL + N` or `SYMBOL - N`
    m_arith = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*([+-])\s*(\$[0-9a-fA-F]+|\d+)$", t)
    if m_arith and m_arith.group(1).lower() in consts:
        base = consts[m_arith.group(1).lower()]
        rhs = _parse_int_expr(m_arith.group(3), consts)
        if rhs is not None:
            return base + rhs if m_arith.group(2) == "+" else base - rhs
    return None


def _estimate_directive_bytes(code: str, pc: int, consts: Dict[str, int]) -> Tuple[int, Optional[int]]:
    """
    Estimate byte length for common KickAssembler / ACME data directives.
    Returns ``(byte_len, new_origin_or_none)``.
    """
    low = code.lower()
    m_org = _ORIGIN_RE.match(code)
    if m_org:
        val = _parse_int_expr(m_org.group(1), consts)
        return (0, val)

    if low.startswith("basicupstart2") or low.startswith("basicupstart("):
        # Standard $0801..$080D (13 bytes) SYS stub
        return (13, 0x0801)

    if re.match(r"^(?:\.align|!align)\b", low):
        parts = code.split(None, 1)
        if len(parts) > 1:
            align = _parse_int_expr(parts[1].split(",")[0], consts)
            if align and align > 0:
                rem = pc % align
                return ((align - rem) % align, None)
        return (0, None)

    if re.match(r"^(?:\.fill|!fill)\b", low):
        parts = code.split(None, 1)
        if len(parts) > 1:
            cnt = _parse_int_expr(parts[1].split(",")[0], consts)
            if cnt is not None and 0 <= cnt <= 0x10000:
                return (cnt, None)
        return (0, None)

    if re.match(r"^(?:\.byte|!byte|!by|\.by)\b", low):
        parts = code.split(None, 1)
        if len(parts) > 1:
            return (max(1, len([p for p in parts[1].split(",") if p.strip()])), None)
        return (0, None)

    if re.match(r"^(?:\.word|!word|!wo|\.wo)\b", low):
        parts = code.split(None, 1)
        if len(parts) > 1:
            return (2 * max(1, len([p for p in parts[1].split(",") if p.strip()])), None)
        return (0, None)

    if re.match(r"^(?:\.text|!text|!tx|!pet|!scr)\b", low):
        m_str = re.search(r'"([^"]*)"', code)
        if m_str:
            return (len(m_str.group(1)), None)
        return (0, None)

    return (0, None)


def estimate_instruction_size(op: str, arg: str, consts: Dict[str, int]) -> int:
    """Return exact 6502 instruction length in bytes (1, 2, or 3)."""
    op_l = op.lower()
    if op_l not in _ALL_6502_OPS:
        return 0
    if op_l in _IMPLIED_OPS:
        return 1
    if op_l in BRANCH_MNEMONICS:
        return 2
    if op_l in ("jmp", "jsr"):
        return 3
    if op_l in _ACC_OR_MEM_OPS and (not arg or arg.strip().lower() == "a"):
        return 1

    a = arg.strip()
    if not a:
        return 1
    if a.startswith("#"):
        return 2
    if a.startswith("("):
        # (zp,X) or (zp),Y are 2 bytes; JMP (abs) already returned 3 above
        return 2

    # Check explicit .z / .a KickAssembler suffixes or zero-page value
    base_expr = a.split(",")[0].strip()
    if base_expr.startswith("<") or base_expr.startswith(">"):
        # Usually immediate or ZP expression
        return 2 if a.startswith("#") else 3
    val = _parse_int_expr(base_expr, consts)
    if val is not None and 0 <= val <= 0xFF:
        # Note: explicit 4-digit hex like $0040 is often assembled as ZP by KickAss,
        # unless forced absolute with `.abs`; 2 bytes for ZP, 3 for absolute
        if not re.fullmatch(r"\$00[0-9a-fA-F]{2}", base_expr):
            return 2
    return 3


@dataclass
class BranchTargetInfo:
    """Detailed control-flow jump record for a single 6502 branch, JMP, or JSR."""

    source_line: int
    source_address: int
    mnemonic: str
    operand: str
    kind: str  # "branch", "jump", "call"
    target_label: str
    target_line: Optional[int] = None
    target_address: Optional[int] = None
    byte_offset: Optional[int] = None
    direction: str = "external"  # "up", "down", "self", "external"
    out_of_range: bool = False
    crosses_page: bool = False
    base_cycles: int = 2
    taken_cycles: int = 3
    lane: int = 0
    resolved: bool = False

    @property
    def status(self) -> str:
        if not self.resolved:
            return "EXTERNAL" if self.target_address is not None else "UNRESOLVED"
        if self.out_of_range:
            return "OUT OF RANGE"
        if self.kind == "branch" and self.crosses_page:
            return "PAGE CROSS (+1c)"
        if self.direction == "up":
            return "LOOP"
        if self.direction == "self":
            return "SELF LOOP"
        return "OK"

    @property
    def offset_text(self) -> str:
        if self.byte_offset is None:
            return "—"
        return f"{self.byte_offset:+d} B"

    def to_dict(self) -> Dict[str, object]:
        return {
            "source_line": self.source_line,
            "source_address": self.source_address,
            "hex_source_address": f"${self.source_address:04X}",
            "mnemonic": self.mnemonic,
            "operand": self.operand,
            "kind": self.kind,
            "target_label": self.target_label,
            "target_line": self.target_line,
            "target_address": self.target_address,
            "hex_target_address": f"${self.target_address:04X}" if self.target_address is not None else None,
            "byte_offset": self.byte_offset,
            "direction": self.direction,
            "out_of_range": self.out_of_range,
            "crosses_page": self.crosses_page,
            "base_cycles": self.base_cycles,
            "taken_cycles": self.taken_cycles,
            "lane": self.lane,
            "resolved": self.resolved,
            "status": self.status,
        }


@dataclass
class BranchAnalysisReport:
    """Aggregate control-flow map for an entire 6502 assembly source buffer."""

    line_addresses: Dict[int, int] = field(default_factory=dict)
    labels: Dict[str, Tuple[int, int]] = field(default_factory=dict)  # lower_name -> (line_no, addr)
    branches: List[BranchTargetInfo] = field(default_factory=list)
    total_lines: int = 0

    @property
    def conditional_branches(self) -> List[BranchTargetInfo]:
        return [b for b in self.branches if b.kind == "branch"]

    @property
    def out_of_range_branches(self) -> List[BranchTargetInfo]:
        return [b for b in self.branches if b.out_of_range]

    @property
    def page_crossing_branches(self) -> List[BranchTargetInfo]:
        return [b for b in self.branches if b.kind == "branch" and b.crosses_page]

    @property
    def loops(self) -> List[BranchTargetInfo]:
        return [b for b in self.branches if b.direction in ("up", "self")]

    @property
    def max_lane(self) -> int:
        return max((b.lane for b in self.branches if b.target_line is not None), default=0)

    def summary(self) -> str:
        c_cnt = len(self.conditional_branches)
        j_cnt = sum(1 for b in self.branches if b.kind == "jump")
        s_cnt = sum(1 for b in self.branches if b.kind == "call")
        oor = len(self.out_of_range_branches)
        pcross = len(self.page_crossing_branches)
        return (
            f"{len(self.branches)} jump(s) ({c_cnt} branch, {j_cnt} JMP, {s_cnt} JSR) | "
            f"{len(self.loops)} loop(s) | {pcross} page-cross | {oor} out-of-range"
        )

    def format_report(self) -> str:
        lines = [f"6502 Branch & Jump Viewer: {self.summary()}"]
        if not self.branches:
            lines.append("  No branch, JMP, or JSR instructions found.")
            return "\n".join(lines)
        for b in self.branches:
            tgt = f"L{b.target_line}" if b.target_line is not None else "EXT"
            taddr = f"${b.target_address:04X}" if b.target_address is not None else "????"
            lines.append(
                f"  L{b.source_line:<4d} ${b.source_address:04X}  {b.mnemonic:<3s} {b.operand:<18s} "
                f"-> {tgt:<5s} ({taddr})  {b.offset_text:>6s}  [{b.status}]"
            )
        return "\n".join(lines)

    def to_dict(self) -> Dict[str, object]:
        return {
            "total_lines": self.total_lines,
            "summary": self.summary(),
            "branch_count": len(self.branches),
            "out_of_range_count": len(self.out_of_range_branches),
            "page_crossing_count": len(self.page_crossing_branches),
            "loop_count": len(self.loops),
            "branches": [b.to_dict() for b in self.branches],
        }


def _assign_visual_lanes(branches: List[BranchTargetInfo]) -> None:
    """Assign compact non-overlapping vertical column lanes for drawing jump arcs."""
    spanned = [b for b in branches if b.target_line is not None]
    # Shorter spans go on inner lanes (closest to code) so long jumps wrap cleanly outside
    spanned.sort(key=lambda b: (abs((b.target_line or b.source_line) - b.source_line), b.source_line))
    lane_intervals: List[List[Tuple[int, int]]] = []
    for b in spanned:
        lo = min(b.source_line, b.target_line or b.source_line)
        hi = max(b.source_line, b.target_line or b.source_line)
        placed = False
        for lane_idx, intervals in enumerate(lane_intervals):
            if all(hi < a or lo > c for a, c in intervals):
                intervals.append((lo, hi))
                b.lane = lane_idx
                placed = True
                break
        if not placed:
            b.lane = len(lane_intervals)
            lane_intervals.append([(lo, hi)])


def analyze_branches(
    source_text: str,
    *,
    symbols: Sequence[DebugSymbol] = (),
    default_origin: int = 0x0810,
) -> BranchAnalysisReport:
    """
    Analyze 6502 assembly source text and return a complete ``BranchAnalysisReport``
    describing every branch, jump, and subroutine call along with offsets, page
    crossings, out-of-range errors, and visual arc lanes.
    """
    lines = source_text.splitlines()
    sym_addr_by_lower: Dict[str, int] = {s.name.lower(): s.address for s in symbols}

    # Pass 1: collect constants, origins, line PCs, named labels, multi-labels (!foo:), and anon labels (-/+)
    consts: Dict[str, int] = {}
    named_labels: Dict[str, Tuple[int, int]] = {}  # lower -> (line_no, addr)
    multi_labels: Dict[str, List[Tuple[int, int]]] = {}  # "!name" lower -> list of (line_no, addr)
    anon_minus: List[Tuple[int, int]] = []  # (line_no, addr)
    anon_plus: List[Tuple[int, int]] = []  # (line_no, addr)
    line_addresses: Dict[int, int] = {}
    raw_cf_ops: List[Tuple[int, int, str, str]] = []  # (line_no, addr, mnemonic, operand)

    pc = default_origin
    for line_no, raw in enumerate(lines, start=1):
        code = _strip_asm_comment(raw)
        if not code:
            continue

        # Record constant definitions (.const / .label / foo = $xx)
        m_const = _CONST_RE.match(code)
        if m_const and not code.lstrip().startswith(("*", ".pc")):
            cname = m_const.group(1)
            cval = _parse_int_expr(m_const.group(2), consts)
            if cval is not None:
                consts[cname.lower()] = cval
            continue

        # Handle origins & directives
        dir_len, new_org = _estimate_directive_bytes(code, pc, consts)
        if new_org is not None:
            pc = new_org
            line_addresses[line_no] = pc
            pc = (pc + dir_len) & 0xFFFF
            continue

        # Strip optional leading label(s)
        rest = code
        while True:
            m_lbl = _LABEL_DEF_RE.match(rest)
            if m_lbl:
                lbl_name = m_lbl.group(1)
                low_lbl = lbl_name.lower()
                resolved_pc = sym_addr_by_lower.get(low_lbl, pc)
                if low_lbl in sym_addr_by_lower:
                    pc = resolved_pc
                if lbl_name.startswith("!"):
                    multi_labels.setdefault(low_lbl, []).append((line_no, pc))
                else:
                    named_labels[low_lbl] = (line_no, pc)
                line_addresses[line_no] = pc
                rest = m_lbl.group(2).strip()
                continue
            m_anon = _ANON_LABEL_RE.match(rest)
            if m_anon and m_anon.group(1)[0] in ("-", "+") and set(m_anon.group(1)) in ({"-"}, {"+"}):
                marker = m_anon.group(1)
                if marker[0] == "-":
                    anon_minus.append((line_no, pc))
                else:
                    anon_plus.append((line_no, pc))
                line_addresses[line_no] = pc
                rest = m_anon.group(2).strip()
                continue
            break

        if not rest:
            continue

        # Data directive on same line after label
        dlen, dorg = _estimate_directive_bytes(rest, pc, consts)
        if dorg is not None:
            pc = dorg
            line_addresses[line_no] = pc
            pc = (pc + dlen) & 0xFFFF
            continue
        if dlen > 0:
            line_addresses[line_no] = pc
            pc = (pc + dlen) & 0xFFFF
            continue

        # Ignore other assembler directives (.macro, .if, .namespace, etc.)
        if rest.startswith((".", "!", "{", "}")):
            continue

        tokens = rest.split(None, 1)
        op = tokens[0].lower()
        arg = tokens[1].strip() if len(tokens) > 1 else ""
        if op in _ALL_6502_OPS:
            line_addresses[line_no] = pc
            if op in CONTROL_FLOW_MNEMONICS:
                raw_cf_ops.append((line_no, pc, op.upper(), arg))
            size = estimate_instruction_size(op, arg, consts)
            pc = (pc + size) & 0xFFFF

    # Pass 2: resolve targets for every branch, JMP, and JSR
    branches: List[BranchTargetInfo] = []
    for src_line, src_pc, mnem, arg in raw_cf_ops:
        mnem_l = mnem.lower()
        kind = "branch" if mnem_l in BRANCH_MNEMONICS else ("call" if mnem_l == "jsr" else "jump")
        clean_target = arg.strip()
        # Strip indirect parentheses for JMP (vec)
        is_indirect = clean_target.startswith("(") and clean_target.endswith(")")
        lookup = clean_target[1:-1].strip() if is_indirect else clean_target
        lookup_low = lookup.lower()

        target_line: Optional[int] = None
        target_addr: Optional[int] = None
        resolved = False

        # Case A: KickAssembler multi-label reference `!wait-` or `!wait+` (or `!wait--` / `!wait++`)
        m_multi = re.match(r"^(!?[A-Za-z_][A-Za-z0-9_]*)([+-]+)$", lookup)
        if m_multi:
            base_name = m_multi.group(1)
            suffix = m_multi.group(2)
            key = base_name.lower() if base_name.startswith("!") else f"!{base_name.lower()}"
            occ = multi_labels.get(key, [])
            if occ:
                steps = len(suffix)
                if suffix[0] == "-":
                    prior = [item for item in occ if item[0] <= src_line]
                    if len(prior) >= steps:
                        target_line, target_addr = prior[-steps]
                        resolved = True
                else:
                    after = [item for item in occ if item[0] > src_line]
                    if len(after) >= steps:
                        target_line, target_addr = after[steps - 1]
                        resolved = True

        # Case B: ACME anonymous `-`, `--`, `+`, `++`
        elif re.fullmatch(r"-+", lookup):
            steps = len(lookup)
            prior = [item for item in anon_minus if item[0] <= src_line]
            if len(prior) >= steps:
                target_line, target_addr = prior[-steps]
                resolved = True
        elif re.fullmatch(r"\++", lookup):
            steps = len(lookup)
            after = [item for item in anon_plus if item[0] > src_line]
            if len(after) >= steps:
                target_line, target_addr = after[steps - 1]
                resolved = True

        # Case C: Named label in file
        elif lookup_low in named_labels:
            target_line, target_addr = named_labels[lookup_low]
            resolved = True

        # Case D: External symbol or literal address ($FFD2, *+2, etc.)
        else:
            if lookup_low in sym_addr_by_lower:
                target_addr = sym_addr_by_lower[lookup_low]
            elif lookup.startswith("*"):
                # Self-relative e.g. `bne *` or `bne *+4`
                if lookup == "*":
                    target_line = src_line
                    target_addr = src_pc
                    resolved = True
                else:
                    m_rel = re.match(r"^\*\s*([+-])\s*(\$[0-9a-fA-F]+|\d+)$", lookup)
                    if m_rel:
                        delta = _parse_int_expr(m_rel.group(2), consts)
                        if delta is not None:
                            target_addr = (src_pc + (delta if m_rel.group(1) == "+" else -delta)) & 0xFFFF
            else:
                val = _parse_int_expr(lookup, consts)
                if val is not None:
                    target_addr = val & 0xFFFF

        # Compute direction, offset, page crossing, and cycles
        byte_offset: Optional[int] = None
        out_of_range = False
        crosses_page = False
        direction = "external"

        if target_line is not None:
            if target_line < src_line:
                direction = "up"
            elif target_line > src_line:
                direction = "down"
            else:
                direction = "self"

        if target_addr is not None and kind == "branch":
            next_pc = (src_pc + 2) & 0xFFFF
            byte_offset = target_addr - next_pc
            out_of_range = byte_offset < -128 or byte_offset > 127
            crosses_page = (next_pc >> 8) != (target_addr >> 8)
            base_cycles = 2
            taken_cycles = 4 if crosses_page else 3
        elif kind == "call":
            base_cycles = 6
            taken_cycles = 6
        else:
            base_cycles = 5 if is_indirect else 3
            taken_cycles = base_cycles

        branches.append(
            BranchTargetInfo(
                source_line=src_line,
                source_address=src_pc,
                mnemonic=mnem,
                operand=clean_target,
                kind=kind,
                target_label=lookup,
                target_line=target_line,
                target_address=target_addr,
                byte_offset=byte_offset,
                direction=direction,
                out_of_range=out_of_range,
                crosses_page=crosses_page,
                base_cycles=base_cycles,
                taken_cycles=taken_cycles,
                resolved=resolved,
            )
        )

    _assign_visual_lanes(branches)

    return BranchAnalysisReport(
        line_addresses=line_addresses,
        labels=named_labels,
        branches=branches,
        total_lines=len(lines),
    )
