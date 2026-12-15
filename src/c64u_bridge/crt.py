"""
Commodore 64 Cartridge (.CRT) Image Builder & Parser (stdlib `struct` + `pathlib`)

Writes CCS64 / VICE / Commodore 64 Ultimate (Firmware 1.2.1, up to 4 MB ROM)
compatible `.crt` cartridge images using only Python's standard library.

Cartridge types & capacities:
- EasyFlash (Type 32, default for PRG wrapping): 1 MB standard (64 x 16 KB banks),
  self-extracting 6502 Ultimax bootloader that copies PRG to C64 RAM and disables
  the cartridge ($DE02 = $04).
- Magic Desk (Type 19): simple $DE00 8 KB bank-switched ROM (up to 1 MB / 128 banks).
- GMod2 (Type 60): 512 KB flash + EEPROM.
- GMod3 (Type 62): multi-megabyte 8 KB bank-switched flash reaching the full 4 MB
  cartridge window on C64 Ultimate Firmware 1.2.1 (up to 512 x 8 KB banks).
- Ocean Type 1 (Type 5): up to 512 KB (256K/512K fixed in Firmware 1.2.1).
- Protovision Megabyter (Type 86, 1 MB) & TwoMegabyter (Type 88, 2 MB).
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union


# Official CCS64 / VICE / Ultimate 3.15 CRT binary constants
CRT_SIGNATURE = b"C64 CARTRIDGE   "
CRT_HEADER_LEN = 0x40  # 64 bytes
CRT_VERSION_1_0 = 0x0100
CHIP_SIGNATURE = b"CHIP"
CHIP_HEADER_LEN = 0x10  # 16 bytes

# Cartridge Hardware Types
CRT_TYPE_NORMAL = 0
CRT_TYPE_OCEAN = 5
CRT_TYPE_MAGIC_DESK = 19
CRT_TYPE_EASYFLASH = 32
CRT_TYPE_GMOD2 = 60
CRT_TYPE_GMOD3 = 62
CRT_TYPE_MEGABYTER = 86
CRT_TYPE_TWOMEGABYTER = 88

CRT_TYPE_NAMES: Dict[int, str] = {
    CRT_TYPE_NORMAL: "Normal cartridge",
    CRT_TYPE_OCEAN: "Ocean type 1",
    CRT_TYPE_MAGIC_DESK: "Magic Desk",
    CRT_TYPE_EASYFLASH: "EasyFlash",
    CRT_TYPE_GMOD2: "GMod2",
    CRT_TYPE_GMOD3: "GMod3",
    CRT_TYPE_MEGABYTER: "Protovision Megabyter",
    CRT_TYPE_TWOMEGABYTER: "Protovision TwoMegabyter",
}

# Maximum ROM capacity in bytes per hardware type (C64 Ultimate 1.2.1 supports up to 4 MB)
CRT_TYPE_MAX_BYTES: Dict[int, int] = {
    CRT_TYPE_NORMAL: 16 * 1024,
    CRT_TYPE_OCEAN: 512 * 1024,
    CRT_TYPE_MAGIC_DESK: 1024 * 1024,
    CRT_TYPE_EASYFLASH: 4 * 1024 * 1024,  # 1 MB standard; 4 MB extended ROM area in FW 1.2.1
    CRT_TYPE_GMOD2: 512 * 1024,
    CRT_TYPE_GMOD3: 4 * 1024 * 1024,      # 8 KB banks up to 4 MB (512 banks) on C64U 1.2.1
    CRT_TYPE_MEGABYTER: 1024 * 1024,
    CRT_TYPE_TWOMEGABYTER: 2 * 1024 * 1024,
}

# CHIP Types
CHIP_TYPE_ROM = 0
CHIP_TYPE_RAM = 1
CHIP_TYPE_FLASH = 2

# Bank / capacity limits (C64 Ultimate Firmware 1.2.1 supports up to 4 MB cartridge ROM)
BANK_HALF_SIZE = 0x2000  # 8 KB (ROML or ROMH)
BANK_FULL_SIZE = 0x4000  # 16 KB (ROML + ROMH)
STOCK_64K_BANKS = 4      # 4 x 16 KB = 64 KB stock EasyFlash image (e.g. Mappy C64)
MAX_CARTRIDGE_BYTES = 4 * 1024 * 1024  # 4 MB
MAX_BANKS_16K_4MB = MAX_CARTRIDGE_BYTES // BANK_FULL_SIZE  # 256 x 16 KB banks
MAX_BANKS_8K_4MB = MAX_CARTRIDGE_BYTES // BANK_HALF_SIZE   # 512 x 8 KB banks
MAX_BANKS_4MB = MAX_BANKS_16K_4MB

_CRT_HEADER_STRUCT = struct.Struct(">16sIHHBB6s32s")
_CHIP_HEADER_STRUCT = struct.Struct(">4sIHHHH")


@dataclass(frozen=True)
class CRTHeader:
    signature: bytes
    header_length: int
    version: int
    hw_type: int
    exrom: int
    game: int
    subtype: int
    name: str

    @property
    def hw_type_name(self) -> str:
        return CRT_TYPE_NAMES.get(self.hw_type, f"Type {self.hw_type}")


@dataclass(frozen=True)
class CRTChip:
    chip_type: int
    bank: int
    load_address: int
    data: bytes

    @property
    def size(self) -> int:
        return len(self.data)


@dataclass(frozen=True)
class CRTImage:
    header: CRTHeader
    chips: Tuple[CRTChip, ...]

    @property
    def total_rom_bytes(self) -> int:
        return sum(chip.size for chip in self.chips)

    @property
    def bank_count(self) -> int:
        if not self.chips:
            return 0
        return max(chip.bank for chip in self.chips) + 1


# ---------------------------------------------------------------------------
# Mini 6502 Assembler for the EasyFlash Ultimax Bootloader
# ---------------------------------------------------------------------------

class _MiniAsm:
    """Tiny symbolic 6502 emitter so bootloader branch/jump offsets are always exact."""

    def __init__(self, origin: int):
        self.origin = origin
        self.buf = bytearray()
        self.labels: Dict[str, int] = {}
        self.fixups: List[Tuple[int, str, str]] = []  # (offset, label, kind: 'rel'|'abs')

    @property
    def pc(self) -> int:
        return self.origin + len(self.buf)

    def label(self, name: str) -> None:
        self.labels[name] = self.pc

    def emit(self, *b: int) -> None:
        self.buf.extend(x & 0xFF for x in b)

    def abs_op(self, opcode: int, label: str) -> None:
        self.buf.append(opcode & 0xFF)
        self.fixups.append((len(self.buf), label, "abs"))
        self.buf.extend((0, 0))

    def rel_op(self, opcode: int, label: str) -> None:
        self.buf.append(opcode & 0xFF)
        self.fixups.append((len(self.buf), label, "rel"))
        self.buf.append(0)

    def finish(self) -> bytes:
        for off, name, kind in self.fixups:
            target = self.labels[name]
            if kind == "abs":
                self.buf[off] = target & 0xFF
                self.buf[off + 1] = (target >> 8) & 0xFF
            elif kind == "rel":
                pc_after = self.origin + off + 1
                delta = target - pc_after
                if not (-128 <= delta <= 127):
                    raise ValueError(f"6502 branch to {name} out of range ({delta})")
                self.buf[off] = delta & 0xFF
        return bytes(self.buf)


def extract_basic_sys_entry(prg_data: bytes) -> Optional[int]:
    """Return the SYS start address if the PRG begins with a BASIC stub (e.g. `10 SYS 2064`)."""
    if len(prg_data) < 6:
        return None
    load_addr = prg_data[0] | (prg_data[1] << 8)
    if load_addr != 0x0801:
        return None
    match = re.match(rb".{4}\x9e\s*(\d+)", prg_data[2:42], re.S)
    return int(match.group(1)) if match else None


def build_easyflash_ram_loader(
    load_addr: int,
    payload_len: int,
    entry_addr: Optional[int],
    *,
    start_bank: int = 1,
    ram_origin: int = 0x0140,
) -> bytes:
    """
    Build the 6502 RAM trampoline copied to `$0140` during EasyFlash Ultimax boot.

    1. Disables the EasyFlash cart (`$DE02 = $04`) and runs standard KERNAL/BASIC init.
    2. Re-enables EasyFlash 16K mode (`$DE02 = $87`) and copies `payload_len` bytes
       sequentially from banks `start_bank..N` (`$8000-$BFFF` via `$DE00`) to `load_addr`.
    3. Disables the EasyFlash cart again (`$DE02 = $04`), updates BASIC end pointers
       (`$2D/$2E`, `$2F/$30`, `$31/$32`), re-enables IRQs, and jumps to `entry_addr`
       (or executes BASIC `CLR` + `RUN` if `entry_addr` is None).
    """
    end_addr = (load_addr + payload_len) & 0xFFFF
    a = _MiniAsm(ram_origin)

    # 1. Disable cartridge so KERNAL & BASIC ROMs are cleanly visible during cold init
    a.emit(0xA9, 0x04)              # LDA #$04 (M=1, EXROM=0, GAME=0 -> cart off)
    a.emit(0x8D, 0x02, 0xDE)        # STA $DE02
    a.emit(0x20, 0x84, 0xFF)        # JSR $FF84 (IOINIT)
    a.emit(0x20, 0x87, 0xFF)        # JSR $FF87 (RAMTAS - clears $0002-$0101, $0200-$03FF; $0140 safe!)
    a.emit(0x20, 0x8A, 0xFF)        # JSR $FF8A (RESTOR)
    a.emit(0x20, 0x81, 0xFF)        # JSR $FF81 (CINT)
    a.emit(0x20, 0x53, 0xE4)        # JSR $E453 (init BASIC vectors)
    a.emit(0x20, 0xBF, 0xE3)        # JSR $E3BF (init BASIC RAM)
    a.emit(0x78)                    # SEI

    # 2. Switch EasyFlash into 16K mode (LED on, ROML=$8000, ROMH=$A000) & set start bank
    a.emit(0xA9, 0x87)              # LDA #$87 (LED=1, M=1, EXROM=1, GAME=1)
    a.emit(0x8D, 0x02, 0xDE)        # STA $DE02
    a.emit(0xA9, start_bank & 0xFF) # LDA #start_bank
    a.emit(0x85, 0xF8)              # STA $F8 (current bank)
    a.emit(0x8D, 0x00, 0xDE)        # STA $DE00 (EasyFlash bank register)

    # ZP pointers: $FB/$FC = src ($8000), $FD/$FE = dst (load_addr), $F9/$FA = remaining len
    a.emit(0xA9, 0x00, 0x85, 0xFB)  # LDA #$00 ; STA $FB
    a.emit(0xA9, 0x80, 0x85, 0xFC)  # LDA #$80 ; STA $FC
    a.emit(0xA9, load_addr & 0xFF, 0x85, 0xFD)
    a.emit(0xA9, (load_addr >> 8) & 0xFF, 0x85, 0xFE)
    a.emit(0xA9, payload_len & 0xFF, 0x85, 0xF9)
    a.emit(0xA9, (payload_len >> 8) & 0xFF, 0x85, 0xFA)

    # Copy loop
    a.label("copy_loop")
    a.emit(0xA5, 0xF9)              # LDA $F9
    a.emit(0x05, 0xFA)              # ORA $FA
    a.rel_op(0xF0, "copy_done")     # BEQ copy_done

    a.emit(0xA0, 0x00)              # LDY #$00
    a.emit(0xB1, 0xFB)              # LDA ($FB),Y
    a.emit(0x91, 0xFD)              # STA ($FD),Y

    # Advance src ($FB/$FC); if $FC hits $C0, wrap to $80 and bump EasyFlash bank ($DE00)
    a.emit(0xE6, 0xFB)              # INC $FB
    a.rel_op(0xD0, "no_src_hi")     # BNE no_src_hi
    a.emit(0xE6, 0xFC)              # INC $FC
    a.emit(0xA5, 0xFC)              # LDA $FC
    a.emit(0xC9, 0xC0)              # CMP #$C0
    a.rel_op(0xD0, "no_src_hi")     # BNE no_src_hi
    a.emit(0xA9, 0x80)              # LDA #$80
    a.emit(0x85, 0xFC)              # STA $FC
    a.emit(0xE6, 0xF8)              # INC $F8
    a.emit(0xA5, 0xF8)              # LDA $F8
    a.emit(0x8D, 0x00, 0xDE)        # STA $DE00

    a.label("no_src_hi")
    # Advance dst ($FD/$FE)
    a.emit(0xE6, 0xFD)              # INC $FD
    a.rel_op(0xD0, "no_dst_hi")     # BNE no_dst_hi
    a.emit(0xE6, 0xFE)              # INC $FE

    a.label("no_dst_hi")
    # Decrement 16-bit remaining count ($F9/$FA)
    a.emit(0xA5, 0xF9)              # LDA $F9
    a.rel_op(0xD0, "dec_lo")        # BNE dec_lo
    a.emit(0xC6, 0xFA)              # DEC $FA
    a.label("dec_lo")
    a.emit(0xC6, 0xF9)              # DEC $F9
    a.abs_op(0x4C, "copy_loop")     # JMP copy_loop

    # 3. Disable EasyFlash cartridge -> pure 64K C64, set BASIC pointers, launch!
    a.label("copy_done")
    a.emit(0xA9, 0x04)              # LDA #$04 (cart off, LED off)
    a.emit(0x8D, 0x02, 0xDE)        # STA $DE02

    # Set BASIC VARTAB/ARYTAB/STREND ($2D/$2E, $2F/$30, $31/$32)
    a.emit(0xA9, end_addr & 0xFF)
    a.emit(0x85, 0x2D, 0x85, 0x2F, 0x85, 0x31)
    a.emit(0xA9, (end_addr >> 8) & 0xFF)
    a.emit(0x85, 0x2E, 0x85, 0x30, 0x85, 0x32)
    a.emit(0x58)                    # CLI

    if entry_addr is not None:
        a.emit(0x4C, entry_addr & 0xFF, (entry_addr >> 8) & 0xFF)  # JMP entry_addr
    else:
        a.emit(0x20, 0x59, 0xA6)    # JSR $A659 (BASIC CLR / reset TXTPTR)
        a.emit(0x4C, 0xAE, 0xA7)    # JMP $A7AE (BASIC RUN interpreter loop)

    code = a.finish()
    if len(code) > 160:
        raise ValueError(f"EasyFlash RAM loader unexpectedly large ({len(code)} bytes)")
    return code


def build_easyflash_boot_romh(
    load_addr: int,
    payload_len: int,
    entry_addr: Optional[int],
    *,
    start_bank: int = 1,
) -> bytes:
    """
    Build the 8 KB Bank 0 ROMH image (`$E000-$FFFF` in Ultimax reset mode).

    Places:
    - RAM loader payload at `$FE00` (offset `$1E00`)
    - Ultimax cold-boot copier at `$FF00` (offset `$1F00`)
    - `RTI` stub at `$FF20` (offset `$1F20`)
    - 6502 NMI/RESET/IRQ vectors at `$FFFA-$FFFF` (offset `$1FFA-$1FFF`)
    """
    romh = bytearray(b"\xff" * BANK_HALF_SIZE)

    ram_loader = build_easyflash_ram_loader(
        load_addr=load_addr,
        payload_len=payload_len,
        entry_addr=entry_addr,
        start_bank=start_bank,
        ram_origin=0x0140,
    )
    copy_len = len(ram_loader)
    romh[0x1E00 : 0x1E00 + copy_len] = ram_loader

    # Ultimax entry at $FF00 (offset $1F00 in ROMH)
    stub = _MiniAsm(0xFF00)
    stub.emit(0x78)                         # SEI
    stub.emit(0xA2, 0xFF, 0x9A)             # LDX #$FF ; TXS
    stub.emit(0xD8)                         # CLD
    stub.emit(0xA9, 0x2F, 0x85, 0x00)       # LDA #$2F ; STA $00
    stub.emit(0xA9, 0x37, 0x85, 0x01)       # LDA #$37 ; STA $01
    stub.emit(0xA2, 0x00)                   # LDX #$00
    stub.label("cp")
    stub.emit(0xBD, 0x00, 0xFE)             # LDA $FE00,X
    stub.emit(0x9D, 0x40, 0x01)             # STA $0140,X
    stub.emit(0xE8)                         # INX
    stub.emit(0xE0, copy_len & 0xFF)        # CPX #copy_len
    stub.rel_op(0xD0, "cp")                 # BNE cp
    stub.emit(0x4C, 0x40, 0x01)             # JMP $0140
    stub_bytes = stub.finish()
    romh[0x1F00 : 0x1F00 + len(stub_bytes)] = stub_bytes

    # Safe RTI handler at $FF20
    romh[0x1F20] = 0x40  # RTI

    # 6502 hardware vectors at $FFFA-$FFFF (little-endian)
    struct.pack_into("<HHH", romh, 0x1FFA, 0xFF20, 0xFF00, 0xFF20)
    return bytes(romh)


# ---------------------------------------------------------------------------
# Generic CRT Builder & Parser (struct-based, up to 4 MB / 256 banks)
# ---------------------------------------------------------------------------

def crt_header(
    name: str,
    hw_type: int,
    exrom: int,
    game: int,
    *,
    version: int = CRT_VERSION_1_0,
    subtype: int = 0,
) -> bytes:
    """Build a 64-byte Commodore 64 `.crt` file header with `struct.pack`."""
    clean_title = "".join(ch if 0x20 <= ord(ch) <= 0x7E else " " for ch in name.upper())[:32]
    name_field = clean_title.encode("ascii").ljust(32, b"\x00")
    reserved = bytes([subtype & 0xFF, 0, 0, 0, 0, 0])
    return _CRT_HEADER_STRUCT.pack(
        CRT_SIGNATURE,
        CRT_HEADER_LEN,
        version & 0xFFFF,
        hw_type & 0xFFFF,
        exrom & 0xFF,
        game & 0xFF,
        reserved,
        name_field,
    )


def chip_packet(
    bank: int,
    load: int,
    data: bytes,
    *,
    chip_type: int = CHIP_TYPE_ROM,
) -> bytes:
    """Build a `CHIP` bank packet (16-byte big-endian header + ROM payload) with `struct.pack`."""
    if bank < 0 or bank >= MAX_BANKS_8K_4MB:
        raise ValueError(f"Invalid CRT bank index {bank} (valid 0..{MAX_BANKS_8K_4MB - 1})")
    if len(data) > 0xFFFF:
        raise ValueError(f"CHIP packet size {len(data)} exceeds 16-bit header limit")
    packet_len = CHIP_HEADER_LEN + len(data)
    return (
        _CHIP_HEADER_STRUCT.pack(
            CHIP_SIGNATURE,
            packet_len,
            chip_type & 0xFFFF,
            bank & 0xFFFF,
            load & 0xFFFF,
            len(data) & 0xFFFF,
        )
        + data
    )


def create_crt(
    chips: Sequence[CRTChip],
    *,
    title: str = "C64 STUDIO CART",
    hw_type: int = CRT_TYPE_EASYFLASH,
    exrom: int = 1,
    game: int = 0,
    version: int = CRT_VERSION_1_0,
    subtype: int = 0,
) -> bytes:
    """
    Serialize a Commodore 64 `.crt` cartridge image using `struct.pack`.

    Supports up to 4 MB of cartridge ROM (`MAX_CARTRIDGE_BYTES`), matching
    Commodore 64 Ultimate Firmware 1.2.1's 4 MB cartridge area.
    """
    if not chips:
        raise ValueError("A .crt cartridge image must contain at least one CHIP packet")

    total_rom = sum(c.size for c in chips)
    if total_rom > MAX_CARTRIDGE_BYTES:
        raise ValueError(
            f"Cartridge ROM size ({total_rom:,} bytes) exceeds 4 MB limit ({MAX_CARTRIDGE_BYTES:,} bytes)"
        )

    out = bytearray(
        crt_header(title, hw_type, exrom, game, version=version, subtype=subtype)
    )
    for chip in chips:
        out.extend(chip_packet(chip.bank, chip.load_address, chip.data, chip_type=chip.chip_type))
    return bytes(out)


def banks_to_crt(
    banks: Sequence[bytes],
    *,
    title: str = "C64U STUDIO 4MB CART",
    hw_type: int = CRT_TYPE_GMOD3,
    load_address: int = 0x8000,
    exrom: int = 0,
    game: int = 1,
    chip_type: int = CHIP_TYPE_FLASH,
    bank_size: int = BANK_HALF_SIZE,
) -> bytes:
    """
    Wrap raw ROM/data banks (e.g. up to 512 x 8 KB = 4 MB for GMod3 on C64 Ultimate 1.2.1)
    into a `.crt` cartridge image.
    """
    if not banks:
        raise ValueError("At least one bank is required to build a cartridge")
    chips: List[CRTChip] = []
    for idx, raw in enumerate(banks):
        if len(raw) > bank_size:
            raise ValueError(f"Bank {idx} size ({len(raw)} bytes) exceeds bank_size ({bank_size})")
        padded = raw.ljust(bank_size, b"\xff")
        chips.append(CRTChip(chip_type=chip_type, bank=idx, load_address=load_address, data=padded))
    return create_crt(chips, title=title, hw_type=hw_type, exrom=exrom, game=game)


def read_crt(data: bytes) -> CRTImage:
    """Parse a Commodore 64 `.crt` cartridge image with `struct.unpack`."""
    if len(data) < CRT_HEADER_LEN:
        raise ValueError(f"Data too short for CRT header ({len(data)} bytes)")

    sig, hdr_len, version, hw_type, exrom, game, reserved, raw_name = _CRT_HEADER_STRUCT.unpack_from(data, 0)
    if sig != CRT_SIGNATURE:
        raise ValueError(f"Invalid CRT signature: {sig!r}")
    if hdr_len < CRT_HEADER_LEN or hdr_len > len(data):
        raise ValueError(f"Invalid CRT header length: {hdr_len}")

    name = raw_name.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
    header = CRTHeader(
        signature=sig,
        header_length=hdr_len,
        version=version,
        hw_type=hw_type,
        exrom=exrom,
        game=game,
        subtype=reserved[0],
        name=name,
    )

    chips: List[CRTChip] = []
    offset = hdr_len
    while offset < len(data):
        if offset + CHIP_HEADER_LEN > len(data):
            raise ValueError(f"Truncated CHIP header at offset 0x{offset:X}")
        c_sig, pkt_len, c_type, bank, load_addr, rom_size = _CHIP_HEADER_STRUCT.unpack_from(data, offset)
        if c_sig != CHIP_SIGNATURE:
            raise ValueError(f"Expected 'CHIP' signature at offset 0x{offset:X}, found {c_sig!r}")
        if pkt_len < CHIP_HEADER_LEN + rom_size or offset + pkt_len > len(data):
            raise ValueError(f"Invalid CHIP packet length {pkt_len} at offset 0x{offset:X}")
        payload_start = offset + CHIP_HEADER_LEN
        rom_bytes = data[payload_start : payload_start + rom_size]
        chips.append(
            CRTChip(
                chip_type=c_type,
                bank=bank,
                load_address=load_addr,
                data=rom_bytes,
            )
        )
        offset += pkt_len

    return CRTImage(header=header, chips=tuple(chips))


def read_crt_file(path: Union[str, Path]) -> CRTImage:
    """Read and parse a `.crt` cartridge image from disk."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"CRT cartridge file not found: {p}")
    return read_crt(p.read_bytes())


# ---------------------------------------------------------------------------
# PRG -> EasyFlash .CRT Wrapper
# ---------------------------------------------------------------------------

def prg_to_crt(
    prg_data: bytes,
    *,
    title: str = "C64U STUDIO CART",
    entry_addr: Optional[int] = None,
    extra_banks: Optional[Iterable[bytes]] = None,
    hw_type: int = CRT_TYPE_EASYFLASH,
    reserve_save_bank: bool = False,
    save_bank: int = 63,
    stock_64k: bool = False,
) -> bytes:
    """
    Wrap a Commodore 64 `.prg` binary into a bootable EasyFlash `.crt` image.

    Bank layout:
    - Bank 0 ROML (`$8000`, 8 KB): EasyFlash metadata header (`C64STUDIO-EF` + PRG load/len/entry)
    - Bank 0 ROMH (`$A000`, 8 KB): Ultimax boot ROM + RAM loader + 6502 reset vector (`$FF00`)
    - Bank 1..N ROML (`$8000`) & ROMH (`$A000`): PRG payload packed in 16 KB banks
    - Optional `extra_banks`: additional raw data banks (each up to 16 KB, padded to 8 KB/16 KB)
      supporting multi-bank projects up to 4 MB (256 banks) on Ultimate Firmware 3.15.
    """
    if len(prg_data) < 3:
        raise ValueError("PRG binary must be at least 3 bytes (2-byte load address + payload)")

    load_addr = prg_data[0] | (prg_data[1] << 8)
    payload = prg_data[2:]
    if len(payload) > 0xFFFF:
        raise ValueError(f"PRG payload ({len(payload)} bytes) exceeds 64 KB C64 RAM")

    resolved_entry = entry_addr
    if resolved_entry is None:
        sys_addr = extract_basic_sys_entry(prg_data)
        if sys_addr is not None:
            resolved_entry = sys_addr
        elif load_addr != 0x0801:
            # Raw machine-code PRG loaded directly at e.g. $C000 or $0810
            resolved_entry = load_addr
        # Else: pure BASIC program at $0801 -> RAM loader invokes BASIC CLR + RUN

    # Bank 0 ROML: metadata marker + padded with $FF
    bank0_roml = bytearray(b"\xff" * BANK_HALF_SIZE)
    meta = struct.pack(
        "<12sHHHH",
        b"C64STUDIO-EF",
        load_addr,
        len(payload),
        resolved_entry if resolved_entry is not None else 0,
        1,  # payload start bank
    )
    bank0_roml[: len(meta)] = meta

    # Bank 0 ROMH: Ultimax bootloader
    bank0_romh = build_easyflash_boot_romh(
        load_addr=load_addr,
        payload_len=len(payload),
        entry_addr=resolved_entry,
        start_bank=1,
    )

    chips: List[CRTChip] = [
        CRTChip(chip_type=CHIP_TYPE_FLASH, bank=0, load_address=0x8000, data=bytes(bank0_roml)),
        CRTChip(chip_type=CHIP_TYPE_FLASH, bank=0, load_address=0xA000, data=bank0_romh),
    ]

    # Pack PRG payload sequentially into Bank 1..N (16 KB per bank: ROML $8000 then ROMH $A000)
    bank_idx = 1
    for off in range(0, len(payload), BANK_FULL_SIZE):
        chunk = payload[off : off + BANK_FULL_SIZE]
        roml_part = chunk[:BANK_HALF_SIZE].ljust(BANK_HALF_SIZE, b"\xff")
        chips.append(
            CRTChip(chip_type=CHIP_TYPE_FLASH, bank=bank_idx, load_address=0x8000, data=roml_part)
        )
        if len(chunk) > BANK_HALF_SIZE:
            romh_part = chunk[BANK_HALF_SIZE:BANK_FULL_SIZE].ljust(BANK_HALF_SIZE, b"\xff")
            chips.append(
                CRTChip(chip_type=CHIP_TYPE_FLASH, bank=bank_idx, load_address=0xA000, data=romh_part)
            )
        bank_idx += 1

    # Optional extra banks (up to 4 MB total cartridge size!)
    if extra_banks:
        for raw_bank in extra_banks:
            if not raw_bank:
                continue
            for off in range(0, len(raw_bank), BANK_FULL_SIZE):
                chunk = raw_bank[off : off + BANK_FULL_SIZE]
                roml_part = chunk[:BANK_HALF_SIZE].ljust(BANK_HALF_SIZE, b"\xff")
                chips.append(
                    CRTChip(chip_type=CHIP_TYPE_FLASH, bank=bank_idx, load_address=0x8000, data=roml_part)
                )
                if len(chunk) > BANK_HALF_SIZE:
                    romh_part = chunk[BANK_HALF_SIZE:BANK_FULL_SIZE].ljust(BANK_HALF_SIZE, b"\xff")
                    chips.append(
                        CRTChip(chip_type=CHIP_TYPE_FLASH, bank=bank_idx, load_address=0xA000, data=romh_part)
                    )
                bank_idx += 1

    # Optional stock 64 KB EasyFlash layout (4 x 16 KB banks = 65,536 ROM bytes,
    # e.g. Mappy C64 / Ternary Transformer distribution format)
    if stock_64k and hw_type == CRT_TYPE_EASYFLASH:
        present = {(c.bank, c.load_address) for c in chips}
        for b in range(STOCK_64K_BANKS):
            for addr in (0x8000, 0xA000):
                if (b, addr) not in present:
                    chips.append(
                        CRTChip(
                            chip_type=CHIP_TYPE_FLASH,
                            bank=b,
                            load_address=addr,
                            data=b"\xff" * BANK_HALF_SIZE,
                        )
                    )
                    present.add((b, addr))
        chips.sort(key=lambda c: (c.bank, c.load_address))
        bank_idx = max(bank_idx, STOCK_64K_BANKS)

    # Optional erased EasyFlash flash save sector (e.g. Bank 63 ROML) for high scores via EAPI
    if reserve_save_bank and hw_type == CRT_TYPE_EASYFLASH:
        used_banks = {c.bank for c in chips}
        target_save_bank = save_bank if save_bank not in used_banks else bank_idx
        chips.append(
            CRTChip(
                chip_type=CHIP_TYPE_FLASH,
                bank=target_save_bank,
                load_address=0x8000,
                data=b"\xff" * BANK_HALF_SIZE,
            )
        )

    return create_crt(
        chips,
        title=title,
        hw_type=hw_type,
        exrom=1,
        game=0,
    )


def save_prg_to_crt(
    prg_path: Union[str, Path],
    crt_path: Optional[Union[str, Path]] = None,
    title: Optional[str] = None,
    entry_addr: Optional[int] = None,
    extra_banks: Optional[Iterable[bytes]] = None,
    hw_type: int = CRT_TYPE_EASYFLASH,
    reserve_save_bank: bool = False,
    stock_64k: bool = False,
) -> Path:
    """Wrap an existing `.prg` file into an EasyFlash `.crt` cartridge image on disk."""
    src_prg = Path(prg_path).resolve()
    if not src_prg.is_file():
        raise FileNotFoundError(f"PRG file not found: {src_prg}")

    out_crt = Path(crt_path).resolve() if crt_path else src_prg.with_suffix(".crt")
    cart_title = title or src_prg.stem.upper()[:32]
    crt_bytes = prg_to_crt(
        src_prg.read_bytes(),
        title=cart_title,
        entry_addr=entry_addr,
        extra_banks=extra_banks,
        hw_type=hw_type,
        reserve_save_bank=reserve_save_bank,
        stock_64k=stock_64k,
    )
    out_crt.write_bytes(crt_bytes)
    return out_crt


def asm_to_crt(
    asm_path: Union[str, Path],
    crt_path: Optional[Union[str, Path]] = None,
    compiler: Optional[object] = None,
    title: Optional[str] = None,
    assembler: str = "auto",
) -> Path:
    """Assemble a 6502 source file into PRG, then wrap into an EasyFlash `.crt` cartridge image."""
    from .compiler import CrossCompiler

    src_asm = Path(asm_path).resolve()
    if not src_asm.is_file():
        raise FileNotFoundError(f"Assembly file not found: {src_asm}")

    comp = compiler or CrossCompiler()
    temp_prg = src_asm.with_suffix(".prg")
    comp_res = comp.compile(src_asm, output_prg=temp_prg, assembler=assembler)
    if not comp_res.success or not temp_prg.is_file():
        err = comp_res.error_message or comp_res.stderr or comp_res.stdout
        raise RuntimeError(f"Assembly failed for {src_asm.name}: {err}")

    out_crt = Path(crt_path).resolve() if crt_path else src_asm.with_suffix(".crt")
    return save_prg_to_crt(temp_prg, crt_path=out_crt, title=title or src_asm.stem.upper()[:32])


__all__ = [
    "BANK_FULL_SIZE",
    "BANK_HALF_SIZE",
    "CHIP_HEADER_LEN",
    "CHIP_SIGNATURE",
    "CHIP_TYPE_FLASH",
    "CHIP_TYPE_RAM",
    "CHIP_TYPE_ROM",
    "CRTChip",
    "CRTHeader",
    "CRTImage",
    "CRT_HEADER_LEN",
    "CRT_SIGNATURE",
    "CRT_TYPE_EASYFLASH",
    "CRT_TYPE_GMOD2",
    "CRT_TYPE_GMOD3",
    "CRT_TYPE_MAGIC_DESK",
    "CRT_TYPE_MAX_BYTES",
    "CRT_TYPE_MEGABYTER",
    "CRT_TYPE_NAMES",
    "CRT_TYPE_NORMAL",
    "CRT_TYPE_OCEAN",
    "CRT_TYPE_TWOMEGABYTER",
    "CRT_VERSION_1_0",
    "MAX_BANKS_16K_4MB",
    "MAX_BANKS_4MB",
    "MAX_BANKS_8K_4MB",
    "MAX_CARTRIDGE_BYTES",
    "asm_to_crt",
    "banks_to_crt",
    "build_easyflash_boot_romh",
    "build_easyflash_ram_loader",
    "chip_packet",
    "create_crt",
    "crt_header",
    "extract_basic_sys_entry",
    "prg_to_crt",
    "read_crt",
    "read_crt_file",
    "save_prg_to_crt",
]
