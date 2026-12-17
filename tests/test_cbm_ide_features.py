"""
Comprehensive tests for the four CBM-IDE-inspired C64U Studio features:
1. Commodore BASIC V2 & line-number-free pBASIC editor, compiler, detokenizer, and renumberer
2. 6502/6510 Branch & Jump Control-Flow Viewer (offsets, out-of-range, page crossings, lanes)
3. 6502/6510 Assembly Speed & Size Optimization Advisor (peephole rules & safe auto-fixes)
4. Interactive In-IDE 6502/6510 Step Debugger (Step Into/Over/Out, conditional BPs, watchpoints)
"""

from __future__ import annotations

import tkinter as tk

import pytest

from c64u_bridge.asm_advisor import (
    analyze_assembly,
    apply_all_safe_fixes,
    apply_optimization_fix,
)
from c64u_bridge.basic_editor import (
    BASIC_LOAD_ADDR,
    NEW_BASIC_TEMPLATE,
    compile_basic,
    detokenize_basic_prg,
    is_pbasic_source,
    renumber_basic,
    tokenize_basic_line,
)
from c64u_bridge.branch_viewer import analyze_branches
from c64u_bridge.c64_studio import C64StudioApp
from c64u_bridge.compiler import CrossCompiler
from c64u_bridge.debugger import DebugSession
from c64u_bridge.symbols import DebugSymbol


@pytest.fixture(scope="module")
def tk_root():
    existing = getattr(tk, "_default_root", None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.withdraw()
                return existing
        except tk.TclError:
            pass
    root = tk.Tk()
    root.withdraw()
    return root


@pytest.fixture
def isolated_settings(tmp_path, monkeypatch):
    cfg = tmp_path / "studio_settings.json"
    monkeypatch.setenv("C64U_STUDIO_SETTINGS", str(cfg))
    return cfg


# ===========================================================================
# 1. BASIC V2 & Line-Number-Free pBASIC Tests
# ===========================================================================

def test_basic_v2_tokenizer_tokens_petscii_rem_and_data():
    # ? -> PRINT ($99), {CLR} -> $93, {RED} -> $1C, {DOWN*2} -> $11 $11
    tok = tokenize_basic_line('? "{CLR}{RED}{DOWN*2}HI"')
    assert tok[0] == 0x99  # PRINT
    assert 0x93 in tok  # {CLR}
    assert 0x1C in tok  # {RED}
    assert tok.count(0x11) == 2  # {DOWN*2}

    # REM preserves keywords untokenized
    rem_tok = tokenize_basic_line("REM PRINT GOTO END")
    assert rem_tok[0] == 0x8F  # REM
    assert 0x99 not in rem_tok  # PRINT not tokenized inside REM
    assert 0x89 not in rem_tok  # GOTO not tokenized inside REM

    # DATA preserves keywords until ':'
    data_tok = tokenize_basic_line("DATA PRINT, END : POKE 53280,0")
    assert data_tok[0] == 0x83  # DATA
    assert 0x99 not in data_tok[:15]  # PRINT literal inside DATA
    assert 0x97 in data_tok  # POKE after ':' IS tokenized

    # PRINT# matches $98 instead of PRINT ($99) + '#'
    p_hash = tokenize_basic_line("PRINT#1,A$")
    assert p_hash[0] == 0x98


def test_basic_v2_compile_and_detokenize_roundtrip():
    src = (
        '10 PRINT "{CLR}{WHT}HELLO C64U"\n'
        "20 POKE 53280,0 : POKE 53281,6\n"
        "30 GOTO 20\n"
    )
    assert not is_pbasic_source(src)
    res = compile_basic(src)
    assert res.success is True
    assert res.is_pbasic is False
    assert res.line_count == 3
    # Verify $0801 load address & $00 $00 end terminator
    assert res.prg_bytes[0:2] == bytes([BASIC_LOAD_ADDR & 0xFF, BASIC_LOAD_ADDR >> 8])
    assert res.prg_bytes[-2:] == b"\x00\x00"

    # Detokenize back and verify content & PETSCII tags survive
    detok = detokenize_basic_prg(res.prg_bytes)
    assert '10 PRINT "{CLR}{WHT}HELLO C64U"' in detok
    assert "20 POKE 53280,0 : POKE 53281,6" in detok
    assert "30 GOTO 20" in detok


def test_pbasic_labels_comments_on_goto_and_errors():
    pbas = """
    // Line-number-free pBASIC demo
    @start:
        POKE 53280, 6
        GOSUB @sub_beep
        IF X = 1 THEN @done
        ON K GOTO @start, @done

    @sub_beep:
        PRINT "{YEL}BEEP!" // trailing comment
        RETURN

    @done:
        END
    """
    assert is_pbasic_source(pbas)
    res = compile_basic(pbas, auto_pbasic=True, start_line=10, step=10)
    assert res.success is True
    assert res.is_pbasic is True
    assert res.label_map["start"] == 10
    assert res.label_map["sub_beep"] == 50
    assert res.label_map["done"] == 70
    assert "20 GOSUB 50" in res.numbered_basic
    assert "30 IF X = 1 THEN 70" in res.numbered_basic
    assert "40 ON K GOTO 10,70" in res.numbered_basic
    assert "//" not in res.numbered_basic

    # Undefined label reports error cleanly
    bad = "@main:\n  GOTO @missing_target\n"
    bad_res = compile_basic(bad)
    assert bad_res.success is False
    assert any("missing_target" in e for e in bad_res.errors)


def test_basic_renumber_preserves_strings_and_rem():
    src = (
        '5 REM GOTO 17 SHOULD NOT CHANGE\n'
        '17 PRINT "GOSUB 17" : GOSUB 99\n'
        "42 IF A=1 THEN 17\n"
        "55 ON X GOTO 5, 17, 99\n"
        "99 RETURN\n"
    )
    renum, mapping, warns = renumber_basic(src, start_line=100, step=10)
    assert warns == []
    assert mapping == {5: 100, 17: 110, 42: 120, 55: 130, 99: 140}
    assert "100 REM GOTO 17 SHOULD NOT CHANGE" in renum
    assert '110 PRINT "GOSUB 17" : GOSUB 140' in renum
    assert "120 IF A=1 THEN 110" in renum
    assert "130 ON X GOTO 100,110,140" in renum
    assert "140 RETURN" in renum


def test_cross_compiler_compiles_basic_and_pbasic_files(tmp_path):
    pbas_file = tmp_path / "hello.bas"
    pbas_file.write_text(NEW_BASIC_TEMPLATE, encoding="utf-8")
    cc = CrossCompiler(log_errors=False)
    assert cc.detect_assembler(pbas_file) == "basic"
    out_prg = tmp_path / "hello.prg"
    res = cc.compile(pbas_file, output_prg=out_prg, assembler="auto")
    assert res.success is True
    assert out_prg.is_file()
    raw = out_prg.read_bytes()
    assert raw[:2] == b"\x01\x08"
    assert len(raw) > 50


# ===========================================================================
# 2. Branch & Jump Viewer Tests
# ===========================================================================

def test_branch_viewer_resolves_named_multi_and_anon_labels_and_detects_oor_and_page_cross():
    asm = """
* = $08F8
start:
    ldx #$05
!loop:
    dex
    bne !loop-
    beq cross_page
    jsr $ffd2
    jmp start
    .fill 8, $ea
cross_page:
    nop
    .fill 140, $ea
too_far:
    rts
* = $0820
far_check:
    beq too_far
    rts
"""
    rep = analyze_branches(asm)
    # Multi-label backward loop `!loop-`
    loop_br = next(b for b in rep.branches if b.operand == "!loop-")
    assert loop_br.resolved is True
    assert loop_br.direction == "up"
    assert loop_br.out_of_range is False
    assert loop_br.byte_offset == -3  # dex (1) + bne (2) -> -3 bytes back

    # Page-crossing forward branch (`$08FC + 2 = $08FE` -> `$090C` in page $09)
    pcross_br = next(b for b in rep.branches if b.operand == "cross_page")
    assert pcross_br.resolved is True
    assert pcross_br.crosses_page is True
    assert pcross_br.taken_cycles == 4
    assert pcross_br.status == "PAGE CROSS (+1c)"

    # Out-of-range conditional branch (`$0820` -> `$0999`)
    oor_br = next(b for b in rep.branches if b.operand == "too_far")
    assert oor_br.out_of_range is True
    assert oor_br.status == "OUT OF RANGE"

    # External KERNAL call `$ffd2`
    jsr_br = next(b for b in rep.branches if b.mnemonic == "JSR")
    assert jsr_br.kind == "call"
    assert jsr_br.target_address == 0xFFD2
    assert jsr_br.base_cycles == 6


# ===========================================================================
# 3. 6502 Assembly Speed & Size Optimization Advisor Tests
# ===========================================================================

def test_asm_advisor_detects_key_optimizations_and_respects_6502_safety():
    asm = """
* = $0810
demo:
    lda #$00
    sta $d020
    lda #$00
    sta $d021
    lda $0040
    cmp #$00
    beq done
    lda $0041
    cmp #$00
    bcs carry_needed
    sta $c000
    lda $c000
    sta $d020
    lda $d020
    clc
    clc
    jsr helper
    rts
done:
    inx
    cpx #$10
    bne demo
    rts
    nop
carry_needed:
    lda $20
    clc
    adc #$01
    sta $20
    rts
helper:
    rts
"""
    rep = analyze_assembly(asm, include_raster=False)
    rule_ids = {h.rule_id for h in rep.hints}

    assert "TAIL_CALL" in rule_ids
    assert "REDUNDANT_CMP_ZERO" in rule_ids
    assert "REDUNDANT_RELOAD" in rule_ids
    assert "REDUNDANT_IMM_LOAD" in rule_ids
    assert "DUPLICATE_FLAG_OP" in rule_ids
    assert "ABS_ZERO_PAGE" in rule_ids
    assert "COUNTDOWN_LOOP" in rule_ids
    assert "INC_MEM_DIRECT" in rule_ids
    assert "DEAD_CODE" in rule_ids
    assert rep.total_cycles_saved > 0
    assert rep.total_bytes_saved > 0

    # Safety check 1: `cmp #$00` before `bcs carry_needed` must NOT be flagged as REDUNDANT_CMP_ZERO
    cmp_hints = [h for h in rep.hints if h.rule_id == "REDUNDANT_CMP_ZERO"]
    assert len(cmp_hints) == 1
    assert "beq" not in cmp_hints[0].original_code.lower() or "0040" in cmp_hints[0].original_code

    # Safety check 2: `sta $d020 / lda $d020` (volatile VIC-II I/O) must NOT be flagged as REDUNDANT_RELOAD
    reload_hints = [h for h in rep.hints if h.rule_id == "REDUNDANT_RELOAD"]
    assert all("$d020" not in h.original_code.lower() for h in reload_hints)
    assert any("$c000" in h.original_code.lower() for h in reload_hints)

    # Apply all safe fixes and verify clean output
    fixed, count = apply_all_safe_fixes(asm, rep)
    assert count >= 4
    assert "jmp helper" in fixed
    assert "lda $40" in fixed


def test_asm_advisor_single_fix_tail_call():
    asm = "main:\n    jsr sub\n    rts\nsub:\n    rts\n"
    rep = analyze_assembly(asm, include_raster=False)
    tc = next(h for h in rep.hints if h.rule_id == "TAIL_CALL")
    updated, ok = apply_optimization_fix(asm, tc)
    assert ok is True
    assert "    jmp sub" in updated
    assert "jsr sub" not in updated


# ===========================================================================
# 4. In-IDE 6502/6510 Step Debugger Engine Tests
# ===========================================================================

def _build_test_prg_with_basic_stub(code_bytes: bytes, entry_addr: int = 0x0810) -> bytes:
    """Build a real C64 PRG at $0801 with a `10 SYS 2064` stub followed by 6502 code at $0810."""
    stub = compile_basic(f"10 SYS {entry_addr}", auto_pbasic=False).prg_bytes
    pad_len = (entry_addr - BASIC_LOAD_ADDR) - (len(stub) - 2)
    assert pad_len >= 0
    return stub + (b"\x00" * pad_len) + code_bytes


def test_debugger_step_into_over_out_breakpoints_and_watchpoints():
    # Machine code at $0810:
    #   $0810: A2 00       LDX #$00
    #   $0812: 20 20 08    JSR $0820       (subroutine sets A=$42, writes $D020, RTS)
    #   $0815: E8          INX             (loop:)
    #   $0816: E0 04       CPX #$04
    #   $0818: D0 FB       BNE $0815
    #   $081A: 8D 00 04    STA $0400       (writes screen code $42 to screen RAM)
    #   $081D: 00          BRK
    #   $081E: EA EA       NOP NOP
    #   $0820: A9 01       LDA #$01        (sub:)
    #   $0822: 8D 20 D0    STA $D020       (border = white)
    #   $0825: 60          RTS
    code = bytes([
        0xA2, 0x00,
        0x20, 0x20, 0x08,
        0xE8,
        0xE0, 0x04,
        0xD0, 0xFB,
        0x8D, 0x00, 0x04,
        0x00,
        0xEA, 0xEA,
        0xA9, 0x01,
        0x8D, 0x20, 0xD0,
        0x60,
    ])
    prg = _build_test_prg_with_basic_stub(code, entry_addr=0x0810)
    syms = [
        DebugSymbol(name="start", address=0x0810),
        DebugSymbol(name="loop", address=0x0815),
        DebugSymbol(name="sub", address=0x0820),
    ]

    dbg = DebugSession()
    snap = dbg.load_prg(prg, symbols=syms)
    assert snap.pc == 0x0810  # Auto-detected SYS 2064!
    assert snap.current_symbol == "start"

    # Step Into LDX #$00
    snap = dbg.step_into()
    assert snap.pc == 0x0812
    assert snap.x == 0x00

    # Step Over JSR $0820 -> should return directly to $0815 with A=$01 and border=$01!
    snap = dbg.step_over()
    assert snap.pc == 0x0815
    assert snap.a == 0x01
    assert snap.border_color == 0x01

    # Conditional breakpoint at $0816 (`loop` check) when X == 3
    dbg.add_breakpoint(0x0816, condition="X==$03")
    snap = dbg.run()
    assert snap.pc == 0x0816
    assert snap.x == 3
    assert "Breakpoint" in snap.stop_reason

    # Run to completion (hits BRK at $081D after writing $01 ('A') to Screen RAM $0400)
    dbg.remove_breakpoint(0x0816)
    snap = dbg.run()
    assert snap.halted is True
    assert snap.x == 4
    assert dbg.rd(0x0400) == 0x01
    screen_lines = dbg.render_screen_lines()
    assert screen_lines[0][0] == "A"

    # Reset and test Step Into + Step Out + Memory Write Watchpoint on $D020
    dbg.reset()
    dbg.add_watchpoint(0xD020)
    dbg.step_into()  # LDX #$00
    snap = dbg.step_into()  # JSR $0820 -> now inside sub at $0820!
    assert snap.pc == 0x0820
    snap = dbg.step_out()  # Hits watchpoint on STA $D020 first!
    assert "Watchpoint $D020" in snap.stop_reason
    dbg.remove_watchpoint(0xD020)
    snap = dbg.step_out()  # Finishes RTS -> back at $0815!
    assert snap.pc == 0x0815

    # Export breakpoints to monitor_sync format
    dbg.add_breakpoint(0x0815, condition="X==$02")
    mon_bps = dbg.export_monitor_breakpoints()
    assert len(mon_bps) == 1
    assert mon_bps[0].address == 0x0815
    assert mon_bps[0].monitor_command() == "bk 0815 if X==$02"


# ===========================================================================
# 5. End-to-End C64StudioApp UI Integration Tests
# ===========================================================================

def test_studio_basic_mode_build_renumber_and_tool_windows(tk_root, isolated_settings, tmp_path):
    app = C64StudioApp(root=tk_root, skip_boot=True, start_maximized=False)
    tk_root.update_idletasks()

    # 1. Switch to BASIC mode & verify template + highlighting + Tab 1 label
    app.action_select_language("basic")
    tk_root.update_idletasks()
    assert app.file_mode == "basic"
    assert app.tab_buttons["tab-asm"].cget("text") == "1:EDITOR [BAS]"
    assert len(app.py_text.tag_ranges("opcode")) > 0
    assert len(app.py_text.tag_ranges("label")) > 0
    assert len(app.py_text.tag_ranges("hardware")) > 0

    # 2. Convert pBASIC template -> numbered BASIC V2 and renumber
    assert app.action_convert_pbasic_to_basic() is True
    converted = app.py_text.get("1.0", "end-1c")
    assert converted.startswith("10 ")
    assert "@main_loop" not in converted

    assert app.action_renumber_basic(start_line=100, step=5) is True
    renumbered = app.py_text.get("1.0", "end-1c")
    assert renumbered.startswith("100 ")

    # 3. Load a .bas file from disk & build directly to $0801 .prg
    bas_file = tmp_path / "demo_game.bas"
    bas_file.write_text('@go:\nPRINT "{CLR}OK"\nGOTO @go\n', encoding="utf-8")
    app.load_project_file(bas_file)
    assert app.file_mode == "basic"
    built_prg = []
    app._assemble_current(on_done=lambda p: built_prg.append(p), package_extra=False)
    assert len(built_prg) == 1
    assert built_prg[0] is not None and built_prg[0].is_file()
    assert built_prg[0].read_bytes()[:2] == b"\x01\x08"

    # 4. Open Branch Viewer & ASM Optimization Advisor on ASM code and apply fix
    app.action_select_language("asm")
    app._set_asm_text("* = $0810\nstart:\n    jsr worker\n    rts\nworker:\n    lda $0040\n    rts\n")
    tk_root.update_idletasks()

    bv_win = app.action_open_branch_viewer()
    tk_root.update_idletasks()
    assert app._branch_viewer_win is not None
    assert len(app._branch_viewer_win.report.branches) == 1
    bv_win.destroy()

    adv_win = app.action_open_asm_advisor()
    tk_root.update_idletasks()
    assert app._asm_advisor_win is not None
    assert any(h.rule_id == "TAIL_CALL" for h in app._asm_advisor_win.report.hints)
    applied = app._asm_advisor_win.apply_all_safe()
    assert applied >= 2
    assert "jmp worker" in app.asm_text.get("1.0", "end-1c")
    adv_win.destroy()

    # 5. Open Interactive In-IDE Step Debugger, load a PRG, and step!
    prg_path = tmp_path / "step_test.prg"
    prg_path.write_bytes(_build_test_prg_with_basic_stub(bytes([0xA9, 0x77, 0xAA, 0x00])))
    dbg_win = app.action_open_debugger(prg_path=prg_path)
    tk_root.update_idletasks()
    assert app._debugger_win is not None
    snap = app._debugger_win.action_step_into()
    assert snap.a == 0x77
    snap = app._debugger_win.action_step_into()
    assert snap.x == 0x77
    dbg_win.destroy()
