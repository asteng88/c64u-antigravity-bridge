"""
Tests for the four advanced C64U Studio & Antigravity Bridge workflow upgrades:
1. Stock 64 KB EasyFlash .crt exporter & multi-bank F7 build mastering (build_tool.py).
2. Per-Scanline Cycle Budget & Bad-Line Profiler (Python-to-6502, 6502 ASM, Oscar64 C, Validation Report, MCP).
3. Async MCP Status for Hardware Soak Tests (`c64_start_soak_test` + `c64_job_status`, running/completed/cancelled).
4. C64U v1.2+ Machine Code Monitor Sync (`@break`, live byte-level memory diffs, `.mon`/`.vs` export, FTP upload, MCP).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from c64u_bridge.async_jobs import AsyncJobManager
from c64u_bridge.compiler import CompilationResult
from c64u_bridge.crt import STOCK_64K_BANKS, prg_to_crt, read_crt, save_prg_to_crt
from c64u_bridge.monitor_sync import (
    MemoryByteDiff,
    build_monitor_script,
    diff_memory_snapshots,
    extract_breakpoints_from_source,
    sync_monitor_session,
)
from c64u_bridge.raster_profiler import (
    available_cycles_for_line,
    is_bad_line,
    profile_6502_asm,
    profile_oscar64_c,
    profile_python_c64,
    profile_source_file,
)
from c64u_bridge.server import MCPServerHandler, create_tool_definitions
from c64u_bridge.symbols import DebugSymbol
from c64u_bridge.validation_report import DeploymentValidator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_sample_prg(payload_size: int = 128) -> bytes:
    """Minimal PRG with BASIC SYS 2064 stub ($0801) + dummy 6502 code."""
    basic_stub = bytes([0x0C, 0x08, 0x0A, 0x00, 0x9E, 0x20, 0x32, 0x30, 0x36, 0x34, 0x00, 0x00, 0x00])
    code = bytes([0xEA] * max(16, payload_size))
    return bytes([0x01, 0x08]) + basic_stub + code


class _FakeC64UClient:
    """Thread-safe fake C64U client for soak test & validation report tests."""

    def __init__(self, *, dynamic_screen: bool = True, firmware: str = "1.2.1"):
        self.host = "192.168.1.64"
        self.port = 80
        self.password = None
        self._firmware = firmware
        self._dynamic = dynamic_screen
        self._read_calls = 0
        self.screen_bytes = bytearray([0x20] * 1000)
        self.screen_bytes[0:5] = bytes([0x08, 0x05, 0x0C, 0x0C, 0x0F])  # HELLO
        self.color_bytes = bytearray([0x0E] * 1000)
        self.watched_ram = bytearray([0x10, 0x20, 0x30, 0x40])
        self.vic_d011 = 0x1B  # screen ON, YSCROLL=3
        self.vic_d015 = 0x03  # 2 sprites enabled

    def get_info(self):
        return {"version": self._firmware, "product": "Commodore 64 Ultimate"}

    def run_prg(self, prg_path):
        return {"ok": True, "ran": str(prg_path)}

    def run_crt(self, crt_path):
        return {"ok": True, "crt": str(crt_path)}

    def read_memory(self, address: int, length: int) -> bytes:
        self._read_calls += 1
        if address == 0x0400:
            buf = bytearray(self.screen_bytes)
            if self._dynamic:
                buf[10] = (0x30 + (self._read_calls % 10)) & 0xFF
            return bytes(buf[:length])
        if address == 0xD800:
            return bytes(self.color_bytes[:length])
        if address == 0x0000:
            return bytes([0x2F, 0x37])[:length]
        if address == 0x0314:
            return bytes([0x31, 0xEA, 0x66, 0xFE, 0x47, 0xFE])[:length]
        if address == 0xD011:
            vic = bytearray(0x1E)
            vic[0x00] = self.vic_d011
            vic[0x01] = (50 + (self._read_calls * 7)) & 0xFF
            vic[0x04] = self.vic_d015
            vic[0x05] = 0x08
            vic[0x07] = 0x14
            vic[0x08] = 0x01
            vic[0x09] = 0x01
            vic[0x0F] = 0x06
            vic[0x10] = 0x00
            return bytes(vic[:length])
        if address == 0xD400:
            sid = bytearray(25)
            sid[24] = 0x0F
            return bytes(sid[:length])
        if address == 0xD418:
            return bytes([0x0F])[:length]
        if address == 0xDD00:
            return bytes([0x03])[:length]
        if address == 0xC000:
            return bytes(self.watched_ram[:length])
        return bytes([0x00] * length)


# ===========================================================================
# 1. EasyFlash 64 KB Stock Cartridge Exporter & Multi-Bank F7 Build Mastering
# ===========================================================================

def test_easyflash_stock_64k_layout_and_banks(tmp_path):
    prg_path = tmp_path / "mappy_demo.prg"
    prg_path.write_bytes(_make_sample_prg(256))

    crt_path = save_prg_to_crt(prg_path, title="MAPPY 64K", stock_64k=True)
    assert crt_path.is_file()

    img = read_crt(crt_path.read_bytes())
    hdr = img.header
    packets = img.chips
    assert hdr.hw_type == 32  # EasyFlash
    assert hdr.name == "MAPPY 64K"
    # 4 x 16 KB banks = 8 x 8 KB CHIP packets = 65,536 ROM payload bytes
    assert len(packets) == STOCK_64K_BANKS * 2 == 8
    total_rom = sum(len(p.data) for p in packets)
    assert total_rom == 65_536
    banks_present = sorted({p.bank for p in packets})
    assert banks_present == [0, 1, 2, 3]
    # Unused trailing bank 3 is $FF-erased flash (ready for EAPI save storage)
    bank3_pkts = [p for p in packets if p.bank == 3]
    assert len(bank3_pkts) == 2
    assert all(b == 0xFF for p in bank3_pkts for b in p.data)


def test_build_tool_f7_multibank_cartridge_manifest(tmp_path):
    """F7 build via tools/build/build_tool.py masters declarative CARTRIDGE multi-bank 64 KB .crt."""
    tools_build_dir = Path(__file__).resolve().parent.parent / "tools" / "build"
    if str(tools_build_dir) not in sys.path:
        sys.path.insert(0, str(tools_build_dir))
    import build_tool

    prg_path = tmp_path / "game.prg"
    prg_path.write_bytes(_make_sample_prg(64))
    bank1_bin = tmp_path / "level_data.bin"
    bank1_bin.write_bytes(bytes([0xAB] * 4096))

    manifest = tmp_path / "build.py"
    manifest.write_text(
        f'OUTPUT = "game.prg"\n'
        f'CARTRIDGE = {{\n'
        f'    "title": "TERNARY 64K",\n'
        f'    "stock_64k": True,\n'
        f'    "banks": [\n'
        f'        {{"bank": 1, "roml": "level_data.bin"}},\n'
        f'    ],\n'
        f'}}\n',
        encoding="utf-8",
    )

    cartridge_spec = {
        "title": "TERNARY 64K",
        "stock_64k": True,
        "banks": [
            {"bank": 1, "roml": "level_data.bin"},
        ],
    }

    build_tool._package_extra_media(
        prg_path,
        tmp_path,
        make_tap=False,
        make_hypertap=False,
        make_d64=False,
        make_crt=False,
        make_crt_64k=False,
        cartridge_spec=cartridge_spec,
        manifest_path=manifest,
        env={},
    )

    out_crt = tmp_path / "game.crt"
    assert out_crt.is_file()
    img = read_crt(out_crt.read_bytes())
    hdr = img.header
    packets = img.chips
    assert hdr.name == "TERNARY 64K"
    assert len(packets) == 8  # stock 64 KB (4 banks x ROML+ROMH)
    # Bank 0 = EasyFlash bootloader, Bank 1 = boot PRG payload, Bank 2 = extra bank payload
    bank2_roml = next(p for p in packets if p.bank == 2 and p.load_address == 0x8000)
    assert bank2_roml.data[:4096] == bytes([0xAB] * 4096)


# ===========================================================================
# 2. Per-Scanline Cycle Budget & Bad-Line Profiler
# ===========================================================================

def test_bad_line_and_sprite_dma_cycle_math():
    # Default YSCROLL=3: line 51 ($33 -> 51 & 7 == 3) is a VIC-II bad line!
    assert is_bad_line(51, yscroll=3) is True
    assert is_bad_line(52, yscroll=3) is False
    assert is_bad_line(47, yscroll=3) is False  # above visible window 48..247
    assert is_bad_line(251, yscroll=3) is False

    # PAL bad line: 63 - 40 = 23 cycles (0 sprites)
    assert available_cycles_for_line(51, video_standard="PAL", yscroll=3, active_sprites=0) == 23
    # NTSC bad line: 65 - 40 = 25 cycles (0 sprites)
    assert available_cycles_for_line(51, video_standard="NTSC", yscroll=3, active_sprites=0) == 25
    # Normal line with 4 active sprites: 63 - (3 + 2*4) = 52 cycles
    assert available_cycles_for_line(100, video_standard="PAL", yscroll=3, active_sprites=4) == 52


def test_python_wait_raster_catches_bad_line_overflow():
    py_code = """
from c64 import *
while True:
    wait_raster(51)
    poke(0xD020, 1)
    poke(0xD021, 2)
    poke(0xD020, 3)
    poke(0xD021, 4)
    poke(0xD020, 5)
    wait_raster(52)
    poke(0xD020, 0)
"""
    report = profile_python_c64(py_code, source_name="bars.py", yscroll=3, active_sprites=0)
    assert report.language == "python-6502"
    assert len(report.segments) == 2
    seg51 = report.segments[0]
    seg52 = report.segments[1]
    assert seg51.raster_line == 51
    assert seg51.is_bad_line is True
    assert seg51.pal_budget_cycles == 23
    assert seg51.estimated_cycles > seg51.pal_budget_cycles
    assert seg51.overflow_pal is True
    assert report.has_overflow is True

    assert seg52.raster_line == 52
    assert seg52.is_bad_line is False
    assert seg52.overflow_pal is False


def test_asm_and_oscar64_raster_profiling_and_ntsc_line_overflow():
    asm_src = """
wait_hi:
    lda $D012
    cmp #250
    bne wait_hi
    lda #$01
    sta $D020
    sta $D021
    """
    asm_rep = profile_6502_asm(asm_src, source_name="split.asm", yscroll=3, active_sprites=4)
    assert len(asm_rep.segments) >= 1
    assert asm_rep.segments[0].raster_line == 250
    # 63 - (3 + 2*4) = 52 PAL cycles with 4 sprites active
    assert asm_rep.segments[0].pal_budget_cycles == 52

    c_src = """
    #include <c64/vic.h>
    int main(void) {
        for (;;) {
            vic_waitLine(51);
            for (char i = 0; i < 8; i++) {
                vic.color_border = i;
                vic.color_back = i;
            }
            vic_waitLine(52);
            vic.color_border = 0;
            vic_waitLine(270);
            vic.color_border = 6;
        }
    }
    """
    c_rep = profile_oscar64_c(c_src, source_name="raster_demo.c", yscroll=3)
    assert c_rep.language == "oscar64-c"
    assert len(c_rep.segments) == 3
    assert c_rep.segments[0].is_bad_line is True
    assert c_rep.segments[0].overflow_pal is True
    # Line 270 exceeds NTSC 263 scanlines
    assert c_rep.segments[2].overflow_ntsc is True
    assert c_rep.ntsc_overflows >= 1
    assert "NTSC" in c_rep.format_report()


def test_validation_report_includes_raster_profiler_and_monitor_diffs(tmp_path):
    src = tmp_path / "split.asm"
    src.write_text(
        "start:\n"
        "  // @break start\n"
        "  lda $D012\n"
        "  cmp #51\n"
        "  bne start\n"
        "  lda #$01\n"
        "  sta $D020\n"
        "  sta $D021\n"
        "  sta $D020\n"
        "  sta $D021\n"
        "  rts\n",
        encoding="utf-8",
    )
    prg = tmp_path / "split.prg"
    prg.write_bytes(_make_sample_prg(64))
    (tmp_path / "split.sym").write_text(".label start=$0810\n", encoding="utf-8")

    client = _FakeC64UClient(dynamic_screen=False)
    state_file = tmp_path / ".last_state.json"
    validator = DeploymentValidator(state_file=state_file)

    # Baseline deployment
    r1 = validator.validate_deployment(
        client=client,
        source_name=src.name,
        prg_path=prg,
        source_path=src,
        load_and_exec_success=True,
        settle_delay_sec=0.0,
        watch_addresses=[(0xC000, 4)],
    )
    assert r1.raster_profile is not None
    assert r1.raster_profile["segment_count"] == 1
    assert any(bp["address"] == 0x0810 for bp in r1.monitor_breakpoints)

    # Mutate Screen RAM + watched RAM and validate again -> live byte-level diffs!
    client.screen_bytes[0] = 0x17  # 'W'
    client.watched_ram[2] = 0xFF
    r2 = validator.validate_deployment(
        client=client,
        source_name=src.name,
        prg_path=prg,
        source_path=src,
        load_and_exec_success=True,
        settle_delay_sec=0.0,
        watch_addresses=[(0xC000, 4)],
    )
    assert len(r2.memory_byte_diffs) >= 2
    formatted = r2.format_report(include_full_screen=False)
    assert "[7] BREAK INTO MONITOR HINT & SYNC" in formatted
    assert "bk 0810" in formatted
    assert "m 0400 0400" in formatted
    assert "[8] PER-SCANLINE CYCLE BUDGET & BAD-LINE PROFILER:" in formatted


# ===========================================================================
# 3. Async MCP Status for Hardware Soak Tests
# ===========================================================================

def test_async_mcp_soak_test_running_then_completed(tmp_path):
    src = tmp_path / "soak_prog.c"
    src.write_text(
        "int main(void) { vic_waitLine(100); vic.color_border = 1; return 0; }\n",
        encoding="utf-8",
    )
    out_prg = tmp_path / "soak_prog.prg"
    out_prg.write_bytes(_make_sample_prg(96))

    fake_client = _FakeC64UClient(dynamic_screen=True)
    fake_compiler = MagicMock()
    fake_compiler.compile.return_value = CompilationResult(
        success=True,
        output_prg=out_prg,
        stdout="Oscar64 OK",
        stderr="",
    )
    validator = DeploymentValidator(state_file=tmp_path / ".soak_state.json")
    handler = MCPServerHandler(
        client=fake_client,
        compiler=fake_compiler,
        validator=validator,
        job_manager=AsyncJobManager(),
    )

    # Verify new tools are published in tool definitions
    tool_names = {t["name"] for t in create_tool_definitions()}
    assert {"c64_raster_profile", "c64_start_soak_test", "c64_job_status", "c64_monitor_sync"} <= tool_names

    # Kick off non-blocking soak test
    t0 = time.monotonic()
    start_raw = handler.execute_tool(
        "c64_start_soak_test",
        {
            "source_path": str(src),
            "assembler": "oscar64",
            "duration_sec": 0.18,
            "sample_interval_sec": 0.04,
            "watch_addresses": ["$C000:4"],
        },
    )
    elapsed_call = time.monotonic() - t0
    start_payload = json.loads(start_raw)
    assert start_payload["status"] == "running"
    assert start_payload["job_id"].startswith("soak-")
    assert "poll_hint" in start_payload
    assert elapsed_call < 0.15  # returned immediately without blocking for the soak duration

    # Wait for background completion and poll c64_job_status
    final = handler.job_manager.wait_for_job(start_payload["job_id"], timeout=5.0)
    assert final is not None
    status_payload = json.loads(
        handler.execute_tool("c64_job_status", {"job_id": start_payload["job_id"]})
    )
    assert status_payload["status"] == "completed"
    assert status_payload["progress_pct"] == 100
    assert status_payload["sample_count"] >= 2
    assert status_payload["unique_screen_states"] >= 2
    assert status_payload["raster_profile"] is not None
    assert "C64U AUTOMATED DEPLOYMENT VALIDATION REPORT" in status_payload["validation_report"]


def test_async_mcp_soak_test_cancellation(tmp_path):
    prg = tmp_path / "long_soak.prg"
    prg.write_bytes(_make_sample_prg(64))

    fake_client = _FakeC64UClient(dynamic_screen=True)
    handler = MCPServerHandler(
        client=fake_client,
        validator=DeploymentValidator(state_file=tmp_path / ".cancel_state.json"),
        job_manager=AsyncJobManager(),
    )

    start_payload = json.loads(
        handler.execute_tool(
            "c64_start_soak_test",
            {"source_path": str(prg), "duration_sec": 5.0, "sample_interval_sec": 0.05},
        )
    )
    job_id = start_payload["job_id"]
    assert start_payload["status"] == "running"

    time.sleep(0.08)
    cancel_payload = json.loads(
        handler.execute_tool("c64_job_status", {"job_id": job_id, "cancel": True})
    )
    assert cancel_payload["job_id"] == job_id

    final = handler.job_manager.wait_for_job(job_id, timeout=2.0)
    assert final is not None
    assert final["status"] == "cancelled"
    assert final["elapsed_sec"] < 2.0


# ===========================================================================
# 4. C64U v1.2+ Machine Code Monitor Sync
# ===========================================================================

def test_monitor_sync_breakpoints_diffs_script_and_ftp(tmp_path):
    src = tmp_path / "game.asm"
    src.write_text(
        "main_loop:\n"
        "  ; @break main_loop\n"
        "  lda $D012\n"
        "irq_handler:\n"
        "  // @break $0900 if A==$01\n"
        "  inc $D020\n"
        "  rti\n",
        encoding="utf-8",
    )
    prg = tmp_path / "game.prg"
    prg.write_bytes(_make_sample_prg(64))
    (tmp_path / "game.sym").write_text(
        ".label main_loop=$0810\n.label irq_handler=$0900\n",
        encoding="utf-8",
    )

    prev_ram = bytes([0x20, 0x20, 0x20, 0x20, 0x20, 0x20])
    cur_ram = bytes([0x20, 0x08, 0x05, 0x20, 0x20, 0x0F])
    diffs = diff_memory_snapshots(0x0400, prev_ram, cur_ram, region_name="Screen RAM")
    assert len(diffs) == 2
    assert diffs[0].inspect_command() == "m 0401 0402"
    assert diffs[0].revert_command() == "> 0401 20 20"
    assert diffs[1].inspect_command() == "m 0405 0405"

    with patch("c64u_bridge.monitor_sync.deploy_to_c64u_ftp") as mock_ftp:
        mock_ftp.return_value = SimpleNamespace(ok=True, summary=lambda: "Uploaded 2 file(s) to /SD/c64u-studio")
        res = sync_monitor_session(
            prg,
            source_path=src,
            explicit_breakpoints=["$0A00"],
            memory_diffs=diffs,
            upload_ftp=True,
            ftp_host="192.168.1.64",
        )

    assert res.ok is True
    assert res.mon_path is not None and res.mon_path.is_file()
    assert res.vs_path is not None and res.vs_path.is_file()
    assert res.ftp_uploaded is True
    assert mock_ftp.called
    script = res.mon_path.read_text(encoding="utf-8")
    assert "al C:0810 .main_loop" in script
    assert "bk 0810" in script
    assert "bk 0900 if A==$01" in script
    assert "bk 0A00" in script
    assert "m 0401 0402" in script
    assert "; revert: > 0401 20 20" in script


def test_mcp_raster_profile_and_monitor_sync_tools(tmp_path):
    src = tmp_path / "fx.py"
    src.write_text(
        "# @break $0810\n"
        "from c64 import *\n"
        "wait_raster(120)\n"
        "poke(0xD020, 2)\n",
        encoding="utf-8",
    )
    handler = MCPServerHandler(
        client=_FakeC64UClient(),
        validator=DeploymentValidator(state_file=tmp_path / ".mcp_state.json"),
    )

    prof_out = handler.execute_tool("c64_raster_profile", {"source_path": str(src), "yscroll": 3})
    assert "Per-Scanline Cycle Budget & Bad-Line Profile" in prof_out
    assert "120" in prof_out

    mon_out = handler.execute_tool(
        "c64_monitor_sync",
        {"target_path": str(src), "source_path": str(src), "breakpoints": ["$0820"]},
    )
    assert "bk 0810" in mon_out
    assert "bk 0820" in mon_out
    assert (tmp_path / "fx.mon").is_file()
