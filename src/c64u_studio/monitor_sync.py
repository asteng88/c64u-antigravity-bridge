"""
C64U v1.2+ Machine Code Monitor Sync (Breakpoints, Labels & Live Memory Diffs).

Tightens the hardware-in-the-loop workflow between C64U Studio's Deployment Validation
Report and the Commodore 64 Ultimate v1.2 / v1.2.1+ built-in Machine Code Monitor:

1. Extracts breakpoints from source annotations (``// @break``, ``; @break``, ``# @break``,
   ``// BP``), explicit hex addresses, or resolved debug symbol names.
2. Computes byte-level memory diffs between consecutive hardware snapshots (Screen RAM
   ``$0400-$07E7`` and watched memory regions) and emits monitor inspect (``m``) and
   patch/revert (``>``) commands.
3. Exports ready-to-load ``.mon`` command scripts and VICE-compatible ``.vs`` symbol
   files alongside the build, with optional FTP upload to C64U storage via ``ftp_deploy``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .crt import extract_basic_sys_entry
from .ftp_deploy import deploy_to_c64u_ftp
from .symbols import DebugSymbol, export_vice_symbols, load_symbols_for_project


@dataclass
class MonitorBreakpoint:
    """Single hardware/monitor breakpoint synchronized with C64U v1.2+ Monitor."""

    address: int
    label: Optional[str] = None
    condition: Optional[str] = None
    source_line: Optional[int] = None
    note: Optional[str] = None

    @property
    def hex_address(self) -> str:
        return f"${self.address:04X}"

    def monitor_command(self) -> str:
        cmd = f"bk {self.address:04X}"
        if self.condition:
            cmd += f" if {self.condition}"
        return cmd

    def to_dict(self) -> Dict[str, object]:
        return {
            "address": self.address,
            "hex_address": self.hex_address,
            "label": self.label,
            "condition": self.condition,
            "source_line": self.source_line,
            "note": self.note,
            "command": self.monitor_command(),
        }


@dataclass
class MemoryByteDiff:
    """Contiguous range of bytes that changed between two C64U memory snapshots."""

    address: int
    old_bytes: bytes
    new_bytes: bytes
    region_name: str = "RAM"

    @property
    def end_address(self) -> int:
        return self.address + max(0, len(self.new_bytes) - 1)

    def inspect_command(self) -> str:
        return f"m {self.address:04X} {self.end_address:04X}"

    def revert_command(self) -> str:
        old_hex = " ".join(f"{b:02X}" for b in self.old_bytes)
        return f"> {self.address:04X} {old_hex}"

    def apply_command(self) -> str:
        new_hex = " ".join(f"{b:02X}" for b in self.new_bytes)
        return f"> {self.address:04X} {new_hex}"

    def format_human(self) -> str:
        old_hex = " ".join(f"{b:02X}" for b in self.old_bytes)
        new_hex = " ".join(f"{b:02X}" for b in self.new_bytes)
        span = (
            f"${self.address:04X}"
            if self.address == self.end_address
            else f"${self.address:04X}-${self.end_address:04X}"
        )
        return f"{span} ({self.region_name}): [{old_hex}] -> [{new_hex}]  | mon: `{self.inspect_command()}`"

    def to_dict(self) -> Dict[str, object]:
        return {
            "address": self.address,
            "end_address": self.end_address,
            "region_name": self.region_name,
            "old_hex": " ".join(f"{b:02X}" for b in self.old_bytes),
            "new_hex": " ".join(f"{b:02X}" for b in self.new_bytes),
            "inspect_command": self.inspect_command(),
            "revert_command": self.revert_command(),
            "apply_command": self.apply_command(),
        }


@dataclass
class MonitorSyncResult:
    """Outcome of synchronizing breakpoints, symbols, and memory diffs to a ``.mon`` script."""

    ok: bool
    mon_path: Optional[Path] = None
    vs_path: Optional[Path] = None
    breakpoints: List[MonitorBreakpoint] = field(default_factory=list)
    symbol_count: int = 0
    memory_diffs: List[MemoryByteDiff] = field(default_factory=list)
    script_text: str = ""
    ftp_uploaded: bool = False
    ftp_summary: Optional[str] = None
    error: Optional[str] = None

    def summary(self) -> str:
        if not self.ok:
            return f"Monitor sync failed: {self.error or 'unknown error'}"
        parts = [
            f"Wrote {self.mon_path.name}" if self.mon_path else "Generated monitor script",
            f"{len(self.breakpoints)} breakpoint(s)",
            f"{self.symbol_count} symbol(s)",
            f"{len(self.memory_diffs)} memory diff(s)",
        ]
        if self.vs_path and self.vs_path.is_file():
            parts.append(f"labels: {self.vs_path.name}")
        if self.ftp_uploaded and self.ftp_summary:
            parts.append(f"FTP: {self.ftp_summary}")
        return " | ".join(parts)


_HEX_ADDR_RE = re.compile(r"^(?:\$|0[xX])?([0-9A-Fa-f]{1,4})$")
_BREAK_MARKER_RE = re.compile(
    r"(?://|;|#|/\*)\s*(?:@break|@bp|BREAKPOINT|BP\b)\s*(.*)$",
    re.IGNORECASE,
)
_LABEL_DEF_RE = re.compile(r"^\s*(?:def\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*(?::|\()")
_WATCH_KEY_ADDR_RE = re.compile(r"\$([0-9A-Fa-f]{1,4})")


def _parse_hex_address(token: str) -> Optional[int]:
    t = token.strip()
    if not t:
        return None
    if t.startswith("$"):
        try:
            v = int(t[1:], 16)
            return v if 0 <= v <= 0xFFFF else None
        except ValueError:
            return None
    if t.lower().startswith("0x"):
        try:
            v = int(t, 16)
            return v if 0 <= v <= 0xFFFF else None
        except ValueError:
            return None
    m = _HEX_ADDR_RE.match(t)
    if m and (len(t) == 4 or any(c in "abcdefABCDEF" for c in t)):
        return int(m.group(1), 16)
    return None


def resolve_breakpoint_spec(
    spec: Union[int, str],
    symbols: Sequence[DebugSymbol] = (),
) -> Optional[MonitorBreakpoint]:
    """
    Resolve an explicit breakpoint specification into a ``MonitorBreakpoint``.

    Accepts:
      - ``int`` address (e.g. ``0x0810``)
      - hex address string (``"$0810"``, ``"0x0810"``, ``"0810"``)
      - symbol name (``"irq_handler"``) optionally followed by ``if <condition>``
    """
    if isinstance(spec, int):
        if 0 <= spec <= 0xFFFF:
            sym_name = next((s.name for s in symbols if s.address == spec), None)
            return MonitorBreakpoint(address=spec, label=sym_name)
        return None

    raw = str(spec).strip().rstrip("*/").strip()
    if not raw:
        return None

    condition: Optional[str] = None
    if " if " in raw.lower():
        idx = raw.lower().index(" if ")
        condition = raw[idx + 4 :].strip() or None
        raw = raw[:idx].strip()

    first_tok = raw.split()[0] if raw.split() else ""
    addr = _parse_hex_address(first_tok)
    if addr is not None:
        sym_name = next((s.name for s in symbols if s.address == addr), None)
        return MonitorBreakpoint(address=addr, label=sym_name, condition=condition)

    # Try exact or case-insensitive symbol match
    sym_by_lower = {s.name.lower(): s for s in symbols}
    matched = sym_by_lower.get(first_tok.lower()) or sym_by_lower.get(first_tok.lstrip(".").lower())
    if matched is not None:
        return MonitorBreakpoint(address=matched.address, label=matched.name, condition=condition)

    return None


def extract_breakpoints_from_source(
    source_text: str,
    symbols: Sequence[DebugSymbol] = (),
) -> List[MonitorBreakpoint]:
    """
    Scan 6502 ASM, Python, or Oscar64/CC65 C source for ``@break`` / ``@bp`` / ``BP``
    comment annotations and resolve each to a concrete 16-bit C64 address.
    """
    lines = source_text.splitlines()
    sym_by_lower = {s.name.lower(): s for s in symbols}
    found: List[MonitorBreakpoint] = []
    last_label: Optional[str] = None

    for idx, line in enumerate(lines, start=1):
        m_lbl = _LABEL_DEF_RE.match(line)
        if m_lbl:
            cand = m_lbl.group(1)
            if cand.lower() in sym_by_lower or line.lstrip().startswith(f"{cand}:"):
                last_label = cand

        m_bp = _BREAK_MARKER_RE.search(line)
        if not m_bp:
            continue

        tail = m_bp.group(1).strip().rstrip("*/").strip()
        bp: Optional[MonitorBreakpoint] = None

        if tail:
            bp = resolve_breakpoint_spec(tail, symbols)
            if bp is not None:
                bp.source_line = idx
                bp.note = tail

        if bp is None:
            # Look for a label on this line, next non-empty line, or most recent preceding label
            candidate_labels: List[str] = []
            if m_lbl:
                candidate_labels.append(m_lbl.group(1))
            for nxt in lines[idx : min(len(lines), idx + 4)]:
                m_nxt = _LABEL_DEF_RE.match(nxt)
                if m_nxt:
                    candidate_labels.append(m_nxt.group(1))
                    break
            if last_label:
                candidate_labels.append(last_label)

            for cl in candidate_labels:
                matched = sym_by_lower.get(cl.lower()) or sym_by_lower.get(f"_{cl.lower()}")
                if matched is not None:
                    cond = None
                    if tail.lower().startswith("if "):
                        cond = tail[3:].strip() or None
                    bp = MonitorBreakpoint(
                        address=matched.address,
                        label=matched.name,
                        condition=cond,
                        source_line=idx,
                        note=tail or None,
                    )
                    break

        if bp is not None:
            found.append(bp)

    # Deduplicate by (address, condition)
    dedup: List[MonitorBreakpoint] = []
    seen: set[Tuple[int, Optional[str]]] = set()
    for bp in found:
        key = (bp.address, bp.condition)
        if key not in seen:
            seen.add(key)
            dedup.append(bp)
    dedup.sort(key=lambda b: (b.address, b.label or ""))
    return dedup


def diff_memory_snapshots(
    base_address: int,
    prev_bytes: Union[bytes, bytearray, Sequence[int]],
    cur_bytes: Union[bytes, bytearray, Sequence[int]],
    *,
    region_name: str = "RAM",
    max_diffs: int = 32,
    merge_gap: int = 1,
    max_chunk_bytes: int = 16,
) -> List[MemoryByteDiff]:
    """
    Compute contiguous byte-level memory differences between two snapshots starting
    at ``base_address``. Adjacent changed bytes separated by at most ``merge_gap``
    unchanged bytes are grouped into compact chunks (up to ``max_chunk_bytes`` each)
    for readable monitor ``m`` / ``>`` commands.
    """
    prev = bytes(prev_bytes)
    cur = bytes(cur_bytes)
    length = min(len(prev), len(cur))
    if length <= 0:
        return []

    changed_indices = [i for i in range(length) if prev[i] != cur[i]]
    if not changed_indices:
        return []

    ranges: List[Tuple[int, int]] = []
    start = changed_indices[0]
    end = changed_indices[0]
    for idx in changed_indices[1:]:
        if (idx - end - 1) <= merge_gap and (idx - start + 1) <= max_chunk_bytes:
            end = idx
        else:
            ranges.append((start, end))
            start = idx
            end = idx
    ranges.append((start, end))

    diffs: List[MemoryByteDiff] = []
    for s, e in ranges[:max_diffs]:
        diffs.append(
            MemoryByteDiff(
                address=base_address + s,
                old_bytes=prev[s : e + 1],
                new_bytes=cur[s : e + 1],
                region_name=region_name,
            )
        )
    return diffs


def diff_watched_memory_maps(
    prev_watched: Dict[str, str],
    cur_watched: Dict[str, str],
    *,
    max_diffs: int = 32,
) -> List[MemoryByteDiff]:
    """Diff hex-formatted watched memory maps from consecutive DeploymentValidationReports."""
    diffs: List[MemoryByteDiff] = []
    for key, cur_hex in cur_watched.items():
        prev_hex = prev_watched.get(key)
        if not prev_hex or prev_hex == cur_hex:
            continue
        m_addr = _WATCH_KEY_ADDR_RE.search(key)
        if not m_addr:
            continue
        base_addr = int(m_addr.group(1), 16)
        try:
            old_b = bytes(int(tok, 16) for tok in prev_hex.split())
            new_b = bytes(int(tok, 16) for tok in cur_hex.split())
        except ValueError:
            continue
        diffs.extend(
            diff_memory_snapshots(
                base_addr,
                old_b,
                new_b,
                region_name=f"Watch {key}",
                max_diffs=max(1, max_diffs - len(diffs)),
            )
        )
        if len(diffs) >= max_diffs:
            break
    return diffs


def build_monitor_script(
    breakpoints: Sequence[MonitorBreakpoint] = (),
    symbols: Sequence[DebugSymbol] = (),
    memory_diffs: Sequence[MemoryByteDiff] = (),
    *,
    entry_addr: Optional[int] = None,
    title: str = "C64U Session",
    include_revert_comments: bool = True,
) -> str:
    """
    Generate a C64U v1.2+ / VICE-compatible Machine Code Monitor script (``.mon``).
    """
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines: List[str] = [
        f"; C64U v1.2+ Machine Code Monitor Sync Script // {title}",
        f"; Generated: {ts}",
        "; Usage: Load in C64U Machine Code Monitor or VICE (-moncommands <file>.mon)",
        "",
    ]

    if symbols:
        lines.append("; --- Debug Symbols ---")
        for sym in symbols:
            lines.append(f"al C:{sym.address:04x} .{sym.name}")
        lines.append("")

    if breakpoints:
        lines.append("; --- Synced Breakpoints ---")
        for bp in breakpoints:
            meta_parts: List[str] = []
            if bp.label:
                meta_parts.append(bp.label)
            if bp.source_line is not None:
                meta_parts.append(f"line {bp.source_line}")
            suffix = f"  ; {', '.join(meta_parts)}" if meta_parts else ""
            lines.append(f"{bp.monitor_command()}{suffix}")
        lines.append("")

    if entry_addr is not None:
        lines.append("; --- Entry Disassembly ---")
        lines.append(f"d {entry_addr:04X}")
        lines.append("")

    if memory_diffs:
        lines.append("; --- Live Memory Diffs (Inspect & Optional Revert) ---")
        for md in memory_diffs:
            lines.append(f"; {md.format_human()}")
            lines.append(md.inspect_command())
            if include_revert_comments:
                lines.append(f"; revert: {md.revert_command()}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def sync_monitor_session(
    target_path: Union[str, Path],
    *,
    source_path: Optional[Union[str, Path]] = None,
    explicit_breakpoints: Optional[Iterable[Union[int, str]]] = None,
    memory_diffs: Optional[Sequence[MemoryByteDiff]] = None,
    entry_addr: Optional[int] = None,
    output_mon: Optional[Union[str, Path]] = None,
    upload_ftp: bool = False,
    ftp_host: Optional[str] = None,
    ftp_password: Optional[str] = None,
    remote_dir: Optional[str] = None,
) -> MonitorSyncResult:
    """
    Build and persist a C64U v1.2+ Machine Code Monitor sync script (``.mon`` + ``.vs``)
    combining discovered debug symbols, source ``@break`` annotations, explicit
    breakpoints, and live memory diffs, and optionally upload it to C64U storage via FTP.
    """
    target = Path(target_path).resolve()
    symbols, _sym_files = load_symbols_for_project(target)

    resolved_entry = entry_addr
    if resolved_entry is None and target.is_file() and target.suffix.lower() == ".prg":
        try:
            raw = target.read_bytes()
            if len(raw) >= 2:
                load_addr = raw[0] | (raw[1] << 8)
                resolved_entry = extract_basic_sys_entry(raw) or load_addr
        except OSError:
            pass

    bps: List[MonitorBreakpoint] = []
    if source_path is not None:
        sp = Path(source_path).resolve()
        if sp.is_file():
            try:
                bps.extend(extract_breakpoints_from_source(sp.read_text(encoding="utf-8", errors="ignore"), symbols))
            except OSError:
                pass
    elif target.is_file() and target.suffix.lower() in (".asm", ".s", ".py", ".c", ".cpp"):
        try:
            bps.extend(extract_breakpoints_from_source(target.read_text(encoding="utf-8", errors="ignore"), symbols))
        except OSError:
            pass

    if explicit_breakpoints:
        for spec in explicit_breakpoints:
            resolved = resolve_breakpoint_spec(spec, symbols)
            if resolved is not None:
                bps.append(resolved)

    # Deduplicate breakpoints
    unique_bps: List[MonitorBreakpoint] = []
    seen_bp: set[Tuple[int, Optional[str]]] = set()
    for bp in bps:
        key = (bp.address, bp.condition)
        if key not in seen_bp:
            seen_bp.add(key)
            unique_bps.append(bp)
    unique_bps.sort(key=lambda b: (b.address, b.label or ""))

    diffs = list(memory_diffs or ())
    title = target.stem if target.is_file() else target.name
    script = build_monitor_script(
        unique_bps,
        symbols,
        diffs,
        entry_addr=resolved_entry,
        title=title,
    )

    if output_mon is not None:
        mon_path = Path(output_mon).resolve()
    elif target.is_dir():
        mon_path = target / f"{target.name}.mon"
    else:
        mon_path = target.with_suffix(".mon")
    mon_path.parent.mkdir(parents=True, exist_ok=True)
    mon_path.write_text(script, encoding="utf-8")

    vs_path: Optional[Path] = None
    if symbols:
        vs_path = mon_path.with_suffix(".vs")
        vs_path.write_text(export_vice_symbols(symbols), encoding="utf-8")

    ftp_uploaded = False
    ftp_summary: Optional[str] = None
    if upload_ftp:
        upload_list = [mon_path]
        if vs_path and vs_path.is_file():
            upload_list.append(vs_path)
        ftp_res = deploy_to_c64u_ftp(
            upload_list,
            host=ftp_host,
            password=ftp_password,
            remote_dir=remote_dir,
            include_cfg=False,
        )
        ftp_uploaded = ftp_res.ok
        ftp_summary = ftp_res.summary()

    return MonitorSyncResult(
        ok=True,
        mon_path=mon_path,
        vs_path=vs_path,
        breakpoints=unique_bps,
        symbol_count=len(symbols),
        memory_diffs=diffs,
        script_text=script,
        ftp_uploaded=ftp_uploaded,
        ftp_summary=ftp_summary,
    )
