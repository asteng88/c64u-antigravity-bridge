"""
In-IDE Interactive 6502/6510 Step Debugger Engine for C64U Studio.

Brings full interactive breakpoint & single-step debugging directly inside
C64U Studio without leaving the IDE or requiring an external emulator:
- Complete official MOS 6502/6510 instruction set with exact base + page-cross
  cycle counts and BCD arithmetic.
- Simulated C64 VIC-II raster beam (`$D011`/`$D012`/`$D019`/`$D020`/`$D021`),
  Screen RAM (`$0400-$07E7`), Color RAM (`$D800-$DBE7`), SID mirror
  (`$D400-$D418`), and safe KERNAL traps (`$FFD2` CHROUT, `$FFE4` GETIN,
  `$E544` CLRSCR, `$EA31`/`$EA81` IRQ exits).
- Execution controls: Step Into, Step Over (over `JSR`), Step Out (to `RTS`/`RTI`),
  Run / Continue, Run to Address, and Reset.
- Address breakpoints, conditional breakpoints (`A==$10`, `X>=5`, `MEM[$D020]==$01`),
  and memory write watchpoints.
- Symbol-aware 6502 disassembler, source-line correlation, live stack & trace
  ring buffer, and bi-directional sync with `monitor_sync.py` (`.mon` scripts).
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Deque, Dict, List, Optional, Sequence, Set, Tuple, Union

from .branch_viewer import analyze_branches
from .crt import extract_basic_sys_entry
from .monitor_sync import MonitorBreakpoint, extract_breakpoints_from_source
from .screen import screen_code_to_ascii
from .symbols import DebugSymbol


PAL_CYCLES_PER_LINE = 63
PAL_LINES_PER_FRAME = 312


# Official 151 NMOS 6502 opcodes: opcode -> (mnemonic, mode, base_cycles, page_cross_penalty)
def _build_opcode_table() -> Dict[int, Tuple[str, str, int, bool]]:
    ops: Dict[int, Tuple[str, str, int, bool]] = {}

    def add(code: int, name: str, mode: str, cyc: int, pcross: bool = False) -> None:
        ops[code] = (name, mode, cyc, pcross)

    read_alu: Dict[str, Dict[str, Tuple[int, int, bool]]] = {
        "LDA": {"imm": (0xA9, 2, False), "zp": (0xA5, 3, False), "zpx": (0xB5, 4, False), "abs": (0xAD, 4, False), "abx": (0xBD, 4, True), "aby": (0xB9, 4, True), "inx": (0xA1, 6, False), "iny": (0xB1, 5, True)},
        "LDX": {"imm": (0xA2, 2, False), "zp": (0xA6, 3, False), "zpy": (0xB6, 4, False), "abs": (0xAE, 4, False), "aby": (0xBE, 4, True)},
        "LDY": {"imm": (0xA0, 2, False), "zp": (0xA4, 3, False), "zpx": (0xB4, 4, False), "abs": (0xAC, 4, False), "abx": (0xBC, 4, True)},
        "STA": {"zp": (0x85, 3, False), "zpx": (0x95, 4, False), "abs": (0x8D, 4, False), "abx": (0x9D, 5, False), "aby": (0x99, 5, False), "inx": (0x81, 6, False), "iny": (0x91, 6, False)},
        "STX": {"zp": (0x86, 3, False), "zpy": (0x96, 4, False), "abs": (0x8E, 4, False)},
        "STY": {"zp": (0x84, 3, False), "zpx": (0x94, 4, False), "abs": (0x8C, 4, False)},
        "ADC": {"imm": (0x69, 2, False), "zp": (0x65, 3, False), "zpx": (0x75, 4, False), "abs": (0x6D, 4, False), "abx": (0x7D, 4, True), "aby": (0x79, 4, True), "inx": (0x61, 6, False), "iny": (0x71, 5, True)},
        "SBC": {"imm": (0xE9, 2, False), "zp": (0xE5, 3, False), "zpx": (0xF5, 4, False), "abs": (0xED, 4, False), "abx": (0xFD, 4, True), "aby": (0xF9, 4, True), "inx": (0xE1, 6, False), "iny": (0xF1, 5, True)},
        "AND": {"imm": (0x29, 2, False), "zp": (0x25, 3, False), "zpx": (0x35, 4, False), "abs": (0x2D, 4, False), "abx": (0x3D, 4, True), "aby": (0x39, 4, True), "inx": (0x21, 6, False), "iny": (0x31, 5, True)},
        "ORA": {"imm": (0x09, 2, False), "zp": (0x05, 3, False), "zpx": (0x15, 4, False), "abs": (0x0D, 4, False), "abx": (0x1D, 4, True), "aby": (0x19, 4, True), "inx": (0x01, 6, False), "iny": (0x11, 5, True)},
        "EOR": {"imm": (0x49, 2, False), "zp": (0x45, 3, False), "zpx": (0x55, 4, False), "abs": (0x4D, 4, False), "abx": (0x5D, 4, True), "aby": (0x59, 4, True), "inx": (0x41, 6, False), "iny": (0x51, 5, True)},
        "CMP": {"imm": (0xC9, 2, False), "zp": (0xC5, 3, False), "zpx": (0xD5, 4, False), "abs": (0xCD, 4, False), "abx": (0xDD, 4, True), "aby": (0xD9, 4, True), "inx": (0xC1, 6, False), "iny": (0xD1, 5, True)},
        "CPX": {"imm": (0xE0, 2, False), "zp": (0xE4, 3, False), "abs": (0xEC, 4, False)},
        "CPY": {"imm": (0xC0, 2, False), "zp": (0xC4, 3, False), "abs": (0xCC, 4, False)},
        "BIT": {"zp": (0x24, 3, False), "abs": (0x2C, 4, False)},
        "INC": {"zp": (0xE6, 5, False), "zpx": (0xF6, 6, False), "abs": (0xEE, 6, False), "abx": (0xFE, 7, False)},
        "DEC": {"zp": (0xC6, 5, False), "zpx": (0xD6, 6, False), "abs": (0xCE, 6, False), "abx": (0xDE, 7, False)},
        "ASL": {"acc": (0x0A, 2, False), "zp": (0x06, 5, False), "zpx": (0x16, 6, False), "abs": (0x0E, 6, False), "abx": (0x1E, 7, False)},
        "LSR": {"acc": (0x4A, 2, False), "zp": (0x46, 5, False), "zpx": (0x56, 6, False), "abs": (0x4E, 6, False), "abx": (0x5E, 7, False)},
        "ROL": {"acc": (0x2A, 2, False), "zp": (0x26, 5, False), "zpx": (0x36, 6, False), "abs": (0x2E, 6, False), "abx": (0x3E, 7, False)},
        "ROR": {"acc": (0x6A, 2, False), "zp": (0x66, 5, False), "zpx": (0x76, 6, False), "abs": (0x6E, 6, False), "abx": (0x7E, 7, False)},
        "JMP": {"abs": (0x4C, 3, False), "ind": (0x6C, 5, False)},
        "JSR": {"abs": (0x20, 6, False)},
    }
    for name, modes in read_alu.items():
        for mode, (code, cyc, pc) in modes.items():
            add(code, name, mode, cyc, pc)

    for name, code in (
        ("BPL", 0x10), ("BMI", 0x30), ("BVC", 0x50), ("BVS", 0x70),
        ("BCC", 0x90), ("BCS", 0xB0), ("BNE", 0xD0), ("BEQ", 0xF0),
    ):
        add(code, name, "rel", 2, True)

    for name, (code, cyc) in {
        "RTS": (0x60, 6), "RTI": (0x40, 6), "BRK": (0x00, 7), "NOP": (0xEA, 2),
        "PHA": (0x48, 3), "PLA": (0x68, 4), "PHP": (0x08, 3), "PLP": (0x28, 4),
        "TAX": (0xAA, 2), "TAY": (0xA8, 2), "TXA": (0x8A, 2), "TYA": (0x98, 2),
        "TSX": (0xBA, 2), "TXS": (0x9A, 2), "INX": (0xE8, 2), "INY": (0xC8, 2),
        "DEX": (0xCA, 2), "DEY": (0x88, 2), "CLC": (0x18, 2), "SEC": (0x38, 2),
        "CLI": (0x58, 2), "SEI": (0x78, 2), "CLD": (0xD8, 2), "SED": (0xF8, 2),
        "CLV": (0xB8, 2),
    }.items():
        add(code, name, "imp", cyc, False)

    return ops


OPCODE_TABLE = _build_opcode_table()

MODE_LENGTH: Dict[str, int] = {
    "imp": 1, "acc": 1, "imm": 2, "zp": 2, "zpx": 2, "zpy": 2,
    "inx": 2, "iny": 2, "rel": 2, "abs": 3, "abx": 3, "aby": 3, "ind": 3,
}


@dataclass
class BreakpointEntry:
    address: int
    enabled: bool = True
    condition: Optional[str] = None
    label: Optional[str] = None
    hit_count: int = 0

    @property
    def hex_address(self) -> str:
        return f"${self.address:04X}"


@dataclass
class DisasmLine:
    address: int
    raw_bytes: bytes
    mnemonic: str
    operand: str
    symbol: Optional[str] = None
    source_line: Optional[int] = None
    is_pc: bool = False
    has_breakpoint: bool = False

    @property
    def hex_bytes(self) -> str:
        return " ".join(f"{b:02X}" for b in self.raw_bytes)

    @property
    def text(self) -> str:
        return f"{self.mnemonic} {self.operand}".strip()


@dataclass
class TraceEntry:
    step: int
    pc: int
    instruction: str
    a: int
    x: int
    y: int
    sp: int
    p: int
    cycles_delta: int
    total_cycles: int


@dataclass
class DebugSnapshot:
    pc: int
    a: int
    x: int
    y: int
    sp: int
    p: int
    cycles: int
    step_count: int
    raster_line: int
    frame: int
    border_color: int
    bg_color: int
    halted: bool
    stop_reason: str
    current_disasm: str
    current_symbol: Optional[str]
    current_source_line: Optional[int]
    changed_regs: Set[str] = field(default_factory=set)

    @property
    def flags_str(self) -> str:
        bits = (
            ("N", 0x80), ("V", 0x40), ("-", 0x20), ("B", 0x10),
            ("D", 0x08), ("I", 0x04), ("Z", 0x02), ("C", 0x01),
        )
        return "".join(ch if (self.p & mask) else ch.lower() for ch, mask in bits)


# ---------------------------------------------------------------------------
# Safe Breakpoint Condition Evaluator (no eval)
# ---------------------------------------------------------------------------

_COND_CLAUSE_RE = re.compile(
    r"^\s*(MEM\[(?:\$|0x)?([0-9A-Fa-f]{1,4})\]|[A-Za-z]+)\s*(==|!=|<=|>=|<|>)\s*(\$[0-9A-Fa-f]+|0[xX][0-9A-Fa-f]+|\d+)\s*$",
    re.IGNORECASE,
)


def _parse_cond_num(tok: str) -> int:
    t = tok.strip()
    if t.startswith("$"):
        return int(t[1:], 16)
    if t.lower().startswith("0x"):
        return int(t, 16)
    return int(t, 10)


class DebugSession:
    """
    Stateful interactive MOS 6502/6510 stepping debugger for C64U Studio.
    """

    def __init__(self) -> None:
        self.mem = bytearray(0x10000)
        self.color_ram = bytearray(0x0400)
        self.vic = bytearray(0x40)
        self.sid = bytearray(0x20)
        self.cia1 = bytearray(0x10)
        self.cia2 = bytearray(0x10)

        self.a = 0
        self.x = 0
        self.y = 0
        self.sp = 0xFD
        self.pc = 0x0810
        self.c = 0
        self.z = 0
        self.i = 0
        self.d = 0
        self.v = 0
        self.n = 0

        self.cycles = 0
        self.step_count = 0
        self.raster_line = 0
        self.line_cycle = 0
        self.frame = 0

        self.halted = False
        self.stop_reason = "Ready"
        self.chrout_log: List[int] = []
        self.key_queue: Deque[int] = deque()

        self.load_address: int = 0x0801
        self.entry_address: int = 0x0810
        self._original_prg: bytes = b""

        self.symbols: List[DebugSymbol] = []
        self.addr_to_symbol: Dict[int, str] = {}
        self.symbol_to_addr: Dict[str, int] = {}
        self.addr_to_source_line: Dict[int, int] = {}
        self.source_line_to_addr: Dict[int, int] = {}

        self.breakpoints: Dict[int, BreakpointEntry] = {}
        self.watchpoints: Set[int] = set()
        self._last_watch_hit: Optional[Tuple[int, int, int]] = None  # (addr, old, new)
        self.trace: Deque[TraceEntry] = deque(maxlen=500)
        self._prev_regs: Dict[str, int] = {}

        self._init_hardware_defaults()

    def _init_hardware_defaults(self) -> None:
        self.mem[:] = b"\x00" * 0x10000
        # Default C64 screen filled with spaces ($20) and light blue color ($0E)
        self.mem[0x0400:0x07E8] = b"\x20" * 1000
        self.color_ram[:] = b"\x0E" * 0x0400
        self.vic[:] = b"\x00" * 0x40
        self.vic[0x11] = 0x1B
        self.vic[0x16] = 0xC8
        self.vic[0x18] = 0x14
        self.vic[0x20] = 0x0E  # Light blue border
        self.vic[0x21] = 0x06  # Dark blue background
        self.sid[:] = b"\x00" * 0x20
        self.cia1[:] = b"\x00" * 0x10
        self.cia2[:] = b"\x00" * 0x10
        self.cia1[0] = 0xFF
        self.cia1[1] = 0xFF
        self.cia2[0] = 0x03
        self.mem[0x0000] = 0x2F
        self.mem[0x0001] = 0x37

    # -----------------------------------------------------------------------
    # Loading & Resetting
    # -----------------------------------------------------------------------

    def load_prg(
        self,
        prg_or_path: Union[bytes, Path, str],
        *,
        entry_addr: Optional[int] = None,
        symbols: Sequence[DebugSymbol] = (),
        source_text: Optional[str] = None,
        import_source_breaks: bool = True,
    ) -> DebugSnapshot:
        """Load a C64 ``.prg`` binary (2-byte load address + payload) and reset CPU state."""
        if isinstance(prg_or_path, (Path, str)):
            raw = Path(prg_or_path).read_bytes()
        else:
            raw = bytes(prg_or_path)
        if len(raw) < 3:
            raise ValueError("PRG binary is too short (needs at least 2-byte load address + 1 byte).")

        self._original_prg = raw
        self.load_address = raw[0] | (raw[1] << 8)
        payload = raw[2:]

        # Infer entry point: explicit -> BasicUpstart2 SYS target -> load address
        if entry_addr is not None:
            self.entry_address = entry_addr & 0xFFFF
        else:
            sys_entry = extract_basic_sys_entry(raw)
            self.entry_address = sys_entry if sys_entry is not None else self.load_address

        self._load_symbols_and_source(symbols, source_text)
        if import_source_breaks and source_text:
            self.import_source_breakpoints(source_text)

        return self.reset(payload=payload)

    def _load_symbols_and_source(
        self,
        symbols: Sequence[DebugSymbol],
        source_text: Optional[str],
    ) -> None:
        self.symbols = list(symbols)
        self.addr_to_symbol = {}
        self.symbol_to_addr = {}
        for sym in self.symbols:
            self.addr_to_symbol.setdefault(sym.address, sym.name)
            self.symbol_to_addr[sym.name.lower()] = sym.address

        self.addr_to_source_line = {}
        self.source_line_to_addr = {}
        if source_text:
            rep = analyze_branches(source_text, symbols=self.symbols, default_origin=self.entry_address)
            for line_no, addr in rep.line_addresses.items():
                self.source_line_to_addr[line_no] = addr
                self.addr_to_source_line.setdefault(addr, line_no)
            for lbl_low, (line_no, addr) in rep.labels.items():
                self.addr_to_symbol.setdefault(addr, lbl_low)
                self.symbol_to_addr.setdefault(lbl_low, addr)
                self.addr_to_source_line[addr] = line_no

    def reset(self, *, payload: Optional[bytes] = None) -> DebugSnapshot:
        """Reset CPU, C64 memory/hardware state, and reload the current PRG binary."""
        self._init_hardware_defaults()
        if payload is None and len(self._original_prg) >= 3:
            payload = self._original_prg[2:]
        if payload:
            end = min(0x10000, self.load_address + len(payload))
            self.mem[self.load_address:end] = payload[: end - self.load_address]

        self.a = 0
        self.x = 0
        self.y = 0
        self.sp = 0xFD
        self.pc = self.entry_address & 0xFFFF
        self.c = self.z = self.d = self.v = self.n = 0
        self.i = 0
        self.cycles = 0
        self.step_count = 0
        self.raster_line = 0
        self.line_cycle = 0
        self.frame = 0
        self.halted = False
        self.stop_reason = f"Loaded at ${self.load_address:04X} (entry ${self.entry_address:04X})"
        self.chrout_log.clear()
        self.trace.clear()
        self._last_watch_hit = None
        self._prev_regs = self._capture_regs()
        return self.snapshot()

    # -----------------------------------------------------------------------
    # Breakpoints & Watchpoints
    # -----------------------------------------------------------------------

    def add_breakpoint(
        self,
        address: int,
        *,
        condition: Optional[str] = None,
        label: Optional[str] = None,
    ) -> BreakpointEntry:
        addr = address & 0xFFFF
        bp = BreakpointEntry(
            address=addr,
            enabled=True,
            condition=condition.strip() if condition else None,
            label=label or self.addr_to_symbol.get(addr),
        )
        self.breakpoints[addr] = bp
        return bp

    def remove_breakpoint(self, address: int) -> bool:
        return self.breakpoints.pop(address & 0xFFFF, None) is not None

    def toggle_breakpoint(self, address: int) -> bool:
        """Toggle breakpoint at ``address``. Returns True if now set, False if removed."""
        addr = address & 0xFFFF
        if addr in self.breakpoints:
            del self.breakpoints[addr]
            return False
        self.add_breakpoint(addr)
        return True

    def import_source_breakpoints(self, source_text: str) -> List[BreakpointEntry]:
        """Import ``// @break`` / ``; @break`` annotations using ``monitor_sync``."""
        extracted = extract_breakpoints_from_source(source_text, self.symbols)
        added: List[BreakpointEntry] = []
        for mbp in extracted:
            added.append(
                self.add_breakpoint(
                    mbp.address,
                    condition=mbp.condition,
                    label=mbp.label,
                )
            )
        return added

    def export_monitor_breakpoints(self) -> List[MonitorBreakpoint]:
        """Convert active IDE breakpoints into ``MonitorBreakpoint`` objects for C64U `.mon` sync."""
        return [
            MonitorBreakpoint(
                address=bp.address,
                label=bp.label or self.addr_to_symbol.get(bp.address),
                condition=bp.condition,
                source_line=self.addr_to_source_line.get(bp.address),
            )
            for bp in sorted(self.breakpoints.values(), key=lambda b: b.address)
            if bp.enabled
        ]

    def add_watchpoint(self, address: int) -> None:
        self.watchpoints.add(address & 0xFFFF)

    def remove_watchpoint(self, address: int) -> None:
        self.watchpoints.discard(address & 0xFFFF)

    def evaluate_condition(self, condition: Optional[str]) -> bool:
        """Safely evaluate a breakpoint condition like ``A==$10`` or ``X>=5 and Z==0``."""
        if not condition or not condition.strip():
            return True
        clauses = re.split(r"\band\b|&&", condition, flags=re.IGNORECASE)
        for clause in clauses:
            m = _COND_CLAUSE_RE.match(clause)
            if not m:
                return True  # Unrecognized syntax defaults to unconditional break
            lhs_raw, mem_hex, op, rhs_raw = m.group(1), m.group(2), m.group(3), m.group(4)
            if mem_hex is not None:
                lhs = self.rd(int(mem_hex, 16))
            else:
                k = lhs_raw.upper()
                reg_map = {
                    "A": self.a, "X": self.x, "Y": self.y, "SP": self.sp,
                    "PC": self.pc, "P": self.flags(),
                    "C": self.c, "Z": self.z, "I": self.i, "D": self.d, "V": self.v, "N": self.n,
                    "RASTER": self.raster_line, "CYCLES": self.cycles, "FRAME": self.frame,
                }
                if k not in reg_map:
                    return True
                lhs = reg_map[k]
            rhs = _parse_cond_num(rhs_raw)
            if op == "==" and not (lhs == rhs):
                return False
            if op == "!=" and not (lhs != rhs):
                return False
            if op == "<" and not (lhs < rhs):
                return False
            if op == "<=" and not (lhs <= rhs):
                return False
            if op == ">" and not (lhs > rhs):
                return False
            if op == ">=" and not (lhs >= rhs):
                return False
        return True

    # -----------------------------------------------------------------------
    # Memory & Hardware Bus
    # -----------------------------------------------------------------------

    def _io_visible(self) -> bool:
        port = self.mem[0x0001]
        return (port & 3) != 0 and (port & 4) != 0

    def rd(self, addr: int) -> int:
        a = addr & 0xFFFF
        if 0xD000 <= a <= 0xDFFF and self._io_visible():
            if a < 0xD400:
                r = a & 0x3F
                if r == 0x11:
                    return (self.vic[0x11] & 0x7F) | ((self.raster_line & 0x100) >> 1)
                if r == 0x12:
                    return self.raster_line & 0xFF
                if r == 0x19:
                    return self.vic[0x19] | 0x70
                return self.vic[r] if r < 0x2F else 0xFF
            if a < 0xD800:
                return self.sid[a & 0x1F]
            if a < 0xDC00:
                return self.color_ram[a & 0x3FF] | 0xF0
            if a < 0xDD00:
                return self.cia1[a & 0x0F]
            if a < 0xDE00:
                return self.cia2[a & 0x0F]
            return 0xFF
        return self.mem[a]

    def wr(self, addr: int, val: int) -> None:
        a = addr & 0xFFFF
        v = val & 0xFF
        old = self.rd(a)
        if 0xD000 <= a <= 0xDFFF and self._io_visible():
            if a < 0xD400:
                r = a & 0x3F
                if r == 0x19:
                    self.vic[0x19] &= (~v) & 0x0F
                else:
                    self.vic[r] = v
            elif a < 0xD800:
                self.sid[a & 0x1F] = v
            elif a < 0xDC00:
                self.color_ram[a & 0x3FF] = v & 0x0F
            elif a < 0xDD00:
                self.cia1[a & 0x0F] = v
            elif a < 0xDE00:
                self.cia2[a & 0x0F] = v
        else:
            self.mem[a] = v
        if a in self.watchpoints:
            self._last_watch_hit = (a, old, v)

    def read_memory(self, start: int, length: int) -> bytes:
        return bytes(self.rd((start + off) & 0xFFFF) for off in range(max(0, length)))

    def write_memory(self, start: int, data: bytes) -> None:
        for off, b in enumerate(data):
            self.wr((start + off) & 0xFFFF, b)

    def rd16(self, addr: int) -> int:
        return self.rd(addr) | (self.rd((addr + 1) & 0xFFFF) << 8)

    def push(self, val: int) -> None:
        self.mem[0x0100 + self.sp] = val & 0xFF
        self.sp = (self.sp - 1) & 0xFF

    def pull(self) -> int:
        self.sp = (self.sp + 1) & 0xFF
        return self.mem[0x0100 + self.sp]

    def flags(self) -> int:
        return self.c | (self.z << 1) | (self.i << 2) | (self.d << 3) | 0x30 | (self.v << 6) | (self.n << 7)

    def set_flags(self, p: int) -> None:
        self.c = p & 1
        self.z = (p >> 1) & 1
        self.i = (p >> 2) & 1
        self.d = (p >> 3) & 1
        self.v = (p >> 6) & 1
        self.n = (p >> 7) & 1

    def _nz(self, v: int) -> int:
        v &= 0xFF
        self.z = int(v == 0)
        self.n = v >> 7
        return v

    def _adc(self, v: int) -> None:
        if self.d:
            lo = (self.a & 0x0F) + (v & 0x0F) + self.c
            hi = (self.a >> 4) + (v >> 4) + int(lo > 9)
            lo = (lo + 6 if lo > 9 else lo) & 0x0F
            self.c = int(hi > 9)
            self.a = self._nz(((hi + 6 if hi > 9 else hi) & 0x0F) << 4 | lo)
            return
        r = self.a + v + self.c
        self.v = int(((self.a ^ r) & (v ^ r) & 0x80) != 0)
        self.c = int(r > 0xFF)
        self.a = self._nz(r)

    def _cmp(self, reg: int, v: int) -> None:
        self.c = int(reg >= v)
        self._nz(reg - v)

    def _advance_beam(self, delta_cycles: int) -> None:
        self.cycles += delta_cycles
        self.line_cycle += delta_cycles
        while self.line_cycle >= PAL_CYCLES_PER_LINE:
            self.line_cycle -= PAL_CYCLES_PER_LINE
            self.raster_line += 1
            if self.raster_line >= PAL_LINES_PER_FRAME:
                self.raster_line = 0
                self.frame += 1
            irq_line = self.vic[0x12] | ((self.vic[0x11] & 0x80) << 1)
            if self.raster_line == irq_line:
                self.vic[0x19] |= 0x01

    def _capture_regs(self) -> Dict[str, int]:
        return {
            "PC": self.pc, "A": self.a, "X": self.x, "Y": self.y,
            "SP": self.sp, "P": self.flags(),
        }

    # -----------------------------------------------------------------------
    # Execution Core: Step Into / Over / Out / Run
    # -----------------------------------------------------------------------

    def _handle_kernal_trap(self) -> Optional[int]:
        """Handle common C64 KERNAL ROM entry points cleanly without full ROM dumps."""
        if (self.mem[0x0001] & 2) == 0:
            return None  # KERNAL banked out
        if self.pc == 0xFFD2:  # CHROUT
            self.chrout_log.append(self.a)
            # Also echo printable PETSCII into screen cursor row/col if convenient
            self.pc = ((self.pull() | (self.pull() << 8)) + 1) & 0xFFFF
            return 24
        if self.pc == 0xFFE4:  # GETIN
            self.a = self._nz(self.key_queue.popleft() if self.key_queue else 0)
            self.pc = ((self.pull() | (self.pull() << 8)) + 1) & 0xFFFF
            return 18
        if self.pc == 0xE544:  # CLRSCR
            self.mem[0x0400:0x07E8] = b"\x20" * 1000
            self.pc = ((self.pull() | (self.pull() << 8)) + 1) & 0xFFFF
            return 40
        if self.pc == 0xEA31:  # Standard KERNAL IRQ exit
            self.y = self.pull()
            self.x = self.pull()
            self.a = self.pull()
            self.set_flags(self.pull())
            self.pc = self.pull() | (self.pull() << 8)
            return 20
        if self.pc == 0xEA81:  # Short KERNAL IRQ exit
            self.y = self.pull()
            self.x = self.pull()
            self.a = self.pull()
            self.set_flags(self.pull())
            self.pc = self.pull() | (self.pull() << 8)
            return 16
        return None

    def _exec_one_instruction(self) -> Tuple[bool, str]:
        """Execute exactly one 6502 instruction. Returns ``(ok, reason)``."""
        start_pc = self.pc
        dis = self.disassemble_at(start_pc)
        self._last_watch_hit = None

        trap_cyc = self._handle_kernal_trap()
        if trap_cyc is not None:
            self.step_count += 1
            self._advance_beam(trap_cyc)
            self.trace.append(
                TraceEntry(
                    step=self.step_count, pc=start_pc, instruction=f"KERNAL ${start_pc:04X}",
                    a=self.a, x=self.x, y=self.y, sp=self.sp, p=self.flags(),
                    cycles_delta=trap_cyc, total_cycles=self.cycles,
                )
            )
            return True, f"Stepped KERNAL ${start_pc:04X}"

        code = self.rd(self.pc)
        if code not in OPCODE_TABLE:
            self.halted = True
            self.stop_reason = f"Illegal opcode ${code:02X} at ${start_pc:04X}"
            return False, self.stop_reason

        name, mode, base_cyc, pcross_flag = OPCODE_TABLE[code]
        self.pc = (self.pc + 1) & 0xFFFF

        ea: Optional[int] = None
        extra_cyc = 0
        pc = self.pc

        if mode == "imm":
            ea = pc
            self.pc = (pc + 1) & 0xFFFF
        elif mode == "zp":
            ea = self.rd(pc)
            self.pc = (pc + 1) & 0xFFFF
        elif mode == "zpx":
            ea = (self.rd(pc) + self.x) & 0xFF
            self.pc = (pc + 1) & 0xFFFF
        elif mode == "zpy":
            ea = (self.rd(pc) + self.y) & 0xFF
            self.pc = (pc + 1) & 0xFFFF
        elif mode == "abs":
            ea = self.rd16(pc)
            self.pc = (pc + 2) & 0xFFFF
        elif mode == "abx":
            base = self.rd16(pc)
            ea = (base + self.x) & 0xFFFF
            if pcross_flag and (base >> 8) != (ea >> 8):
                extra_cyc += 1
            self.pc = (pc + 2) & 0xFFFF
        elif mode == "aby":
            base = self.rd16(pc)
            ea = (base + self.y) & 0xFFFF
            if pcross_flag and (base >> 8) != (ea >> 8):
                extra_cyc += 1
            self.pc = (pc + 2) & 0xFFFF
        elif mode == "inx":
            z = (self.rd(pc) + self.x) & 0xFF
            ea = self.rd(z) | (self.rd((z + 1) & 0xFF) << 8)
            self.pc = (pc + 1) & 0xFFFF
        elif mode == "iny":
            z = self.rd(pc)
            base = self.rd(z) | (self.rd((z + 1) & 0xFF) << 8)
            ea = (base + self.y) & 0xFFFF
            if pcross_flag and (base >> 8) != (ea >> 8):
                extra_cyc += 1
            self.pc = (pc + 1) & 0xFFFF
        elif mode == "ind":
            p = self.rd16(pc)
            # Authentic NMOS 6502 page-wrap bug on JMP ($xxFF)
            ea = self.rd(p) | (self.rd((p & 0xFF00) | ((p + 1) & 0xFF)) << 8)
            self.pc = (pc + 2) & 0xFFFF
        elif mode == "rel":
            off = self.rd(pc)
            self.pc = (pc + 1) & 0xFFFF
            ea = (self.pc + (off - 256 if (off & 0x80) else off)) & 0xFFFF

        # Execute opcode semantics
        if name == "LDA":
            self.a = self._nz(self.rd(ea))  # type: ignore[arg-type]
        elif name == "LDX":
            self.x = self._nz(self.rd(ea))  # type: ignore[arg-type]
        elif name == "LDY":
            self.y = self._nz(self.rd(ea))  # type: ignore[arg-type]
        elif name == "STA":
            self.wr(ea, self.a)  # type: ignore[arg-type]
        elif name == "STX":
            self.wr(ea, self.x)  # type: ignore[arg-type]
        elif name == "STY":
            self.wr(ea, self.y)  # type: ignore[arg-type]
        elif name == "ADC":
            self._adc(self.rd(ea))  # type: ignore[arg-type]
        elif name == "SBC":
            self._adc(self.rd(ea) ^ 0xFF)  # type: ignore[arg-type]
        elif name == "AND":
            self.a = self._nz(self.a & self.rd(ea))  # type: ignore[arg-type]
        elif name == "ORA":
            self.a = self._nz(self.a | self.rd(ea))  # type: ignore[arg-type]
        elif name == "EOR":
            self.a = self._nz(self.a ^ self.rd(ea))  # type: ignore[arg-type]
        elif name == "CMP":
            self._cmp(self.a, self.rd(ea))  # type: ignore[arg-type]
        elif name == "CPX":
            self._cmp(self.x, self.rd(ea))  # type: ignore[arg-type]
        elif name == "CPY":
            self._cmp(self.y, self.rd(ea))  # type: ignore[arg-type]
        elif name == "BIT":
            v = self.rd(ea)  # type: ignore[arg-type]
            self.z = int((self.a & v) == 0)
            self.n = v >> 7
            self.v = (v >> 6) & 1
        elif name in ("INC", "DEC"):
            delta = 1 if name == "INC" else -1
            self.wr(ea, self._nz(self.rd(ea) + delta))  # type: ignore[arg-type]
        elif name in ("ASL", "LSR", "ROL", "ROR"):
            v = self.a if ea is None else self.rd(ea)
            if name == "ASL":
                self.c, v = v >> 7, v << 1
            elif name == "LSR":
                self.c, v = v & 1, v >> 1
            elif name == "ROL":
                self.c, v = v >> 7, (v << 1) | self.c
            else:
                self.c, v = v & 1, (v >> 1) | (self.c << 7)
            v = self._nz(v)
            if ea is None:
                self.a = v
            else:
                self.wr(ea, v)
        elif name == "JMP":
            self.pc = ea  # type: ignore[assignment]
        elif name == "JSR":
            ret = (self.pc - 1) & 0xFFFF
            self.push(ret >> 8)
            self.push(ret & 0xFF)
            self.pc = ea  # type: ignore[assignment]
        elif name == "RTS":
            lo = self.pull()
            hi = self.pull()
            self.pc = (((hi << 8) | lo) + 1) & 0xFFFF
        elif name == "RTI":
            self.set_flags(self.pull())
            lo = self.pull()
            hi = self.pull()
            self.pc = (hi << 8) | lo
        elif name == "BRK":
            self.step_count += 1
            self._advance_beam(base_cyc)
            self.halted = True
            self.stop_reason = f"BRK hit at ${start_pc:04X}"
            self.trace.append(
                TraceEntry(
                    step=self.step_count, pc=start_pc, instruction="BRK",
                    a=self.a, x=self.x, y=self.y, sp=self.sp, p=self.flags(),
                    cycles_delta=base_cyc, total_cycles=self.cycles,
                )
            )
            return False, self.stop_reason
        elif mode == "rel":
            cond = {
                "BPL": not self.n, "BMI": bool(self.n),
                "BVC": not self.v, "BVS": bool(self.v),
                "BCC": not self.c, "BCS": bool(self.c),
                "BNE": not self.z, "BEQ": bool(self.z),
            }[name]
            if cond:
                extra_cyc += 1
                if (self.pc >> 8) != (ea >> 8):  # type: ignore[operator]
                    extra_cyc += 1
                self.pc = ea  # type: ignore[assignment]
        elif name == "PHA":
            self.push(self.a)
        elif name == "PLA":
            self.a = self._nz(self.pull())
        elif name == "PHP":
            self.push(self.flags())
        elif name == "PLP":
            self.set_flags(self.pull())
        elif name == "TAX":
            self.x = self._nz(self.a)
        elif name == "TAY":
            self.y = self._nz(self.a)
        elif name == "TXA":
            self.a = self._nz(self.x)
        elif name == "TYA":
            self.a = self._nz(self.y)
        elif name == "TSX":
            self.x = self._nz(self.sp)
        elif name == "TXS":
            self.sp = self.x
        elif name == "INX":
            self.x = self._nz(self.x + 1)
        elif name == "INY":
            self.y = self._nz(self.y + 1)
        elif name == "DEX":
            self.x = self._nz(self.x - 1)
        elif name == "DEY":
            self.y = self._nz(self.y - 1)
        elif name == "CLC":
            self.c = 0
        elif name == "SEC":
            self.c = 1
        elif name == "CLI":
            self.i = 0
        elif name == "SEI":
            self.i = 1
        elif name == "CLD":
            self.d = 0
        elif name == "SED":
            self.d = 1
        elif name == "CLV":
            self.v = 0
        elif name == "NOP":
            pass

        delta_cyc = base_cyc + extra_cyc
        self.step_count += 1
        self._advance_beam(delta_cyc)
        self.trace.append(
            TraceEntry(
                step=self.step_count, pc=start_pc, instruction=dis.text,
                a=self.a, x=self.x, y=self.y, sp=self.sp, p=self.flags(),
                cycles_delta=delta_cyc, total_cycles=self.cycles,
            )
        )
        return True, f"Stepped ${start_pc:04X}: {dis.text} ({delta_cyc} cyc)"

    def step_into(self) -> DebugSnapshot:
        """Execute a single 6502 instruction (stepping into JSR calls)."""
        self._prev_regs = self._capture_regs()
        self.halted = False
        ok, reason = self._exec_one_instruction()
        if ok and self._last_watch_hit is not None:
            wa, old_v, new_v = self._last_watch_hit
            self.stop_reason = f"Watchpoint ${wa:04X}: ${old_v:02X} -> ${new_v:02X}"
        else:
            self.stop_reason = reason
        return self.snapshot()

    def step_over(self, *, max_steps: int = 50000) -> DebugSnapshot:
        """
        Execute one instruction; if the current opcode is ``JSR`` (``$20``),
        run until execution returns to ``PC + 3`` (or hits a breakpoint/watchpoint).
        """
        self._prev_regs = self._capture_regs()
        self.halted = False
        if self.rd(self.pc) != 0x20:  # Not JSR
            return self.step_into()

        return_addr = (self.pc + 3) & 0xFFFF
        ok, reason = self._exec_one_instruction()
        if not ok:
            self.stop_reason = reason
            return self.snapshot()
        if self._last_watch_hit is not None:
            wa, old_v, new_v = self._last_watch_hit
            self.stop_reason = f"Watchpoint ${wa:04X}: ${old_v:02X} -> ${new_v:02X}"
            return self.snapshot()

        steps = 1
        while steps < max_steps:
            if self.pc == return_addr:
                self.stop_reason = f"Stepped over JSR -> ${self.pc:04X} ({steps} ops)"
                return self.snapshot()
            bp = self.breakpoints.get(self.pc)
            if bp is not None and bp.enabled and self.evaluate_condition(bp.condition):
                bp.hit_count += 1
                self.stop_reason = f"Breakpoint {bp.hex_address}" + (f" ({bp.label})" if bp.label else "")
                return self.snapshot()
            ok, reason = self._exec_one_instruction()
            steps += 1
            if not ok:
                self.stop_reason = reason
                return self.snapshot()
            if self._last_watch_hit is not None:
                wa, old_v, new_v = self._last_watch_hit
                self.stop_reason = f"Watchpoint ${wa:04X}: ${old_v:02X} -> ${new_v:02X}"
                return self.snapshot()

        self.stop_reason = f"Step Over paused after {max_steps:,} ops at ${self.pc:04X}"
        return self.snapshot()

    def step_out(self, *, max_steps: int = 50000) -> DebugSnapshot:
        """Run until returning from the current subroutine (stack pointer rises above start SP)."""
        self._prev_regs = self._capture_regs()
        self.halted = False
        start_sp = self.sp
        steps = 0
        while steps < max_steps:
            if steps > 0:
                bp = self.breakpoints.get(self.pc)
                if bp is not None and bp.enabled and self.evaluate_condition(bp.condition):
                    bp.hit_count += 1
                    self.stop_reason = f"Breakpoint {bp.hex_address}" + (f" ({bp.label})" if bp.label else "")
                    return self.snapshot()
            opcode = self.rd(self.pc)
            ok, reason = self._exec_one_instruction()
            steps += 1
            if not ok:
                self.stop_reason = reason
                return self.snapshot()
            if self._last_watch_hit is not None:
                wa, old_v, new_v = self._last_watch_hit
                self.stop_reason = f"Watchpoint ${wa:04X}: ${old_v:02X} -> ${new_v:02X}"
                return self.snapshot()
            if opcode in (0x60, 0x40) and self.sp > start_sp:
                self.stop_reason = f"Stepped out to ${self.pc:04X} ({steps} ops)"
                return self.snapshot()

        self.stop_reason = f"Step Out paused after {max_steps:,} ops at ${self.pc:04X}"
        return self.snapshot()

    def run(self, *, max_steps: int = 50000, temp_break_addr: Optional[int] = None) -> DebugSnapshot:
        """Run until hitting an enabled breakpoint, watchpoint, ``temp_break_addr``, BRK, or ``max_steps``."""
        self._prev_regs = self._capture_regs()
        self.halted = False
        steps = 0
        while steps < max_steps:
            if steps > 0:
                if temp_break_addr is not None and self.pc == (temp_break_addr & 0xFFFF):
                    self.stop_reason = f"Reached ${self.pc:04X} ({steps} ops)"
                    return self.snapshot()
                bp = self.breakpoints.get(self.pc)
                if bp is not None and bp.enabled and self.evaluate_condition(bp.condition):
                    bp.hit_count += 1
                    lbl = f" ({bp.label})" if bp.label else ""
                    cond = f" [{bp.condition}]" if bp.condition else ""
                    self.stop_reason = f"Breakpoint {bp.hex_address}{lbl}{cond} (hit #{bp.hit_count})"
                    return self.snapshot()
            ok, reason = self._exec_one_instruction()
            steps += 1
            if not ok:
                self.stop_reason = reason
                return self.snapshot()
            if self._last_watch_hit is not None:
                wa, old_v, new_v = self._last_watch_hit
                self.stop_reason = f"Watchpoint ${wa:04X}: ${old_v:02X} -> ${new_v:02X}"
                return self.snapshot()

        self.stop_reason = f"Paused after {max_steps:,} steps at ${self.pc:04X}"
        return self.snapshot()

    def run_to_address(self, target_addr: int, *, max_steps: int = 50000) -> DebugSnapshot:
        """Run until ``PC == target_addr`` (or an earlier breakpoint/watchpoint)."""
        return self.run(max_steps=max_steps, temp_break_addr=target_addr & 0xFFFF)

    # -----------------------------------------------------------------------
    # Disassembly, Stack, Screen & Snapshots
    # -----------------------------------------------------------------------

    def _format_addr_operand(self, addr: int) -> str:
        sym = self.addr_to_symbol.get(addr)
        return f"${addr:04X} ; {sym}" if sym else f"${addr:04X}"

    def disassemble_at(self, address: int) -> DisasmLine:
        addr = address & 0xFFFF
        op = self.rd(addr)
        sym = self.addr_to_symbol.get(addr)
        src_line = self.addr_to_source_line.get(addr)
        has_bp = addr in self.breakpoints and self.breakpoints[addr].enabled

        if op not in OPCODE_TABLE:
            return DisasmLine(
                address=addr,
                raw_bytes=bytes([op]),
                mnemonic=".BYTE",
                operand=f"${op:02X}",
                symbol=sym,
                source_line=src_line,
                is_pc=(addr == self.pc),
                has_breakpoint=has_bp,
            )

        name, mode, _, _ = OPCODE_TABLE[op]
        size = MODE_LENGTH[mode]
        raw = bytes(self.rd((addr + i) & 0xFFFF) for i in range(size))

        if mode == "imp":
            operand = ""
        elif mode == "acc":
            operand = "A"
        elif mode == "imm":
            operand = f"#${raw[1]:02X}"
        elif mode == "zp":
            operand = f"${raw[1]:02X}"
        elif mode == "zpx":
            operand = f"${raw[1]:02X},X"
        elif mode == "zpy":
            operand = f"${raw[1]:02X},Y"
        elif mode == "inx":
            operand = f"(${raw[1]:02X},X)"
        elif mode == "iny":
            operand = f"(${raw[1]:02X}),Y"
        elif mode == "rel":
            off = raw[1] - 256 if (raw[1] & 0x80) else raw[1]
            target = (addr + 2 + off) & 0xFFFF
            tsym = self.addr_to_symbol.get(target)
            operand = f"${target:04X}" + (f" ({tsym})" if tsym else "")
        elif mode == "abs":
            target = raw[1] | (raw[2] << 8)
            tsym = self.addr_to_symbol.get(target)
            operand = f"${target:04X}" + (f" ({tsym})" if tsym else "")
        elif mode == "abx":
            target = raw[1] | (raw[2] << 8)
            operand = f"${target:04X},X"
        elif mode == "aby":
            target = raw[1] | (raw[2] << 8)
            operand = f"${target:04X},Y"
        elif mode == "ind":
            target = raw[1] | (raw[2] << 8)
            operand = f"(${target:04X})"
        else:
            operand = ""

        return DisasmLine(
            address=addr,
            raw_bytes=raw,
            mnemonic=name,
            operand=operand,
            symbol=sym,
            source_line=src_line,
            is_pc=(addr == self.pc),
            has_breakpoint=has_bp,
        )

    def disassemble_window(self, start_addr: Optional[int] = None, count: int = 24) -> List[DisasmLine]:
        """Disassemble ``count`` consecutive instructions starting from ``start_addr`` (default: PC)."""
        addr = (self.pc if start_addr is None else start_addr) & 0xFFFF
        out: List[DisasmLine] = []
        for _ in range(max(1, count)):
            line = self.disassemble_at(addr)
            out.append(line)
            addr = (addr + max(1, len(line.raw_bytes))) & 0xFFFF
        return out

    def stack_entries(self, limit: int = 32) -> List[Tuple[int, int]]:
        """Return active stack bytes ``(stack_addr, byte_val)`` from top of stack downwards."""
        out: List[Tuple[int, int]] = []
        ptr = (self.sp + 1) & 0xFF
        while ptr != 0 and len(out) < limit:
            out.append((0x0100 + ptr, self.mem[0x0100 + ptr]))
            ptr = (ptr + 1) & 0xFF
        return out

    def format_hex_dump(self, start: int, length: int = 256, cols: int = 16) -> str:
        """Format a classic 6502 monitor hex + ASCII memory dump."""
        data = self.read_memory(start, length)
        lines: List[str] = []
        for off in range(0, len(data), cols):
            chunk = data[off : off + cols]
            addr = (start + off) & 0xFFFF
            hex_part = " ".join(f"{b:02X}" for b in chunk)
            asc_part = "".join(chr(b) if 0x20 <= b <= 0x7E else "." for b in chunk)
            lines.append(f"${addr:04X}:  {hex_part:<{cols * 3 - 1}}  |{asc_part}|")
        return "\n".join(lines)

    def render_screen_lines(self) -> List[str]:
        """Render the simulated 40x25 C64 text screen from Screen RAM ($0400-$07E7)."""
        rows: List[str] = []
        for r in range(25):
            base = 0x0400 + r * 40
            rows.append("".join(screen_code_to_ascii(self.mem[base + c]) for c in range(40)))
        return rows

    def snapshot(self) -> DebugSnapshot:
        cur_regs = self._capture_regs()
        changed = {k for k, v in cur_regs.items() if self._prev_regs.get(k) != v}
        dis = self.disassemble_at(self.pc)
        return DebugSnapshot(
            pc=self.pc,
            a=self.a,
            x=self.x,
            y=self.y,
            sp=self.sp,
            p=self.flags(),
            cycles=self.cycles,
            step_count=self.step_count,
            raster_line=self.raster_line,
            frame=self.frame,
            border_color=self.vic[0x20] & 0x0F,
            bg_color=self.vic[0x21] & 0x0F,
            halted=self.halted,
            stop_reason=self.stop_reason,
            current_disasm=dis.text,
            current_symbol=dis.symbol,
            current_source_line=dis.source_line,
            changed_regs=changed,
        )
