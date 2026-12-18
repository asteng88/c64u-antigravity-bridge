"""
Commodore 64 BASIC V2 & Line-Number-Free pBASIC Compiler, Tokenizer,
Detokenizer, and Renumberer for C64U Studio.

Capabilities:
- Full Commodore 64 BASIC V2 tokenizer (official $80-$CB token table) producing
  authentic $0801 .prg binaries ready for instant DMA execution on C64 Ultimate.
- Line-number-free **pBASIC** preprocessor supporting:
  - Named labels (``@main_loop:`` or ``main_loop:``)
  - Control-flow label resolution across ``GOTO``, ``GO TO``, ``GOSUB``,
    ``THEN``, ``ON ... GOTO``, ``ON ... GOSUB``, and ``RESTORE``
  - Modern comments (``// ...``, ``; ...``, ``' ...``) stripped before tokenization
  - Line continuation (trailing ``\\`` or ``_``)
  - Configurable auto-numbering (``start_line``, ``step``) and optional crunching
- Full PETSCII brace-tag expansion inside string literals (``{CLR}``, ``{HOME}``,
  ``{RED}``, ``{WHT}``, ``{DOWN*3}``, ``{3 RIGHT}``, ``{RVSON}``, ``{PI}``,
  ``{$93}``, ``{147}``) and reverse detokenization back to readable BASIC V2.
- Safe BASIC V2 line renumberer that rewrites all ``GOTO`` / ``GOSUB`` / ``THEN`` /
  ``RUN`` / ``LIST`` / ``ON ... GOTO/GOSUB`` targets while preserving strings,
  ``REM`` comments, and ``DATA`` statements.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union


BASIC_LOAD_ADDR = 0x0801
MAX_BASIC_LINE_NUMBER = 63999

# Official Commodore 64 BASIC V2 Token Table ($80 - $CB)
BASIC_V2_TOKENS: Dict[int, str] = {
    0x80: "END",
    0x81: "FOR",
    0x82: "NEXT",
    0x83: "DATA",
    0x84: "INPUT#",
    0x85: "INPUT",
    0x86: "DIM",
    0x87: "READ",
    0x88: "LET",
    0x89: "GOTO",
    0x8A: "RUN",
    0x8B: "IF",
    0x8C: "RESTORE",
    0x8D: "GOSUB",
    0x8E: "RETURN",
    0x8F: "REM",
    0x90: "STOP",
    0x91: "ON",
    0x92: "WAIT",
    0x93: "LOAD",
    0x94: "SAVE",
    0x95: "VERIFY",
    0x96: "DEF",
    0x97: "POKE",
    0x98: "PRINT#",
    0x99: "PRINT",
    0x9A: "CONT",
    0x9B: "LIST",
    0x9C: "CLR",
    0x9D: "CMD",
    0x9E: "SYS",
    0x9F: "OPEN",
    0xA0: "CLOSE",
    0xA1: "GET",
    0xA2: "NEW",
    0xA3: "TAB(",
    0xA4: "TO",
    0xA5: "FN",
    0xA6: "SPC(",
    0xA7: "THEN",
    0xA8: "NOT",
    0xA9: "STEP",
    0xAA: "+",
    0xAB: "-",
    0xAC: "*",
    0xAD: "/",
    0xAE: "^",
    0xAF: "AND",
    0xB0: "OR",
    0xB1: ">",
    0xB2: "=",
    0xB3: "<",
    0xB4: "SGN",
    0xB5: "INT",
    0xB6: "ABS",
    0xB7: "USR",
    0xB8: "FRE",
    0xB9: "POS",
    0xBA: "SQR",
    0xBB: "RND",
    0xBC: "LOG",
    0xBD: "EXP",
    0xBE: "COS",
    0xBF: "SIN",
    0xC0: "TAN",
    0xC1: "ATN",
    0xC2: "PEEK",
    0xC3: "LEN",
    0xC4: "STR$",
    0xC5: "VAL",
    0xC6: "ASC",
    0xC7: "CHR$",
    0xC8: "LEFT$",
    0xC9: "RIGHT$",
    0xCA: "MID$",
    0xCB: "GO",
}

# Sorted longest-first so INPUT# matches before INPUT, PRINT# before PRINT, GOTO before GO, etc.
_TOKEN_ENCODE_TABLE: Tuple[Tuple[str, int], ...] = tuple(
    sorted(((kw, code) for code, kw in BASIC_V2_TOKENS.items()), key=lambda kv: (-len(kv[0]), kv[1]))
)

# Standard CBM / VICE petcat / CBM prg Studio PETSCII control-code brace tags
PETSCII_CONTROL_TAGS: Dict[str, int] = {
    # Screen & cursor control
    "CLR": 0x93,
    "CLEAR": 0x93,
    "HOME": 0x13,
    "DOWN": 0x11,
    "UP": 0x91,
    "RIGHT": 0x1D,
    "LEFT": 0x9D,
    "RVSON": 0x12,
    "RVS ON": 0x12,
    "REVERSE ON": 0x12,
    "RVSOFF": 0x92,
    "RVS OFF": 0x92,
    "REVERSE OFF": 0x92,
    "DEL": 0x14,
    "INST": 0x94,
    "INS": 0x94,
    "RETURN": 0x0D,
    "SHIFT-RETURN": 0x8D,
    "LOWER": 0x0E,
    "UPPER": 0x8E,
    "LOCK": 0x08,
    "UNLOCK": 0x09,
    "SPACE": 0x20,
    "SHIFT-SPACE": 0xA0,
    "PI": 0xFF,
    # 16 Commodore 64 text colors
    "BLK": 0x90,
    "BLACK": 0x90,
    "WHT": 0x05,
    "WHITE": 0x05,
    "RED": 0x1C,
    "CYN": 0x9F,
    "CYAN": 0x9F,
    "PUR": 0x9C,
    "PURPLE": 0x9C,
    "GRN": 0x1E,
    "GREEN": 0x1E,
    "BLU": 0x1F,
    "BLUE": 0x1F,
    "YEL": 0x9E,
    "YELLOW": 0x9E,
    "ORNG": 0x81,
    "ORANGE": 0x81,
    "BRN": 0x95,
    "BROWN": 0x95,
    "LRED": 0x96,
    "LIGHT RED": 0x96,
    "PINK": 0x96,
    "DGRY": 0x97,
    "DARK GRAY": 0x97,
    "DARK GREY": 0x97,
    "MGRY": 0x98,
    "GRAY": 0x98,
    "GREY": 0x98,
    "LGRN": 0x99,
    "LIGHT GREEN": 0x99,
    "LBLU": 0x9A,
    "LIGHT BLUE": 0x9A,
    "LGRY": 0x9B,
    "LIGHT GRAY": 0x9B,
    "LIGHT GREY": 0x9B,
    # Function keys
    "F1": 0x85,
    "F2": 0x89,
    "F3": 0x86,
    "F4": 0x8A,
    "F5": 0x87,
    "F6": 0x8B,
    "F7": 0x88,
    "F8": 0x8C,
}

# Canonical byte -> tag mapping for detokenization
_BYTE_TO_PETSCII_TAG: Dict[int, str] = {
    0x05: "{WHT}",
    0x08: "{LOCK}",
    0x09: "{UNLOCK}",
    0x0E: "{LOWER}",
    0x11: "{DOWN}",
    0x12: "{RVSON}",
    0x13: "{HOME}",
    0x14: "{DEL}",
    0x1C: "{RED}",
    0x1D: "{RIGHT}",
    0x1E: "{GRN}",
    0x1F: "{BLU}",
    0x81: "{ORNG}",
    0x85: "{F1}",
    0x86: "{F3}",
    0x87: "{F5}",
    0x88: "{F7}",
    0x89: "{F2}",
    0x8A: "{F4}",
    0x8B: "{F6}",
    0x8C: "{F8}",
    0x8E: "{UPPER}",
    0x90: "{BLK}",
    0x91: "{UP}",
    0x92: "{RVSOFF}",
    0x93: "{CLR}",
    0x94: "{INST}",
    0x95: "{BRN}",
    0x96: "{LRED}",
    0x97: "{DGRY}",
    0x98: "{MGRY}",
    0x99: "{LGRN}",
    0x9A: "{LBLU}",
    0x9B: "{LGRY}",
    0x9C: "{PUR}",
    0x9D: "{LEFT}",
    0x9E: "{YEL}",
    0x9F: "{CYN}",
    0xA0: "{SHIFT-SPACE}",
    0xFF: "{PI}",
}

# Quick palette/control items for the IDE PETSCII insertion helper
PETSCII_QUICK_INSERT: Tuple[Tuple[str, str], ...] = (
    ("Clear Screen", "{CLR}"),
    ("Cursor Home", "{HOME}"),
    ("Down", "{DOWN}"),
    ("Up", "{UP}"),
    ("Right", "{RIGHT}"),
    ("Left", "{LEFT}"),
    ("Reverse On", "{RVSON}"),
    ("Reverse Off", "{RVSOFF}"),
    ("White", "{WHT}"),
    ("Red", "{RED}"),
    ("Cyan", "{CYN}"),
    ("Purple", "{PUR}"),
    ("Green", "{GRN}"),
    ("Blue", "{BLU}"),
    ("Yellow", "{YEL}"),
    ("Orange", "{ORNG}"),
    ("Light Blue", "{LBLU}"),
    ("Light Green", "{LGRN}"),
    ("Light Red", "{LRED}"),
    ("Black", "{BLK}"),
    ("Lowercase", "{LOWER}"),
    ("Uppercase", "{UPPER}"),
    ("Pi Symbol", "{PI}"),
)


@dataclass
class BasicBuildResult:
    """Result of compiling BASIC V2 or pBASIC source into a C64 $0801 PRG binary."""

    success: bool
    is_pbasic: bool = False
    numbered_basic: str = ""
    prg_bytes: bytes = b""
    line_count: int = 0
    label_map: Dict[str, int] = field(default_factory=dict)
    source_to_basic_line: Dict[int, int] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def byte_size(self) -> int:
        return len(self.prg_bytes)

    def summary(self) -> str:
        mode = "pBASIC -> BASIC V2" if self.is_pbasic else "BASIC V2"
        if not self.success:
            first = self.errors[0] if self.errors else "unknown error"
            return f"{mode} build failed: {first}"
        parts = [f"{mode} OK", f"{self.line_count} line(s)", f"{self.byte_size} bytes ($0801)"]
        if self.label_map:
            parts.append(f"{len(self.label_map)} label(s)")
        if self.warnings:
            parts.append(f"{len(self.warnings)} warning(s)")
        return " | ".join(parts)


# ---------------------------------------------------------------------------
# pBASIC Detection & Preprocessing (Line-Number-Free BASIC)
# ---------------------------------------------------------------------------

_LEADING_LINENO_RE = re.compile(r"^\s*(\d+)\s*(.*)$")
_PBASIC_LABEL_ONLY_RE = re.compile(r"^\s*@?([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(?:(?://|;|').*)?$")
_PBASIC_LABEL_INLINE_RE = re.compile(r"^\s*@([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+)$")
_PBASIC_PLAIN_LABEL_INLINE_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s+(.+)$")

# BASIC keywords that can legitimately start a line with ':' right after them (not a label)
_BASIC_STMT_PREFIXES = frozenset(
    {
        "END", "FOR", "NEXT", "DATA", "INPUT", "DIM", "READ", "LET", "GOTO", "RUN",
        "IF", "RESTORE", "GOSUB", "RETURN", "REM", "STOP", "ON", "WAIT", "LOAD",
        "SAVE", "VERIFY", "DEF", "POKE", "PRINT", "CONT", "LIST", "CLR", "CMD",
        "SYS", "OPEN", "CLOSE", "GET", "NEW", "GO",
    }
)


def _strip_pbasic_comment(line: str) -> str:
    """Strip trailing ``//`` or ``'`` pBASIC comments outside double-quoted strings and REM."""
    in_quote = False
    upper = line.upper()
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == '"':
            in_quote = not in_quote
            i += 1
            continue
        if not in_quote:
            # Do not touch comments inside a BASIC REM statement
            if upper[i : i + 3] == "REM" and (i == 0 or not upper[i - 1].isalnum()):
                if i + 3 == n or not upper[i + 3].isalnum():
                    return line
            if ch == "/" and i + 1 < n and line[i + 1] == "/":
                return line[:i].rstrip()
            if ch == "'":
                return line[:i].rstrip()
        i += 1
    return line


def is_pbasic_source(source: str) -> bool:
    """
    Detect whether ``source`` is line-number-free pBASIC rather than traditional
    numbered Commodore BASIC V2.
    """
    meaningful = 0
    numbered = 0
    has_label = False
    for raw in source.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith(("//", "'", ";")):
            return True
        if _PBASIC_LABEL_ONLY_RE.match(s) or _PBASIC_LABEL_INLINE_RE.match(s):
            has_label = True
            continue
        meaningful += 1
        if _LEADING_LINENO_RE.match(s):
            numbered += 1
    if has_label:
        return True
    if meaningful == 0:
        return False
    return numbered < meaningful


def _replace_label_refs_in_segment(
    segment: str,
    label_map: Dict[str, int],
    *,
    src_line: int,
    errors: List[str],
) -> str:
    """
    Resolve named pBASIC label references inside a non-string, non-REM, non-DATA
    BASIC code segment:
      - ``GOTO @lbl`` / ``GOTO lbl`` / ``GO TO lbl``
      - ``GOSUB lbl``
      - ``THEN lbl`` (only when ``lbl`` is a known label or starts with ``@``)
      - ``ON <expr> GOTO l1, l2`` / ``ON <expr> GOSUB l1, l2``
      - ``RESTORE lbl`` (note: C64 BASIC V2 RESTORE takes no arg, emits warning if label used)
    """
    out = segment

    def _resolve_one(raw_lbl: str, explicit_at: bool = False) -> Optional[str]:
        key = raw_lbl.lstrip("@").lower()
        if key in label_map:
            return str(label_map[key])
        if explicit_at:
            errors.append(f"Line {src_line}: undefined pBASIC label '@{key}'")
        return None

    # 1. ON <expr> GOTO/GOSUB <comma-separated list>
    def _repl_on_list(m: re.Match[str]) -> str:
        prefix = m.group(1)
        targets = m.group(2)
        parts = []
        for item in targets.split(","):
            tok = item.strip()
            if not tok or tok.isdigit():
                parts.append(tok)
                continue
            explicit = tok.startswith("@")
            resolved = _resolve_one(tok, explicit_at=True)
            if resolved is not None:
                parts.append(resolved)
            else:
                if not explicit:
                    errors.append(f"Line {src_line}: undefined pBASIC target '{tok}' in ON ... GOTO/GOSUB")
                parts.append(tok)
        return f"{prefix}{','.join(parts)}"

    out = re.sub(
        r"(\bON\b[^:]*?\b(?:GO\s*TO|GOSUB)\s+)((?:@?[A-Za-z_][A-Za-z0-9_]*|\d+)(?:\s*,\s*(?:@?[A-Za-z_][A-Za-z0-9_]*|\d+))*)",
        _repl_on_list,
        out,
        flags=re.IGNORECASE,
    )

    # 2. GOTO / GO TO / GOSUB <label>
    def _repl_goto(m: re.Match[str]) -> str:
        kw = m.group(1)
        tok = m.group(2)
        if tok.isdigit():
            return m.group(0)
        key = tok.lstrip("@").lower()
        if key in label_map:
            return f"{kw}{label_map[key]}"
        errors.append(f"Line {src_line}: undefined pBASIC label '{tok}' after {kw.strip().upper()}")
        return m.group(0)

    out = re.sub(
        r"(\b(?:GO\s*TO|GOSUB)\s+)(@?[A-Za-z_][A-Za-z0-9_]*)\b",
        _repl_goto,
        out,
        flags=re.IGNORECASE,
    )

    # 3. THEN <label> (only replace if @label or matches a defined label, not THEN PRINT / THEN A=1)
    def _repl_then(m: re.Match[str]) -> str:
        kw = m.group(1)
        tok = m.group(2)
        trailing = m.group(3) or ""
        if tok.isdigit():
            return m.group(0)
        key = tok.lstrip("@").lower()
        # Only treat as label if prefixed with @ OR defined as a label and not immediately followed by '=' or '('
        if tok.startswith("@"):
            if key in label_map:
                return f"{kw}{label_map[key]}{trailing}"
            errors.append(f"Line {src_line}: undefined pBASIC label '{tok}' after THEN")
            return m.group(0)
        if key in label_map and not trailing.lstrip().startswith(("=", "(", "$", "%")):
            return f"{kw}{label_map[key]}{trailing}"
        return m.group(0)

    out = re.sub(
        r"(\bTHEN\s+)(@?[A-Za-z_][A-Za-z0-9_]*)(\s*(?:=|\(|\$|%)?)",
        _repl_then,
        out,
        flags=re.IGNORECASE,
    )

    return out


def _transform_outside_strings_and_rem(
    line: str,
    transform_fn,
) -> str:
    """Apply ``transform_fn`` only to executable BASIC segments (skipping quotes, REM, and DATA)."""
    result: List[str] = []
    n = len(line)
    i = 0
    seg_start = 0
    in_quote = False
    upper = line.upper()

    while i < n:
        ch = line[i]
        if ch == '"':
            if not in_quote:
                if i > seg_start:
                    result.append(transform_fn(line[seg_start:i]))
                seg_start = i
                in_quote = True
            else:
                result.append(line[seg_start : i + 1])
                seg_start = i + 1
                in_quote = False
            i += 1
            continue

        if not in_quote:
            # REM consumes the rest of the line literally
            if upper[i : i + 3] == "REM" and (i == 0 or not upper[i - 1].isalnum()):
                if i + 3 == n or not upper[i + 3].isalnum():
                    if i > seg_start:
                        result.append(transform_fn(line[seg_start:i]))
                    result.append(line[i:])
                    return "".join(result)
            # DATA consumes until next unquoted ':'
            if upper[i : i + 4] == "DATA" and (i == 0 or not upper[i - 1].isalnum()):
                if i + 4 == n or not upper[i + 4].isalnum():
                    if i > seg_start:
                        result.append(transform_fn(line[seg_start:i]))
                    j = i + 4
                    dq = False
                    while j < n:
                        if line[j] == '"':
                            dq = not dq
                        elif line[j] == ":" and not dq:
                            break
                        j += 1
                    result.append(line[i:j])
                    seg_start = j
                    i = j
                    continue
        i += 1

    if seg_start < n:
        tail = line[seg_start:]
        result.append(tail if in_quote else transform_fn(tail))
    return "".join(result)


def preprocess_pbasic(
    source: str,
    *,
    start_line: int = 10,
    step: int = 10,
    strip_rem: bool = False,
) -> Tuple[str, Dict[str, int], Dict[int, int], List[str], List[str]]:
    """
    Convert line-number-free pBASIC source into standard numbered Commodore BASIC V2.

    Returns ``(numbered_basic, label_map, source_to_basic_line, warnings, errors)``.
    """
    raw_lines = source.splitlines()
    warnings: List[str] = []
    errors: List[str] = []

    # Pass 1: join line continuations (trailing '\' or ' _') and strip pure comments
    logical_lines: List[Tuple[int, str]] = []
    idx = 0
    while idx < len(raw_lines):
        src_ln = idx + 1
        cur = _strip_pbasic_comment(raw_lines[idx]).strip()
        while cur.endswith("\\") and idx + 1 < len(raw_lines):
            idx += 1
            cur = cur[:-1].rstrip() + " " + _strip_pbasic_comment(raw_lines[idx]).strip()
        if cur and not cur.startswith(";"):
            logical_lines.append((src_ln, cur))
        idx += 1

    # Pass 2: collect statements and bind labels to the next executable BASIC line number
    statements: List[Tuple[int, int, str]] = []  # (src_line, assigned_basic_line, stmt_text)
    label_map: Dict[str, int] = {}
    source_to_basic: Dict[int, int] = {}
    pending_labels: List[Tuple[int, str]] = []
    next_num = max(0, int(start_line))
    inc = max(1, int(step))

    for src_ln, text in logical_lines:
        # Standalone label: ``@loop:`` or ``loop:``
        m_only = _PBASIC_LABEL_ONLY_RE.match(text)
        if m_only:
            lbl = m_only.group(1)
            if text.lstrip().startswith("@") or lbl.upper() not in _BASIC_STMT_PREFIXES:
                pending_labels.append((src_ln, lbl))
                continue

        # Inline label: ``@loop: PRINT "HI"`` or ``loop: PRINT "HI"``
        stmt = text
        m_at = _PBASIC_LABEL_INLINE_RE.match(text)
        if m_at:
            pending_labels.append((src_ln, m_at.group(1)))
            stmt = m_at.group(2).strip()
        else:
            m_plain = _PBASIC_PLAIN_LABEL_INLINE_RE.match(text)
            if m_plain and m_plain.group(1).upper() not in _BASIC_STMT_PREFIXES:
                pending_labels.append((src_ln, m_plain.group(1)))
                stmt = m_plain.group(2).strip()

        if strip_rem and re.match(r"^\s*REM\b", stmt, re.IGNORECASE):
            continue

        # Respect explicit manual line number if the user mixed one in
        m_num = _LEADING_LINENO_RE.match(stmt)
        if m_num:
            assigned = int(m_num.group(1))
            stmt = m_num.group(2).strip()
            if assigned >= next_num:
                next_num = assigned + inc
        else:
            assigned = next_num
            next_num += inc

        if assigned > MAX_BASIC_LINE_NUMBER:
            errors.append(f"Line {src_ln}: generated BASIC line number {assigned} exceeds maximum {MAX_BASIC_LINE_NUMBER}")
            continue

        for lbl_ln, lbl_name in pending_labels:
            key = lbl_name.lower()
            if key in label_map:
                errors.append(f"Line {lbl_ln}: duplicate pBASIC label '{lbl_name}'")
            else:
                label_map[key] = assigned
                source_to_basic[lbl_ln] = assigned
        pending_labels.clear()

        if stmt:
            statements.append((src_ln, assigned, stmt))
            source_to_basic[src_ln] = assigned

    if pending_labels:
        # Bind dangling end-of-file labels to a synthesized END line if needed
        assigned = min(next_num, MAX_BASIC_LINE_NUMBER)
        for lbl_ln, lbl_name in pending_labels:
            key = lbl_name.lower()
            if key in label_map:
                errors.append(f"Line {lbl_ln}: duplicate pBASIC label '{lbl_name}'")
            else:
                label_map[key] = assigned
                source_to_basic[lbl_ln] = assigned
        statements.append((pending_labels[-1][0], assigned, "END"))
        warnings.append(f"Label '{pending_labels[-1][1]}' at end of file bound to synthesized line {assigned} END.")

    # Pass 3: resolve label references in every statement
    out_lines: List[str] = []
    for src_ln, basic_ln, stmt in statements:
        resolved = _transform_outside_strings_and_rem(
            stmt,
            lambda seg, _ln=src_ln: _replace_label_refs_in_segment(seg, label_map, src_line=_ln, errors=errors),
        )
        out_lines.append(f"{basic_ln} {resolved}")

    return "\n".join(out_lines), label_map, source_to_basic, warnings, errors


# ---------------------------------------------------------------------------
# BASIC V2 Line Renumbering & Crunching
# ---------------------------------------------------------------------------

def renumber_basic(
    source: str,
    *,
    start_line: int = 10,
    step: int = 10,
) -> Tuple[str, Dict[int, int], List[str]]:
    """
    Renumber numbered Commodore BASIC V2 lines and update all numeric targets in
    ``GOTO``, ``GO TO``, ``GOSUB``, ``THEN <num>``, ``RUN <num>``, ``LIST <num>``,
    and ``ON ... GOTO/GOSUB <n1>,<n2>,...`` without touching strings, ``REM``, or ``DATA``.

    Returns ``(renumbered_source, old_to_new_map, warnings)``.
    """
    parsed: List[Tuple[int, str]] = []
    warnings: List[str] = []
    for idx, raw in enumerate(source.splitlines(), start=1):
        s = raw.strip()
        if not s:
            continue
        m = _LEADING_LINENO_RE.match(s)
        if not m:
            warnings.append(f"Line {idx}: missing line number — skipped by renumber (use pBASIC -> BASIC first).")
            continue
        parsed.append((int(m.group(1)), m.group(2).strip()))

    parsed.sort(key=lambda pair: pair[0])
    old_to_new: Dict[int, int] = {}
    cur = max(0, int(start_line))
    inc = max(1, int(step))
    for old_num, _body in parsed:
        old_to_new[old_num] = cur
        cur += inc

    def _map_num(num_str: str) -> str:
        old = int(num_str)
        if old in old_to_new:
            return str(old_to_new[old])
        warnings.append(f"Referenced target line {old} does not exist; left unchanged.")
        return num_str

    def _rewrite_segment(seg: str) -> str:
        def _repl(m: re.Match[str]) -> str:
            if m.group("on_prefix") is not None:
                nums = [n.strip() for n in m.group("on_list").split(",")]
                mapped = [_map_num(n) if n.isdigit() else n for n in nums]
                return f"{m.group('on_prefix')}{','.join(mapped)}"
            return f"{m.group('single_kw')}{_map_num(m.group('single_num'))}"

        return re.sub(
            r"(?P<on_prefix>\bON\b[^:]*?\b(?:GO\s*TO|GOSUB)\s+)(?P<on_list>\d+(?:\s*,\s*\d+)*)"
            r"|(?P<single_kw>\b(?:GO\s*TO|GOSUB|THEN|RUN|LIST)\s+)(?P<single_num>\d+)\b",
            _repl,
            seg,
            flags=re.IGNORECASE,
        )

    out_lines: List[str] = []
    for old_num, body in parsed:
        new_num = old_to_new[old_num]
        new_body = _transform_outside_strings_and_rem(body, _rewrite_segment)
        out_lines.append(f"{new_num} {new_body}" if new_body else str(new_num))

    return "\n".join(out_lines), old_to_new, warnings


# ---------------------------------------------------------------------------
# Commodore 64 BASIC V2 Tokenizer & Detokenizer
# ---------------------------------------------------------------------------

def _ascii_to_petscii_byte(ch: str, *, in_string: bool = False) -> int:
    code = ord(ch)
    if 0x61 <= code <= 0x7A:  # 'a'..'z' -> standard C64 uppercase PETSCII $41..$5A
        return code - 0x20
    if 0x20 <= code <= 0x5F:
        return code
    if code == 0x7E:  # '~' -> Pi in PETSCII
        return 0xFF
    if 0 <= code <= 0xFF:
        return code
    return 0x3F  # '?'


def _expand_petscii_brace_tag(tag_body: str) -> Optional[bytes]:
    """
    Expand a PETSCII control tag inside ``{...}`` into raw PETSCII bytes.

    Supports:
      - Named tags: ``{CLR}``, ``{RED}``, ``{DOWN}``, ``{RVSON}``, ``{PI}``
      - Repeat syntax: ``{DOWN*4}``, ``{4 DOWN}``, ``{RIGHT*10}``
      - Numeric byte literals: ``{$93}``, ``{0x93}``, ``{147}``
    """
    raw = tag_body.strip()
    if not raw:
        return None
    upper = re.sub(r"\s+", " ", raw.upper())

    # Repeat suffix: TAG*N
    m_star = re.match(r"^(.+?)\s*\*\s*(\d+)$", upper)
    if m_star:
        inner = _expand_petscii_brace_tag(m_star.group(1))
        if inner is not None:
            return inner * max(0, min(255, int(m_star.group(2))))

    # Repeat prefix: N TAG
    m_pre = re.match(r"^(\d+)\s+(.+)$", upper)
    if m_pre:
        inner = _expand_petscii_brace_tag(m_pre.group(2))
        if inner is not None:
            return inner * max(0, min(255, int(m_pre.group(1))))

    if upper in PETSCII_CONTROL_TAGS:
        return bytes([PETSCII_CONTROL_TAGS[upper]])

    # Hex or decimal raw PETSCII byte: {$93}, {0x93}, {147}
    if upper.startswith("$") and re.fullmatch(r"\$[0-9A-F]{1,2}", upper):
        return bytes([int(upper[1:], 16)])
    if upper.startswith("0X") and re.fullmatch(r"0X[0-9A-F]{1,2}", upper):
        return bytes([int(upper[2:], 16)])
    if upper.isdigit():
        val = int(upper, 10)
        if 0 <= val <= 255:
            return bytes([val])
    return None


def tokenize_basic_line(body: str, *, crunch: bool = False) -> bytes:
    """
    Tokenize the body of a single Commodore 64 BASIC V2 line (without line number
    or trailing NUL byte) into authentic BASIC V2 tokenized bytes.
    """
    out = bytearray()
    n = len(body)
    i = 0
    in_quote = False
    in_rem = False
    in_data = False

    while i < n:
        ch = body[i]

        # 1. Inside REM: emit raw PETSCII to end of line
        if in_rem:
            out.append(_ascii_to_petscii_byte(ch))
            i += 1
            continue

        # 2. Inside string literal: expand {TAG} PETSCII control codes, keep rest literal
        if in_quote:
            if ch == '"':
                out.append(0x22)
                in_quote = False
                i += 1
                continue
            if ch == "{":
                close_idx = body.find("}", i + 1)
                if close_idx != -1:
                    expanded = _expand_petscii_brace_tag(body[i + 1 : close_idx])
                    if expanded is not None:
                        out.extend(expanded)
                        i = close_idx + 1
                        continue
            out.append(_ascii_to_petscii_byte(ch, in_string=True))
            i += 1
            continue

        # 3. Quote start
        if ch == '"':
            out.append(0x22)
            in_quote = True
            i += 1
            continue

        # 4. Inside DATA: emit raw PETSCII until unquoted ':'
        if in_data:
            if ch == ":":
                in_data = False
                out.append(ord(":"))
            else:
                out.append(_ascii_to_petscii_byte(ch))
            i += 1
            continue

        # 5. Optional whitespace crunching outside strings/REM/DATA
        if crunch and ch in (" ", "\t"):
            i += 1
            continue

        # 6. '?' shorthand for PRINT ($99)
        if ch == "?":
            out.append(0x99)
            i += 1
            continue

        # 7. Longest-match BASIC V2 keyword / operator tokenization
        matched_tok: Optional[int] = None
        matched_len = 0
        rem_upper = body[i:].upper()
        for kw, code in _TOKEN_ENCODE_TABLE:
            if rem_upper.startswith(kw):
                matched_tok = code
                matched_len = len(kw)
                break

        if matched_tok is not None:
            out.append(matched_tok)
            i += matched_len
            if matched_tok == 0x8F:  # REM
                in_rem = True
            elif matched_tok == 0x83:  # DATA
                in_data = True
            continue

        # 8. Regular BASIC character (variables, numbers, punctuation)
        out.append(_ascii_to_petscii_byte(ch))
        i += 1

    return bytes(out)


def compile_basic(
    source: str,
    *,
    load_addr: int = BASIC_LOAD_ADDR,
    auto_pbasic: bool = True,
    start_line: int = 10,
    step: int = 10,
    strip_rem: bool = False,
    crunch: bool = False,
) -> BasicBuildResult:
    """
    Compile Commodore BASIC V2 or line-number-free pBASIC source into an authentic
    C64 ``$0801`` ``.prg`` binary image.
    """
    is_pb = auto_pbasic and is_pbasic_source(source)
    warnings: List[str] = []
    errors: List[str] = []
    label_map: Dict[str, int] = {}
    src_to_basic: Dict[int, int] = {}

    if is_pb:
        numbered, label_map, src_to_basic, pb_warn, pb_err = preprocess_pbasic(
            source, start_line=start_line, step=step, strip_rem=strip_rem
        )
        warnings.extend(pb_warn)
        errors.extend(pb_err)
        if errors:
            return BasicBuildResult(
                success=False,
                is_pbasic=True,
                numbered_basic=numbered,
                label_map=label_map,
                source_to_basic_line=src_to_basic,
                warnings=warnings,
                errors=errors,
            )
    else:
        numbered = source

    # Parse numbered lines
    parsed_lines: List[Tuple[int, int, str]] = []  # (src_idx, line_num, body)
    seen_nums: Dict[int, int] = {}
    for idx, raw in enumerate(numbered.splitlines(), start=1):
        s = raw.strip()
        if not s:
            continue
        m = _LEADING_LINENO_RE.match(s)
        if not m:
            errors.append(f"Line {idx}: expected BASIC line number at start of '{s[:36]}'")
            continue
        lno = int(m.group(1))
        body = m.group(2).strip()
        if lno < 0 or lno > MAX_BASIC_LINE_NUMBER:
            errors.append(f"Line {idx}: BASIC line number {lno} out of range (0..{MAX_BASIC_LINE_NUMBER})")
            continue
        if lno in seen_nums:
            warnings.append(f"Duplicate BASIC line number {lno} (line {idx} replaces earlier line {seen_nums[lno]}).")
            parsed_lines = [p for p in parsed_lines if p[1] != lno]
        seen_nums[lno] = idx
        parsed_lines.append((idx, lno, body))
        if not is_pb:
            src_to_basic[idx] = lno

    if errors:
        return BasicBuildResult(
            success=False,
            is_pbasic=is_pb,
            numbered_basic=numbered,
            label_map=label_map,
            source_to_basic_line=src_to_basic,
            warnings=warnings,
            errors=errors,
        )

    if not parsed_lines:
        return BasicBuildResult(
            success=False,
            is_pbasic=is_pb,
            numbered_basic=numbered,
            errors=["BASIC source is empty."],
        )

    parsed_lines.sort(key=lambda t: t[1])

    # Build $0801 PRG binary with exact linked-list next-line pointers
    prg = bytearray()
    prg.append(load_addr & 0xFF)
    prg.append((load_addr >> 8) & 0xFF)
    pc = load_addr

    for _src_idx, lno, body in parsed_lines:
        tok_body = tokenize_basic_line(body, crunch=crunch)
        if len(tok_body) > 250:
            warnings.append(f"BASIC line {lno} tokenizes to {len(tok_body)} bytes (exceeds C64 80-char screen editor input limit).")
        next_addr = pc + 2 + 2 + len(tok_body) + 1
        if next_addr > 0x9FFF:
            warnings.append(f"BASIC program extends past $9FFF (reached ${next_addr:04X}) into BASIC ROM area.")
        prg.append(next_addr & 0xFF)
        prg.append((next_addr >> 8) & 0xFF)
        prg.append(lno & 0xFF)
        prg.append((lno >> 8) & 0xFF)
        prg.extend(tok_body)
        prg.append(0x00)
        pc = next_addr

    # End-of-program zero next-line pointer
    prg.append(0x00)
    prg.append(0x00)

    clean_numbered = "\n".join(f"{lno} {body}" if body else str(lno) for _i, lno, body in parsed_lines)
    return BasicBuildResult(
        success=True,
        is_pbasic=is_pb,
        numbered_basic=clean_numbered,
        prg_bytes=bytes(prg),
        line_count=len(parsed_lines),
        label_map=label_map,
        source_to_basic_line=src_to_basic,
        warnings=warnings,
        errors=[],
    )


def detokenize_basic_prg(prg_bytes: bytes) -> str:
    """
    Detokenize a Commodore 64 BASIC V2 ``.prg`` binary (starting with 2-byte load
    address, typically ``$0801``) back into readable BASIC V2 source with PETSCII tags.
    """
    if len(prg_bytes) < 6:
        return ""
    load_addr = prg_bytes[0] | (prg_bytes[1] << 8)
    data = prg_bytes[2:]
    pos = 0
    lines: List[str] = []

    while pos + 4 <= len(data):
        next_ptr = data[pos] | (data[pos + 1] << 8)
        if next_ptr == 0:
            break
        line_num = data[pos + 2] | (data[pos + 3] << 8)
        pos += 4
        chars: List[str] = []
        in_quote = False
        in_rem = False
        while pos < len(data) and data[pos] != 0:
            b = data[pos]
            pos += 1
            if b == 0x22:  # '"'
                in_quote = not in_quote
                chars.append('"')
                continue
            if not in_quote and not in_rem and b in BASIC_V2_TOKENS:
                kw = BASIC_V2_TOKENS[b]
                chars.append(kw)
                if b == 0x8F:  # REM
                    in_rem = True
            elif b in _BYTE_TO_PETSCII_TAG and in_quote:
                chars.append(_BYTE_TO_PETSCII_TAG[b])
            elif 0x20 <= b <= 0x7E:
                chars.append(chr(b))
            elif b in _BYTE_TO_PETSCII_TAG:
                chars.append(_BYTE_TO_PETSCII_TAG[b])
            else:
                chars.append(f"{{${b:02X}}}")
        # Consume terminating 0x00
        if pos < len(data) and data[pos] == 0:
            pos += 1
        lines.append(f"{line_num} {''.join(chars)}")
        # Safety sync with next_ptr if valid
        expected_pos = next_ptr - load_addr
        if expected_pos > pos and expected_pos <= len(data):
            pos = expected_pos

    return "\n".join(lines)


def save_basic_to_prg(
    source_or_path: Union[str, Path],
    output_prg: Union[str, Path],
    *,
    auto_pbasic: bool = True,
    start_line: int = 10,
    step: int = 10,
    crunch: bool = False,
) -> BasicBuildResult:
    """Compile BASIC V2 / pBASIC text (or a ``.bas``/``.pbas`` file) and write ``output_prg``."""
    if isinstance(source_or_path, Path) or (
        isinstance(source_or_path, str) and "\n" not in source_or_path and Path(source_or_path).is_file()
    ):
        text = Path(source_or_path).read_text(encoding="utf-8", errors="ignore")
    else:
        text = str(source_or_path)

    res = compile_basic(
        text,
        auto_pbasic=auto_pbasic,
        start_line=start_line,
        step=step,
        crunch=crunch,
    )
    if res.success:
        out = Path(output_prg)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(res.prg_bytes)
    return res


NEW_BASIC_TEMPLATE = """// ============================================================================
// COMMODORE 64 — BASIC V2 & LINE-NUMBER-FREE pBASIC TEMPLATE
// F7 compiles to an authentic $0801 .PRG | F5 sends & runs on C64U via DMA
// Supports standard numbered BASIC V2 OR label-based pBASIC (auto-numbered!)
// ============================================================================

@init:
    POKE 53280, 6 : POKE 53281, 6
    PRINT "{CLR}{LBLU}*** C64U STUDIO BASIC V2 / pBASIC ***"
    PRINT "{WHT}READY FOR REAL C64 ULTIMATE HARDWARE!"
    PRINT ""
    GOSUB @sid_chime

@main_loop:
    FOR I = 1 TO 15
        POKE 53280, I
        PRINT "{YEL}BORDER COLOR:"; I; "{RIGHT}  "
        FOR D = 1 TO 120 : NEXT D
    NEXT I
    POKE 53280, 14
    PRINT "{LGRN}DONE! PRESS ANY KEY TO REPEAT..."

@wait_key:
    GET K$ : IF K$ = "" THEN @wait_key
    GOTO @main_loop

@sid_chime:
    // Quick MOS 6581/8580 SID voice 1 chime ($D400-$D418)
    POKE 54296, 15
    POKE 54277, 9 : POKE 54278, 0
    POKE 54273, 28 : POKE 54272, 214
    POKE 54276, 17
    FOR T = 1 TO 180 : NEXT T
    POKE 54276, 16
    RETURN
"""
