"""
Persistent Markdown Build Error Logger for C64U Studio & Bridge.

Appends every compilation, transpilation, and build-pipeline failure to a structured
Markdown file (``BUILD_ERRORS.md`` by default, overrideable via ``C64U_BUILD_ERROR_LOG``)
with automatic error categorization, failing line context, toolchain, and active AI model
metadata so recurring errors can be fed directly back into C64U Studio development.
"""

from __future__ import annotations

import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple, Union

from .env import get_app_root

_LOG_LOCK = threading.Lock()
_RECENT_LOCK = threading.Lock()
_LAST_LOGGED: Tuple[str, float] = ("", 0.0)

DEFAULT_ERROR_LOG_FILENAME = "BUILD_ERRORS.md"

_HEADER_MD = """# C64U Studio — Build Error Feedback Log

Automatically appended whenever a build, assembly, C compilation, Python-to-6502 transpilation,
or `build.py` asset step fails. Feed this log back into C64U Studio development to tighten
prompts, transpiler rules, linter checks, and toolchain templates over time.

---
"""

_LINE_PATTERNS = (
    re.compile(r"\bat\s+line\s+(\d+)\b", re.IGNORECASE),
    re.compile(r"\bline\s+(\d+)\b", re.IGNORECASE),
    re.compile(r":(\d+)(?::\d+)?\s*:\s*(?:error|fatal|warning)", re.IGNORECASE),
    re.compile(r"\((\d+)(?:,\s*\d+)?\)"),
)


def get_build_error_log_path() -> Optional[Path]:
    """
    Resolve the target Markdown build-error log path.

    - Respects ``C64U_BUILD_ERROR_LOG`` env var (`"off"` / `"0"` / `"false"` disables logging).
    - During pytest runs without an explicit ``C64U_BUILD_ERROR_LOG`` override, returns ``None``
      so automated test failures never pollute the repository's real ``BUILD_ERRORS.md``.
    - Otherwise defaults to ``<app_root>/BUILD_ERRORS.md``.
    """
    override = os.getenv("C64U_BUILD_ERROR_LOG")
    if override is not None:
        cleaned = override.strip()
        if not cleaned or cleaned.lower() in ("off", "0", "false", "none", "disabled"):
            return None
        return Path(cleaned).expanduser().resolve()

    if os.getenv("PYTEST_CURRENT_TEST"):
        return None

    return (get_app_root() / DEFAULT_ERROR_LOG_FILENAME).resolve()


def classify_build_error(error_text: str, stage: str = "") -> str:
    """Classify a compiler/assembler/transpiler failure into a concise feedback category."""
    low = f"{stage}\n{error_text}".lower()
    if "branch" in low and ("out of range" in low or "too far" in low or "relative" in low):
        return "branch_out_of_range"
    if any(k in low for k in ("unknown symbol", "undefined symbol", "value not defined", "undeclared", "unresolved")):
        return "undefined_symbol"
    if any(k in low for k in ("overlap", "memory segment", "out of memory", "segment overflow")):
        return "memory_overlap"
    if any(k in low for k in ("zero page", "zeropage")):
        return "zero_page_error"
    if any(k in low for k in ("illegal instruction", "unknown mnemonic", "invalid addressing", "addressing mode")):
        return "invalid_6502_instruction"
    if any(k in low for k in ("not found", "no such file", "filenotfounderror", "not installed", "java")):
        return "toolchain_or_missing_file"
    if "transpil" in low or "syntaxerror" in low:
        return "transpiler_or_syntax"
    if "syntax" in low or "parse" in low or "unexpected token" in low or re.search(r"\bexpected\b", low):
        return "syntax_error"
    if "oscar64" in low or "cc65" in low or "cl65" in low:
        return "c_compiler_error"
    if "build.py" in low or "asset" in low:
        return "asset_or_manifest_error"
    return "build_error"


def extract_error_line_number(error_text: str) -> Optional[int]:
    """Extract the first 1-based line number referenced in compiler diagnostics, if present."""
    for pat in _LINE_PATTERNS:
        m = pat.search(error_text or "")
        if m:
            try:
                n = int(m.group(1))
                if n > 0:
                    return n
            except ValueError:
                continue
    return None


def _extract_source_snippet(
    *,
    source_path: Optional[Path] = None,
    source_text: Optional[str] = None,
    line_no: Optional[int] = None,
    radius: int = 4,
) -> Optional[str]:
    text = source_text
    if text is None and source_path is not None and source_path.is_file():
        try:
            text = source_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None
    if not text or line_no is None:
        return None
    lines = text.splitlines()
    if not lines or line_no < 1 or line_no > len(lines):
        return None
    start = max(1, line_no - radius)
    end = min(len(lines), line_no + radius)
    out = []
    for idx in range(start, end + 1):
        marker = ">>" if idx == line_no else "  "
        out.append(f"{marker} {idx:4d} | {lines[idx - 1]}")
    return "\n".join(out)


def append_build_error(
    stage: str,
    error_detail: str,
    *,
    language: str = "asm",
    assembler: Optional[str] = None,
    source_path: Optional[Union[str, Path]] = None,
    source_text: Optional[str] = None,
    ai_provider: Optional[str] = None,
    ai_model: Optional[str] = None,
    ai_effort: Optional[str] = None,
    log_path: Optional[Union[str, Path]] = None,
) -> Optional[Path]:
    """
    Append a structured build-error entry to the Markdown feedback log.

    Returns the path written to, or ``None`` if logging is disabled or deduplicated.
    """
    target = Path(log_path).resolve() if log_path is not None else get_build_error_log_path()
    if target is None:
        return None

    detail = (error_detail or "Unknown build error.").strip()
    if len(detail) > 6000:
        detail = detail[:5950] + "\n... [truncated]"

    src_p = Path(source_path).resolve() if source_path else None
    src_display = str(src_p) if src_p else "(unsaved buffer)"

    # Deduplicate identical error bursts within 3 seconds (e.g., CrossCompiler + Studio handler)
    dedup_key = f"{src_display}|{detail[:400]}"
    now_mono = time.monotonic()
    with _RECENT_LOCK:
        global _LAST_LOGGED
        prev_key, prev_ts = _LAST_LOGGED
        if prev_key == dedup_key and (now_mono - prev_ts) < 3.0:
            return target
        _LAST_LOGGED = (dedup_key, now_mono)

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    category = classify_build_error(detail, stage=stage)
    err_line = extract_error_line_number(detail)
    snippet = _extract_source_snippet(source_path=src_p, source_text=source_text, line_no=err_line)

    meta_rows = [
        f"- **Timestamp**: `{ts}`",
        f"- **Stage**: `{stage}`",
        f"- **Category**: `{category}`",
        f"- **Language**: `{language}`" + (f" | **Toolchain**: `{assembler}`" if assembler else ""),
        f"- **File**: `{src_display}`" + (f" (line `{err_line}`)" if err_line else ""),
    ]
    if ai_provider or ai_model:
        ai_parts = []
        if ai_provider:
            ai_parts.append(ai_provider)
        if ai_model:
            ai_parts.append(f"model={ai_model}")
        if ai_effort:
            ai_parts.append(f"effort={ai_effort}")
        meta_rows.append(f"- **AI Context**: `{' | '.join(ai_parts)}`")

    entry_lines = [
        "",
        f"## [{ts}] {stage} — `{category}`",
        *meta_rows,
        "",
        "### Diagnostics",
        "```text",
        detail,
        "```",
    ]
    if snippet:
        fence = "python" if language in ("py", "def") else ("c" if language == "c" else "asm")
        entry_lines.extend(
            [
                "",
                f"### Source Context (around line {err_line})",
                f"```{fence}",
                snippet,
                "```",
            ]
        )
    entry_lines.append("\n---\n")
    payload = "\n".join(entry_lines)

    with _LOG_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        needs_header = (not target.exists()) or target.stat().st_size == 0
        with target.open("a", encoding="utf-8", newline="\n") as fh:
            if needs_header:
                fh.write(_HEADER_MD)
            fh.write(payload)

    return target
