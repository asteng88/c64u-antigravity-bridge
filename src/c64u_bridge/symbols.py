"""
Debug Symbol Parser & Exporter for the Commodore 64 Ultimate Machine Code Monitor.

Parses symbol files emitted by all assemblers and compilers supported in C64 Studio:
- KickAssembler: `-symbolfile` (`.sym`) and `-vicesymbols` (`.vs`)
- ACME: `--symbollist` (`.lbl` / `.sym`)
- CC65 (`cl65`): `-Ln` (`.lbl`)
- Oscar64: `-g` (`.lbl`)

Produces sorted address/label tables for C64 Studio's Symbols panel so developers
can jump straight to exact hex addresses in the C64 Ultimate 1.2.1 built-in
machine code monitor, and exports VICE `.vs` or KickAssembler `.sym` label files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple, Union


@dataclass(frozen=True)
class DebugSymbol:
    name: str
    address: int
    kind: str = "label"          # "label", "const", "var"
    source_format: str = "unknown"
    source_file: Optional[str] = None

    @property
    def hex_address(self) -> str:
        return f"${self.address:04X}"


_KICKASS_SYM_RE = re.compile(
    r"^\s*\.(label|const|var)\s+([A-Za-z_@][A-Za-z0-9_@.]*)\s*=\s*(\$[0-9A-Fa-f]+|0[xX][0-9A-Fa-f]+|\d+)"
)
_KICKASS_NS_OPEN_RE = re.compile(r"^\s*\.namespace\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{")
_VICE_OR_CC65_RE = re.compile(
    r"^\s*al\s+(?:[A-Za-z]:)?([0-9A-Fa-f]{1,6})\s+\.?([A-Za-z_@$][A-Za-z0-9_@$.]*)"
)
_ACME_SYM_RE = re.compile(
    r"^\s*([A-Za-z_@][A-Za-z0-9_@.]*)\s*=\s*(\$[0-9A-Fa-f]+|0[xX][0-9A-Fa-f]+|\d+)\s*(?:;.*)?$"
)


def _parse_int_literal(token: str) -> Optional[int]:
    t = token.strip()
    try:
        if t.startswith("$"):
            return int(t[1:], 16)
        if t.lower().startswith("0x"):
            return int(t, 16)
        return int(t, 10)
    except ValueError:
        return None


def detect_symbol_format(text: str, suffix: str = "") -> str:
    """Detect whether `text` is KickAssembler `.sym`, VICE/CC65/Oscar64 `.vs`/`.lbl`, or ACME `--symbollist`."""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "//", "#")):
            continue
        if _KICKASS_SYM_RE.match(line) or _KICKASS_NS_OPEN_RE.match(line):
            return "kickass"
        if _VICE_OR_CC65_RE.match(line):
            return "vice" if suffix.lower() == ".vs" else "cc65_vice"
        if _ACME_SYM_RE.match(line):
            return "acme"
    ext = suffix.lower()
    if ext == ".vs":
        return "vice"
    if ext == ".sym":
        return "kickass"
    if ext == ".lbl":
        return "cc65_vice"
    return "unknown"


def parse_symbol_text(
    text: str,
    *,
    fmt: str = "auto",
    source_file: Optional[str] = None,
) -> List[DebugSymbol]:
    """Parse KickAssembler `.sym`, VICE `.vs`, ACME `--symbollist`, or CC65/Oscar64 `.lbl` text."""
    suffix = Path(source_file).suffix if source_file else ""
    detected = detect_symbol_format(text, suffix=suffix) if fmt == "auto" else fmt

    symbols: List[DebugSymbol] = []
    ns_stack: List[str] = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("//", "#")):
            continue

        # Track KickAssembler `.namespace foo { ... }` blocks
        m_ns = _KICKASS_NS_OPEN_RE.match(line)
        if m_ns:
            ns_stack.append(m_ns.group(1))
            continue
        if line == "}" and ns_stack:
            ns_stack.pop()
            continue

        # 1. KickAssembler `.label name=$0810` / `.const` / `.var`
        m_ka = _KICKASS_SYM_RE.match(line)
        if m_ka:
            kind, name, val_tok = m_ka.group(1), m_ka.group(2), m_ka.group(3)
            addr = _parse_int_literal(val_tok)
            if addr is not None and 0 <= addr <= 0xFFFF:
                full_name = ".".join([*ns_stack, name]) if ns_stack else name
                symbols.append(
                    DebugSymbol(
                        name=full_name,
                        address=addr,
                        kind=kind,
                        source_format="kickass",
                        source_file=source_file,
                    )
                )
            continue

        # 2. VICE `.vs` / CC65 `-Ln` / Oscar64 `.lbl`: `al C:0810 .start` or `al 000810 .start`
        m_v = _VICE_OR_CC65_RE.match(line)
        if m_v:
            addr_hex, name = m_v.group(1), m_v.group(2)
            try:
                addr = int(addr_hex, 16)
            except ValueError:
                addr = -1
            if 0 <= addr <= 0xFFFF:
                symbols.append(
                    DebugSymbol(
                        name=name,
                        address=addr,
                        kind="label",
                        source_format=detected if detected != "auto" else "vice",
                        source_file=source_file,
                    )
                )
            continue

        # 3. ACME `--symbollist`: `start = $0810 ; ...`
        m_acme = _ACME_SYM_RE.match(line)
        if m_acme:
            name, val_tok = m_acme.group(1), m_acme.group(2)
            addr = _parse_int_literal(val_tok)
            if addr is not None and 0 <= addr <= 0xFFFF:
                symbols.append(
                    DebugSymbol(
                        name=name,
                        address=addr,
                        kind="label",
                        source_format="acme",
                        source_file=source_file,
                    )
                )
            continue

    # Deduplicate (address, name) while preserving first-seen kind and sort by address then name
    seen: set[Tuple[int, str]] = set()
    unique: List[DebugSymbol] = []
    for sym in symbols:
        key = (sym.address, sym.name)
        if key not in seen:
            seen.add(key)
            unique.append(sym)
    unique.sort(key=lambda s: (s.address, s.name.lower()))
    return unique


def parse_symbol_file(path: Union[str, Path]) -> List[DebugSymbol]:
    """Read and parse a symbol file (`.sym`, `.vs`, or `.lbl`)."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Symbol file not found: {p}")
    return parse_symbol_text(p.read_text(encoding="utf-8", errors="ignore"), source_file=p.name)


def discover_symbol_files(target_path: Union[str, Path]) -> List[Path]:
    """Find matching symbol files (`.sym`, `.vs`, `.lbl`) for a built `.prg` or source file."""
    target = Path(target_path).resolve()
    if target.is_file() and target.suffix.lower() in (".sym", ".vs", ".lbl"):
        return [target]

    candidates: List[Path] = []
    search_dir = target if target.is_dir() else target.parent
    stem = None if target.is_dir() else target.stem

    if stem:
        # Prefer exact stem matches first (.sym has richest kind info, then .vs, then .lbl)
        for ext in (".sym", ".vs", ".lbl"):
            cand = search_dir / f"{stem}{ext}"
            if cand.is_file():
                candidates.append(cand)

    if not candidates and search_dir.is_dir():
        for ext in (".sym", ".vs", ".lbl"):
            for found in sorted(search_dir.glob(f"*{ext}")):
                if found.is_file() and found not in candidates:
                    candidates.append(found)
    return candidates


def load_symbols_for_project(target_path: Union[str, Path]) -> Tuple[List[DebugSymbol], List[Path]]:
    """
    Discover and parse symbol files for `target_path`, merging and deduplicating labels.
    Returns `(symbols, files_used)`.
    """
    files = discover_symbol_files(target_path)
    merged: List[DebugSymbol] = []
    seen: set[Tuple[int, str]] = set()
    for path in files:
        try:
            parsed = parse_symbol_file(path)
        except OSError:
            continue
        for sym in parsed:
            key = (sym.address, sym.name)
            if key not in seen:
                seen.add(key)
                merged.append(sym)
    merged.sort(key=lambda s: (s.address, s.name.lower()))
    return merged, files


def filter_symbols(symbols: Sequence[DebugSymbol], query: str) -> List[DebugSymbol]:
    """Filter symbols by label substring or hex address (supports `$0810`, `0x0810`, `0810`)."""
    q = (query or "").strip().lower()
    if not q:
        return list(symbols)
    q_hex = q.lstrip("$")
    if q_hex.startswith("0x"):
        q_hex = q_hex[2:]
    out: List[DebugSymbol] = []
    for sym in symbols:
        addr_hex = f"{sym.address:04x}"
        if q in sym.name.lower() or (q_hex and q_hex in addr_hex) or q in sym.hex_address.lower():
            out.append(sym)
    return out


def export_vice_symbols(symbols: Iterable[DebugSymbol]) -> str:
    """Export symbols in standard VICE monitor label format (`al C:0810 .start`)."""
    lines = [f"al C:{sym.address:04x} .{sym.name}" for sym in symbols]
    return "\n".join(lines) + ("\n" if lines else "")


def export_kickass_symbols(symbols: Iterable[DebugSymbol]) -> str:
    """Export symbols in KickAssembler `.sym` format (`.label start=$0810`)."""
    lines = [f".{sym.kind} {sym.name}=${sym.address:04x}" for sym in symbols]
    return "\n".join(lines) + ("\n" if lines else "")


def format_monitor_table(symbols: Sequence[DebugSymbol], *, max_rows: Optional[int] = None) -> str:
    """Format a compact address/label reference table for the C64 Ultimate machine code monitor."""
    rows = symbols if max_rows is None else symbols[:max_rows]
    if not rows:
        return "(no debug symbols found)"
    lines = [f"{'ADDR':<7} {'LABEL':<32} {'KIND':<8} {'SOURCE'}", "-" * 64]
    for sym in rows:
        lines.append(f"{sym.hex_address:<7} {sym.name:<32} {sym.kind:<8} {sym.source_file or sym.source_format}")
    if max_rows is not None and len(symbols) > max_rows:
        lines.append(f"... ({len(symbols) - max_rows} more symbol(s))")
    return "\n".join(lines)


__all__ = [
    "DebugSymbol",
    "detect_symbol_format",
    "discover_symbol_files",
    "export_kickass_symbols",
    "export_vice_symbols",
    "filter_symbols",
    "format_monitor_table",
    "load_symbols_for_project",
    "parse_symbol_file",
    "parse_symbol_text",
]
