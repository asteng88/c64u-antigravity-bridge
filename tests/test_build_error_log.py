"""Tests for persistent Markdown build-error logging (BUILD_ERRORS.md)."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from unittest.mock import patch

import pytest

from c64u_bridge.c64_studio import C64StudioApp, CompileErrorFixModal
from c64u_bridge.compiler import CompilationResult, CrossCompiler
from c64u_bridge.error_log import (
    _RECENT_LOCK,
    append_build_error,
    classify_build_error,
    extract_error_line_number,
    get_build_error_log_path,
)
import c64u_bridge.error_log as error_log_mod


@pytest.fixture(autouse=True)
def _reset_error_log_dedup():
    """Clear burst deduplication state between tests."""
    with _RECENT_LOCK:
        error_log_mod._LAST_LOGGED = ("", 0.0)
    yield
    with _RECENT_LOCK:
        error_log_mod._LAST_LOGGED = ("", 0.0)


@pytest.fixture(scope="module")
def tk_root():
    """Reuse Tk root without destroying it (Python 3.14 Windows Tk safety)."""
    root = getattr(tk, "_default_root", None)
    if root is None:
        root = tk.Tk()
    root.withdraw()
    yield root


def test_get_build_error_log_path_guard_and_overrides(monkeypatch, tmp_path):
    monkeypatch.delenv("C64U_BUILD_ERROR_LOG", raising=False)
    # Under pytest, default logging is suppressed so repo BUILD_ERRORS.md stays clean.
    assert get_build_error_log_path() is None

    custom = tmp_path / "feedback" / "BUILD_ERRORS.md"
    monkeypatch.setenv("C64U_BUILD_ERROR_LOG", str(custom))
    assert get_build_error_log_path() == custom.resolve()

    for disabled in ("off", "0", "false", "none", "disabled", "  "):
        monkeypatch.setenv("C64U_BUILD_ERROR_LOG", disabled)
        assert get_build_error_log_path() is None

    # Outside pytest, defaults to <app_root>/BUILD_ERRORS.md
    monkeypatch.delenv("C64U_BUILD_ERROR_LOG", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    default_path = get_build_error_log_path()
    assert default_path is not None
    assert default_path.name == "BUILD_ERRORS.md"


@pytest.mark.parametrize(
    ("detail", "stage", "expected"),
    [
        ("Error: Branch out of range at line 42", "6502 ASM COMPILE", "branch_out_of_range"),
        ("Error: Unknown symbol 'player_x' at line 10", "KICKASS COMPILE", "undefined_symbol"),
        ("Memory segment overlap at $2000", "KICKASS COMPILE", "memory_overlap"),
        ("Zero page address overflow", "KICKASS COMPILE", "zero_page_error"),
        ("Illegal instruction 'mov' at line 5", "KICKASS COMPILE", "invalid_6502_instruction"),
        ("Source file not found: missing.asm", "CROSS-COMPILER SOURCE CHECK", "toolchain_or_missing_file"),
        ("SyntaxError: invalid syntax at line 3", "PYTHON → 6502 TRANSPILE", "transpiler_or_syntax"),
        ("Parse error: expected ';' at line 8", "C COMPILE", "syntax_error"),
        ("oscar64 fatal internal codegen failure", "C / OSCAR64 COMPILE", "c_compiler_error"),
        ("asset sprite sheet failed during build.py", "BUILD.PY COMPILE", "asset_or_manifest_error"),
        ("Something unexpected exploded", "CUSTOM STAGE", "build_error"),
    ],
)
def test_classify_build_error(detail, stage, expected):
    assert classify_build_error(detail, stage=stage) == expected


def test_extract_error_line_number():
    assert extract_error_line_number("Error: Unknown symbol 'foo' at line 17, column 5") == 17
    assert extract_error_line_number("main.c:29:4: error: undeclared identifier") == 29
    assert extract_error_line_number("game.asm(12): branch too far") == 12
    assert extract_error_line_number("No line number here") is None


def test_append_build_error_creates_appends_snippets_and_deduplicates(tmp_path):
    log_file = tmp_path / "BUILD_ERRORS.md"
    src_file = tmp_path / "demo.asm"
    src_text = "\n".join(
        [
            "BasicUpstart2(start)",
            "* = $0810",
            "start:",
            "    lda missing_symbol",
            "    sta $d020",
            "    rts",
        ]
    )
    src_file.write_text(src_text, encoding="utf-8")

    # First error creates the file with header, metadata, diagnostics, and source snippet
    written = append_build_error(
        "6502 ASM COMPILE",
        "Error: Unknown symbol 'missing_symbol' at line 4, column 9",
        language="asm",
        assembler="kickass",
        source_path=src_file,
        ai_provider="agy",
        ai_model="gemini-3.1-pro-high",
        ai_effort="high",
        log_path=log_file,
    )
    assert written == log_file.resolve()
    text1 = log_file.read_text(encoding="utf-8")
    assert "# C64U Studio — Build Error Feedback Log" in text1
    assert "`undefined_symbol`" in text1
    assert "`agy | model=gemini-3.1-pro-high | effort=high`" in text1
    assert ">>    4 |     lda missing_symbol" in text1
    assert text1.count("### Diagnostics") == 1

    # Immediate duplicate burst is deduplicated
    append_build_error(
        "6502 ASM COMPILE",
        "Error: Unknown symbol 'missing_symbol' at line 4, column 9",
        language="asm",
        assembler="kickass",
        source_path=src_file,
        log_path=log_file,
    )
    assert log_file.read_text(encoding="utf-8").count("### Diagnostics") == 1

    # A second distinct error is appended (header not duplicated)
    append_build_error(
        "6502 ASM COMPILE",
        "Error: Branch out of range at line 5",
        language="asm",
        assembler="kickass",
        source_path=src_file,
        log_path=log_file,
    )
    text2 = log_file.read_text(encoding="utf-8")
    assert text2.count("# C64U Studio — Build Error Feedback Log") == 1
    assert text2.count("### Diagnostics") == 2
    assert "`branch_out_of_range`" in text2


def test_cross_compiler_logs_failures_and_respects_log_errors_flag(monkeypatch, tmp_path):
    log_file = tmp_path / "compiler_errors.md"
    monkeypatch.setenv("C64U_BUILD_ERROR_LOG", str(log_file))

    compiler = CrossCompiler()

    # 1. Missing source file logs failure
    missing = tmp_path / "does_not_exist.asm"
    res_missing = compiler.compile(missing)
    assert not res_missing.success
    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")
    assert "Source file not found" in content
    assert "`toolchain_or_missing_file`" in content

    # 2. Failed KickAssembler run logs diagnostics + source snippet
    bad_asm = tmp_path / "bad.asm"
    bad_asm.write_text("BasicUpstart2(start)\nstart:\n    lda nope\n", encoding="utf-8")
    fake_fail = CompilationResult(
        success=False,
        output_prg=None,
        stdout="",
        stderr="Error: Unknown symbol 'nope' at line 3",
        error_message="Error: Unknown symbol 'nope' at line 3",
    )
    with patch.object(CrossCompiler, "_compile_kickass", return_value=fake_fail):
        res_fail = compiler.compile(bad_asm, assembler="kickass")
    assert not res_fail.success
    content = log_file.read_text(encoding="utf-8")
    assert content.count("### Diagnostics") == 2
    assert ">>    3 |     lda nope" in content

    # 3. CrossCompiler(log_errors=False) suppresses compiler-level logging
    quiet_compiler = CrossCompiler(log_errors=False)
    fake_fail2 = CompilationResult(
        success=False,
        output_prg=None,
        stdout="",
        stderr="Error: Branch out of range at line 2",
        error_message="Error: Branch out of range at line 2",
    )
    with patch.object(CrossCompiler, "_compile_kickass", return_value=fake_fail2):
        res_quiet = quiet_compiler.compile(bad_asm, assembler="kickass")
    assert not res_quiet.success
    assert log_file.read_text(encoding="utf-8").count("### Diagnostics") == 2


def test_studio_handle_compile_failure_appends_markdown_log(tk_root, monkeypatch, tmp_path):
    log_file = tmp_path / "studio_errors.md"
    monkeypatch.setenv("C64U_BUILD_ERROR_LOG", str(log_file))

    src_file = tmp_path / "ship.asm"
    src_text = "BasicUpstart2(main)\n* = $0810\nmain:\n    jsr undefined_sfx\n    rts\n"
    src_file.write_text(src_text, encoding="utf-8")

    with patch.object(CompileErrorFixModal, "show_tk", return_value=None):
        app = C64StudioApp(root=tk_root, ui_mode="modern")
        app.loaded_file = src_file
        app.file_mode = "asm"
        app._set_asm_text(src_text)

        app._handle_compile_failure(
            "6502 ASM COMPILE",
            "Error: Unknown symbol 'undefined_sfx' at line 4",
            "asm",
        )

    assert log_file.exists()
    md = log_file.read_text(encoding="utf-8")
    assert "6502 ASM COMPILE" in md
    assert "`undefined_symbol`" in md
    assert "ship.asm" in md
    assert ">>    4 |     jsr undefined_sfx" in md
    assert "**AI Context**:" in md
    assert "Build error appended to" in app.log_text.get("1.0", "end-1c")
