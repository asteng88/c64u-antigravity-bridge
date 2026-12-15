"""
Model Context Protocol (MCP) Server for Google Antigravity & AI Agents
Bridges Antigravity development sessions directly to Commodore 64 Ultimate hardware.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .async_jobs import AsyncJobManager
from .client import C64UClient, C64UClientError
from .compiler import CrossCompiler
from .screen import format_screen
from .validation_report import DeploymentValidator


def get_studio_event_journal_path() -> Path:
    """Return the shared local JSONL journal path used to sync external CLI/MCP calls into C64 Studio."""
    override = os.getenv("C64U_STUDIO_EVENTS_FILE")
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "c64u_studio_bridge_events.jsonl"


def emit_studio_bridge_event(
    phase: str,
    tool_name: str,
    *,
    summary: str = "",
    source_path: Optional[Path] = None,
    prg_path: Optional[Path] = None,
    sid_path: Optional[Path] = None,
    ok: bool = True,
) -> None:
    """Append a non-blocking activity event so an open C64 Studio window reflects external CLI actions live."""
    try:
        journal = get_studio_event_journal_path()
        if journal.is_file() and journal.stat().st_size > 262_144:
            # Keep the rolling journal compact
            tail_lines = journal.read_text(encoding="utf-8", errors="ignore").splitlines()[-50:]
            journal.write_text("\n".join(tail_lines) + ("\n" if tail_lines else ""), encoding="utf-8")
        payload = {
            "ts": time.time(),
            "pid": os.getpid(),
            "phase": phase,
            "tool": tool_name,
            "ok": ok,
            "summary": summary,
            "source_path": str(source_path.resolve()) if source_path else None,
            "prg_path": str(prg_path.resolve()) if prg_path else None,
            "sid_path": str(sid_path.resolve()) if sid_path else None,
        }
        with journal.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload) + "\n")
    except Exception:
        pass


def create_tool_definitions() -> List[Dict[str, Any]]:
    """Return JSON schema tool specifications for Antigravity."""
    return [
        {
            "name": "c64_build_and_run",
            "description": "Compiles 6502 assembly (.asm/.s), C/C++ (.c/.cpp via Oscar64 or CC65), or Python (.py) source code into a C64 PRG binary, executes it immediately on the Commodore 64 Ultimate (C64U) via DMA, and returns an Automated Deployment Validation Report.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_path": {
                        "type": "string",
                        "description": "Absolute or relative path to the 6502 assembly (.asm/.s), C/C++ (.c/.cpp), or Python (.py) source file."
                    },
                    "assembler": {
                        "type": "string",
                        "enum": ["auto", "kickass", "acme", "oscar64", "cc65"],
                        "default": "auto",
                        "description": "Cross-assembler or C compiler to invoke ('kickass', 'acme', 'oscar64', 'cc65', or 'auto'). Defaults to auto-detection based on file extension and syntax."
                    }
                },
                "required": ["source_path"]
            }
        },
        {
            "name": "c64_run_binary",
            "description": "Uploads and executes an existing compiled .prg or .crt binary directly onto the C64U hardware via DMA/REST.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "prg_path": {
                        "type": "string",
                        "description": "Path to the .prg or .crt file."
                    }
                },
                "required": ["prg_path"]
            }
        },
        {
            "name": "c64_play_sid",
            "description": "Uploads a PSID/RSID music file and starts it in the C64U built-in SID player.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "sid_path": {
                        "type": "string",
                        "description": "Path to the .sid file."
                    },
                    "song": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Optional one-based subtune number; omit to use the file default."
                    }
                },
                "required": ["sid_path"]
            }
        },
        {
            "name": "c64_compile_sid",
            "description": "Assembles a C64U-decompiled ASM/Python source back into a PSID/RSID file.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_path": {
                        "type": "string",
                        "description": "Path to the decompiled .asm, .s, or .py source."
                    },
                    "output_path": {
                        "type": "string",
                        "description": "Optional destination .sid path."
                    },
                    "template_path": {
                        "type": "string",
                        "description": "Optional original .sid file for metadata preservation."
                    },
                    "assembler": {
                        "type": "string",
                        "enum": ["kickass", "acme"],
                        "default": "kickass"
                    }
                },
                "required": ["source_path"]
            }
        },
        {
            "name": "c64_inspect_screen",
            "description": "Reads the C64 standard Screen RAM ($0400-$07E7) and Color RAM ($D800-$DBE7) from hardware and returns a formatted 40x25 ASCII grid.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "use_ansi_colors": {
                        "type": "boolean",
                        "default": False,
                        "description": "Whether to return ANSI colored escape sequences."
                    }
                }
            }
        },
        {
            "name": "c64_read_memory",
            "description": "Reads a block of memory from the C64 (e.g. Zero Page $0000-$00FF, VIC-II $D000, SID $D400, or program space).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "address": {
                        "type": "string",
                        "description": "16-bit address in hex (e.g. '$0400', '0xD000', or 'd020') or integer."
                    },
                    "length": {
                        "type": "integer",
                        "default": 32,
                        "description": "Number of bytes to read."
                    }
                },
                "required": ["address"]
            }
        },
        {
            "name": "c64_write_memory",
            "description": "Writes byte values directly into C64 memory or hardware registers via DMA.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "address": {
                        "type": "string",
                        "description": "16-bit address in hex or decimal."
                    },
                    "data": {
                        "type": "string",
                        "description": "Space-separated or contiguous hex string of bytes (e.g. 'A9 01 8D 20 D0' or '00FF01')."
                    }
                },
                "required": ["address", "data"]
            }
        },
        {
            "name": "c64_control",
            "description": "Sends hardware control commands to the C64 (reset, reboot, pause, resume).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["reset", "reboot", "pause", "resume"],
                        "description": "Hardware control action to execute."
                    }
                },
                "required": ["action"]
            }
        },
        {
            "name": "c64_send_keys",
            "description": "Injects text keystrokes directly into the C64 keyboard buffer (e.g. typing BASIC commands).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "Text to type into the C64. Use \\r for Return."
                    }
                },
                "required": ["text"]
            }
        },
        {
            "name": "c64_build_crt",
            "description": "Wraps a compiled .prg (or compiles a source file first) into a bootable EasyFlash .crt cartridge image for C64 Ultimate Firmware 1.2.1 and writes its per-title .cfg file.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "input_path": {
                        "type": "string",
                        "description": "Path to a .prg binary or .asm/.c/.py source file."
                    },
                    "output_crt": {
                        "type": "string",
                        "description": "Optional output .crt file path."
                    },
                    "title": {
                        "type": "string",
                        "description": "Optional cartridge title (up to 32 ASCII characters)."
                    },
                    "stock_64k": {
                        "type": "boolean",
                        "default": False,
                        "description": "Pad EasyFlash cartridge to a stock 64 KB layout (4 x 16 KB banks, like Mappy C64 / Ternary Transformer)."
                    },
                    "reserve_save_bank": {
                        "type": "boolean",
                        "default": False,
                        "description": "Reserve an extra $FF-filled 16 KB EasyFlash bank for EAPI high-score / save persistence."
                    },
                    "run_on_c64u": {
                        "type": "boolean",
                        "default": False,
                        "description": "If true, immediately upload and run the generated .crt on the C64U."
                    }
                },
                "required": ["input_path"]
            }
        },
        {
            "name": "c64_list_symbols",
            "description": "Parses KickAssembler (.sym/.vs), ACME (.lbl), CC65 (.lbl), or Oscar64 (.lbl) debug symbol files and returns labels next to hex addresses for use in the C64 Ultimate 1.2.1 machine code monitor.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "target_path": {
                        "type": "string",
                        "description": "Path to a symbol file (.sym/.vs/.lbl), compiled .prg, source file, or build directory."
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional substring or hex address filter (e.g. 'irq' or '$0810')."
                    }
                },
                "required": ["target_path"]
            }
        },
        {
            "name": "c64_package_release",
            "description": "Packages a release .zip in one step containing .prg, 1541 .d64, optional EasyFlash .crt, C64 Ultimate 1.2.1 per-title .cfg, and README.txt (with optional PAL/NTSC variants) ready for itch.io, CSDb, or competitions.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "prg_path": {
                        "type": "string",
                        "description": "Path to the compiled .prg binary."
                    },
                    "output_zip": {
                        "type": "string",
                        "description": "Optional output .zip path."
                    },
                    "title": {"type": "string"},
                    "version": {"type": "string", "default": "1.0"},
                    "author": {"type": "string", "default": ""},
                    "include_d64": {"type": "boolean", "default": True},
                    "include_crt": {"type": "boolean", "default": True},
                    "pal_ntsc_variants": {"type": "boolean", "default": False}
                },
                "required": ["prg_path"]
            }
        },
        {
            "name": "c64_ftp_deploy",
            "description": "Uploads compiled .prg, .d64, and/or .crt files (plus sibling per-title .cfg) directly to persistent C64U SD/USB storage over FTP using stdlib ftplib. Keep c64_build_and_run / c64_run_binary for fast volatile DMA runs; use this to persist builds on C64U storage.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "One or more local .prg, .d64, .crt, or .cfg file paths to upload."
                    },
                    "remote_dir": {
                        "type": "string",
                        "default": "/SD/c64u-studio",
                        "description": "Destination directory on C64U storage (e.g. '/SD/games' or '/Usb0/games')."
                    },
                    "include_cfg": {
                        "type": "boolean",
                        "default": True,
                        "description": "Automatically upload sibling .cfg per-title config files alongside .prg/.d64/.crt."
                    }
                },
                "required": ["paths"]
            }
        },
        {
            "name": "c64_raster_profile",
            "description": "Runs the Per-Scanline Cycle Budget & Bad-Line Profiler on Python-to-6502 (wait_raster), 6502 ASM, or Oscar64/CC65 C source code to catch PAL (63 cyc/line) and NTSC (65 cyc/line, 263 lines) raster-split overflows, VIC-II bad-line steals (-40 cycles), and sprite DMA penalties.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_path": {
                        "type": "string",
                        "description": "Path to a .py, .asm/.s, or .c/.cpp C64 source file."
                    },
                    "yscroll": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 7,
                        "default": 3,
                        "description": "VIC-II $D011 YSCROLL value (0..7, default 3) for bad-line alignment."
                    },
                    "active_sprites": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 8,
                        "default": 0,
                        "description": "Number of active hardware sprites enabled on the profiled scanlines (0..8)."
                    }
                },
                "required": ["source_path"]
            }
        },
        {
            "name": "c64_start_soak_test",
            "description": "Async non-blocking hardware soak test: kicks off compile (Oscar64/CC65/KickAss/ACME/Python or existing .prg/.crt), DMA push to C64U, raster profiling, and multi-second telemetry sampling in the background. Returns immediately with JSON {\"status\": \"running\", \"job_id\": ...}; poll progress or cancel with c64_job_status.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_path": {
                        "type": "string",
                        "description": "Path to .c/.cpp/.asm/.s/.py source or compiled .prg/.crt binary."
                    },
                    "assembler": {
                        "type": "string",
                        "enum": ["auto", "kickass", "acme", "oscar64", "cc65"],
                        "default": "auto"
                    },
                    "duration_sec": {
                        "type": "number",
                        "default": 5.0,
                        "description": "Duration of the C64U hardware soak test in seconds (0.05 to 300)."
                    },
                    "sample_interval_sec": {
                        "type": "number",
                        "default": 0.5,
                        "description": "Seconds between non-invasive DMA Screen/VIC-II/SID telemetry samples."
                    },
                    "watch_addresses": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional hex addresses to watch during soak (e.g. ['$0314', '$D020'] or '$0314:6')."
                    }
                },
                "required": ["source_path"]
            }
        },
        {
            "name": "c64_job_status",
            "description": "Polls the status of an async MCP background job started by c64_start_soak_test (returns JSON with status='running'|'completed'|'failed'|'cancelled', progress_pct, telemetry samples, and final validation report), lists all jobs if job_id is omitted, or cancels a running job when cancel=true.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "string",
                        "description": "Job ID returned by c64_start_soak_test. Omit to list all tracked jobs."
                    },
                    "cancel": {
                        "type": "boolean",
                        "default": False,
                        "description": "If true, request early cancellation of a running job."
                    },
                    "include_samples": {
                        "type": "boolean",
                        "default": True,
                        "description": "Include per-sample hardware telemetry array in the JSON payload."
                    }
                }
            }
        },
        {
            "name": "c64_monitor_sync",
            "description": "Syncs breakpoints (@break comments, explicit hex addresses, or symbol names), debug labels, and live byte-level memory diffs into a C64U v1.2+ Machine Code Monitor script (.mon + .vs), with optional FTP upload to C64U storage.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "target_path": {
                        "type": "string",
                        "description": "Path to compiled .prg, source file, or build directory."
                    },
                    "source_path": {
                        "type": "string",
                        "description": "Optional source file to scan for // @break, ; @break, or # @break annotations."
                    },
                    "breakpoints": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional explicit breakpoints (hex address like '$0810' or symbol name like 'irq_handler', optionally with 'if <cond>')."
                    },
                    "include_last_diffs": {
                        "type": "boolean",
                        "default": True,
                        "description": "Include live byte-level memory diffs from the latest Deployment Validation Report."
                    },
                    "upload_ftp": {
                        "type": "boolean",
                        "default": False,
                        "description": "Upload the generated .mon and .vs files to C64U storage over FTP."
                    },
                    "remote_dir": {
                        "type": "string",
                        "description": "Optional remote FTP directory on C64U storage (defaults to /SD/c64u-studio)."
                    }
                },
                "required": ["target_path"]
            }
        },
        {
            "name": "c64_status",
            "description": "Checks connectivity and retrieves firmware and device information from the C64U hardware, warning if firmware is below 1.2.1.",
            "inputSchema": {
                "type": "object",
                "properties": {}
            }
        }
    ]


def parse_address(addr_str: str) -> int:
    """Parse address string supporting $, 0x, and decimal formats."""
    s = addr_str.strip()
    if s.startswith("$"):
        return int(s[1:], 16)
    if s.startswith("0x") or s.startswith("0X"):
        return int(s, 16)
    try:
        return int(s, 16) if any(c in "abcdefABCDEF" for c in s) else int(s)
    except ValueError:
        return int(s, 16)


class MCPServerHandler:
    """Handles MCP tool invocations and state."""

    def __init__(
        self,
        client: Optional[C64UClient] = None,
        compiler: Optional[CrossCompiler] = None,
        validator: Optional[DeploymentValidator] = None,
        job_manager: Optional[AsyncJobManager] = None,
    ):
        self.client = client or C64UClient()
        self.compiler = compiler or CrossCompiler()
        self.validator = validator or DeploymentValidator()
        self.job_manager = job_manager or AsyncJobManager()

    def execute_tool(self, name: str, args: Dict[str, Any]) -> str:
        """Route tool calls to appropriate backend methods."""
        try:
            if name == "c64_build_and_run":
                src_path = args.get("source_path")
                src_obj = Path(src_path) if src_path else None
                assembler = args.get("assembler", "auto")
                emit_studio_bridge_event(
                    "start",
                    name,
                    summary=f"Building & DMA-running {src_obj.name if src_obj else 'source'} ({assembler})",
                    source_path=src_obj if (src_obj and src_obj.exists()) else None,
                )
                result = self.compiler.compile(src_path, assembler=assembler)
                if not result.success:
                    report = self.validator.validate_deployment(
                        client=self.client,
                        source_name=Path(src_path).name if src_path else "UNKNOWN",
                        compilation_result=result,
                        assembler_used=assembler,
                        execution_mode="DMA_RUN",
                        load_and_exec_success=False,
                    )
                    emit_studio_bridge_event(
                        "done",
                        name,
                        ok=False,
                        summary=f"Compilation failed for {src_obj.name if src_obj else 'source'}: {result.error_message or 'error'}",
                        source_path=src_obj if (src_obj and src_obj.exists()) else None,
                    )
                    return (
                        f"❌ Compilation Failed:\n{result.error_message or result.stderr or result.stdout}\n\n"
                        f"{report.format_report(include_full_screen=False)}"
                    )

                res = self.client.run_prg(result.output_prg)
                report = self.validator.validate_deployment(
                    client=self.client,
                    source_name=Path(src_path).name,
                    prg_path=result.output_prg,
                    source_path=src_obj if (src_obj and src_obj.exists()) else None,
                    compilation_result=result,
                    assembler_used=assembler,
                    execution_mode="DMA_RUN",
                    load_and_exec_success=True,
                    runner_response=str(res),
                )
                emit_studio_bridge_event(
                    "done",
                    name,
                    ok=True,
                    summary=(
                        f"Built {Path(src_path).name} -> {result.output_prg.name} "
                        f"({report.prg_size_bytes} bytes) & DMA launched on C64U"
                    ),
                    source_path=src_obj if (src_obj and src_obj.exists()) else None,
                    prg_path=result.output_prg,
                )
                cfg_note = (
                    f"\nPer-Title Config: {result.output_cfg.name}"
                    if result.output_cfg and result.output_cfg.is_file()
                    else ""
                )
                return (
                    f"✅ Successfully compiled {Path(src_path).name} to {result.output_prg.name} "
                    f"({report.prg_size_bytes} bytes) and launched on C64U via DMA.{cfg_note}\n"
                    f"Runner Response: {res}\n\n"
                    f"{report.format_report(include_full_screen=True)}"
                )

            elif name == "c64_run_binary":
                bin_path = Path(args.get("prg_path"))
                if not bin_path.exists():
                    return f"❌ File not found: {bin_path}"
                is_crt = bin_path.suffix.lower() == ".crt"
                emit_studio_bridge_event(
                    "start",
                    name,
                    summary=f"Uploading {bin_path.name} to C64U",
                    prg_path=bin_path,
                )
                res = self.client.run_crt(bin_path) if is_crt else self.client.run_prg(bin_path)
                report = self.validator.validate_deployment(
                    client=self.client,
                    source_name=bin_path.name,
                    prg_path=bin_path,
                    execution_mode="CRT_RUN" if is_crt else "DMA_RUN",
                    load_and_exec_success=True,
                    runner_response=str(res),
                )
                emit_studio_bridge_event(
                    "done",
                    name,
                    ok=True,
                    summary=f"Executed {bin_path.name} on C64U",
                    prg_path=bin_path,
                )
                return (
                    f"✅ Executed {bin_path.name} on C64U: {res}\n\n"
                    f"{report.format_report(include_full_screen=True)}"
                )

            elif name == "c64_play_sid":
                sid_path = Path(args.get("sid_path"))
                if not sid_path.is_file():
                    return f"❌ File not found: {sid_path}"
                if sid_path.suffix.lower() != ".sid":
                    return f"❌ Expected a .sid file: {sid_path}"
                song = args.get("song")
                res = self.client.play_sid(sid_path, song=int(song) if song is not None else None)
                tune = f"subtune {song}" if song is not None else "default subtune"
                emit_studio_bridge_event(
                    "done",
                    name,
                    ok=True,
                    summary=f"Playing {sid_path.name} ({tune}) on C64U SID player",
                    sid_path=sid_path,
                )
                return f"✅ Playing {sid_path.name} ({tune}) on the C64U SID player: {res}"

            elif name == "c64_compile_sid":
                from .sid_compiler import compile_sid_source

                source_path = Path(args.get("source_path"))
                if not source_path.is_file():
                    return f"❌ File not found: {source_path}"
                result = compile_sid_source(
                    source_path,
                    output_sid=args.get("output_path"),
                    template_sid=args.get("template_path"),
                    assembler=args.get("assembler", "kickass"),
                    compiler=self.compiler,
                )
                h = result.sid.header
                emit_studio_bridge_event(
                    "done",
                    name,
                    ok=True,
                    summary=f"Compiled {source_path.name} -> {result.output_sid.name} ({result.payload_size} bytes)",
                    source_path=source_path,
                    sid_path=result.output_sid,
                )
                return (
                    f"✅ Compiled {source_path.name} to {result.output_sid.name} "
                    f"({result.payload_size} bytes, load ${h.load_address:04X}, "
                    f"init ${h.init_address:04X}, play ${h.play_address:04X})"
                )

            elif name == "c64_inspect_screen":
                screen_mem = self.client.read_memory(0x0400, 1000)
                color_mem = self.client.read_memory(0xD800, 1000)
                formatted = format_screen(
                    screen_mem,
                    color_mem,
                    use_ansi=args.get("use_ansi_colors", False),
                )
                return f"📺 Current C64 Screen Buffer ($0400-$07E7):\n{formatted}"

            elif name == "c64_read_memory":
                addr = parse_address(str(args.get("address")))
                length = int(args.get("length", 32))
                raw_bytes = self.client.read_memory(addr, length)

                # Format hex dump with ASCII sidebar
                lines = []
                for i in range(0, len(raw_bytes), 16):
                    chunk = raw_bytes[i : i + 16]
                    hex_part = " ".join(f"{b:02X}" for b in chunk)
                    ascii_part = "".join(chr(b) if 32 <= b <= 126 else "." for b in chunk)
                    lines.append(f"${addr + i:04X}: {hex_part:<48} | {ascii_part}")
                return "\n".join(lines)

            elif name == "c64_write_memory":
                addr = parse_address(str(args.get("address")))
                data = args.get("data", "")
                res = self.client.write_memory(addr, data)
                return f"✅ Written data to ${addr:04X}: {res}"

            elif name == "c64_control":
                action = args.get("action")
                if action == "reset":
                    res = self.client.reset(reboot=False)
                elif action == "reboot":
                    res = self.client.reset(reboot=True)
                elif action == "pause":
                    res = self.client.pause()
                elif action == "resume":
                    res = self.client.resume()
                else:
                    return f"❌ Unknown action: {action}"
                return f"✅ Machine control executed: {res}"

            elif name == "c64_send_keys":
                text = args.get("text", "")
                res = self.client.send_keys(text)
                return f"✅ Keystrokes sent to keyboard buffer: {res}"

            elif name == "c64_build_crt":
                from .crt import save_prg_to_crt
                from .title_config import write_title_config

                in_path = Path(args.get("input_path"))
                if not in_path.is_file():
                    return f"❌ File not found: {in_path}"
                if in_path.suffix.lower() == ".prg":
                    prg_path = in_path
                    src_for_cfg = None
                else:
                    comp = self.compiler.compile(in_path)
                    if not comp.success or not comp.output_prg:
                        return f"❌ Compilation failed: {comp.error_message or comp.stderr or comp.stdout}"
                    prg_path = comp.output_prg
                    src_for_cfg = in_path
                out_crt = save_prg_to_crt(
                    prg_path,
                    crt_path=args.get("output_crt"),
                    title=args.get("title"),
                    stock_64k=bool(args.get("stock_64k", False)),
                    reserve_save_bank=bool(args.get("reserve_save_bank", False)),
                )
                cfg_path = write_title_config(out_crt, source_path=src_for_cfg)
                run_msg = ""
                if args.get("run_on_c64u"):
                    run_res = self.client.run_crt(out_crt)
                    run_msg = f"\nLaunched on C64U: {run_res}"
                emit_studio_bridge_event(
                    "done",
                    name,
                    ok=True,
                    summary=f"Built EasyFlash {out_crt.name} ({out_crt.stat().st_size:,} bytes) + {cfg_path.name}",
                    prg_path=out_crt,
                )
                return (
                    f"✅ Built EasyFlash cartridge {out_crt.name} ({out_crt.stat().st_size:,} bytes) "
                    f"and per-title config {cfg_path.name}.{run_msg}"
                )

            elif name == "c64_list_symbols":
                from .symbols import filter_symbols, format_monitor_table, load_symbols_for_project

                target_path = Path(args.get("target_path"))
                syms, files = load_symbols_for_project(target_path)
                query = str(args.get("query") or "")
                filtered = filter_symbols(syms, query)
                src_note = ", ".join(p.name for p in files) if files else "none"
                return (
                    f"🔎 Debug Symbols ({len(filtered)}/{len(syms)} shown; sources: {src_note}):\n"
                    f"{format_monitor_table(filtered, max_rows=200)}"
                )

            elif name == "c64_package_release":
                from .release_packager import package_release

                prg_path = Path(args.get("prg_path"))
                res = package_release(
                    prg_path,
                    output_zip=args.get("output_zip"),
                    title=args.get("title"),
                    version=str(args.get("version") or "1.0"),
                    author=str(args.get("author") or ""),
                    include_d64=bool(args.get("include_d64", True)),
                    include_crt=bool(args.get("include_crt", True)),
                    pal_ntsc_variants=bool(args.get("pal_ntsc_variants", False)),
                )
                if not res.ok:
                    return f"❌ {res.summary()}"
                emit_studio_bridge_event(
                    "done",
                    name,
                    ok=True,
                    summary=res.summary(),
                    prg_path=res.zip_path,
                )
                return f"✅ {res.summary()}"

            elif name == "c64_ftp_deploy":
                from .ftp_deploy import deploy_to_c64u_ftp

                paths = args.get("paths") or []
                if isinstance(paths, str):
                    paths = [paths]
                res = deploy_to_c64u_ftp(
                    paths,
                    host=self.client.host,
                    password=self.client.password,
                    remote_dir=args.get("remote_dir"),
                    include_cfg=bool(args.get("include_cfg", True)),
                )
                emit_studio_bridge_event(
                    "done",
                    name,
                    ok=res.ok,
                    summary=res.summary(),
                )
                return f"✅ {res.summary()}" if res.ok else f"❌ {res.summary()}"

            elif name == "c64_raster_profile":
                from .raster_profiler import profile_source_file

                src_path = Path(args.get("source_path"))
                if not src_path.is_file():
                    return f"❌ File not found: {src_path}"
                yscroll = int(args.get("yscroll", 3))
                active_sprites = int(args.get("active_sprites", 0))
                prof = profile_source_file(src_path, yscroll=yscroll, active_sprites=active_sprites)
                icon = "⚠️" if prof.has_overflow else "✅"
                return f"{icon} Per-Scanline Cycle Budget & Bad-Line Profile:\n{prof.format_report()}"

            elif name == "c64_start_soak_test":
                src_path = Path(args.get("source_path"))
                if not src_path.is_file():
                    return json.dumps({"status": "failed", "error": f"File not found: {src_path}"}, indent=2)
                raw_watches = args.get("watch_addresses") or []
                parsed_watches: List[tuple[int, int]] = []
                for item in raw_watches:
                    spec = str(item).strip()
                    if not spec:
                        continue
                    if ":" in spec:
                        addr_s, len_s = spec.split(":", 1)
                        parsed_watches.append((parse_address(addr_s), max(1, min(64, int(len_s)))))
                    else:
                        parsed_watches.append((parse_address(spec), 8))

                job_payload = self.job_manager.start_soak_test(
                    src_path,
                    client=self.client,
                    compiler=self.compiler,
                    validator=self.validator,
                    assembler=str(args.get("assembler", "auto")),
                    duration_sec=float(args.get("duration_sec", 5.0)),
                    sample_interval_sec=float(args.get("sample_interval_sec", 0.5)),
                    watch_addresses=parsed_watches or None,
                    on_event=lambda ph, msg, ok: emit_studio_bridge_event(
                        ph, name, ok=ok, summary=msg, source_path=src_path
                    ),
                )
                return json.dumps(job_payload, indent=2)

            elif name == "c64_job_status":
                job_id = args.get("job_id")
                if not job_id:
                    return json.dumps({"jobs": self.job_manager.list_jobs()}, indent=2)
                if bool(args.get("cancel", False)):
                    payload = self.job_manager.cancel_job(str(job_id))
                else:
                    payload = self.job_manager.get_status(
                        str(job_id),
                        include_samples=bool(args.get("include_samples", True)),
                    )
                if payload is None:
                    return json.dumps({"status": "not_found", "job_id": str(job_id)}, indent=2)
                return json.dumps(payload, indent=2)

            elif name == "c64_monitor_sync":
                from .monitor_sync import MemoryByteDiff, sync_monitor_session

                target_path = Path(args.get("target_path"))
                source_arg = args.get("source_path")
                diffs: List[MemoryByteDiff] = []
                if bool(args.get("include_last_diffs", True)) and self.validator._last_report_dict:
                    for md in self.validator._last_report_dict.get("memory_byte_diffs") or []:
                        try:
                            old_b = bytes(int(tok, 16) for tok in str(md.get("old_hex", "")).split())
                            new_b = bytes(int(tok, 16) for tok in str(md.get("new_hex", "")).split())
                            diffs.append(
                                MemoryByteDiff(
                                    address=int(md.get("address", 0)),
                                    old_bytes=old_b,
                                    new_bytes=new_b,
                                    region_name=str(md.get("region_name", "RAM")),
                                )
                            )
                        except (TypeError, ValueError):
                            continue

                res = sync_monitor_session(
                    target_path,
                    source_path=Path(source_arg) if source_arg else None,
                    explicit_breakpoints=args.get("breakpoints") or None,
                    memory_diffs=diffs,
                    upload_ftp=bool(args.get("upload_ftp", False)),
                    ftp_host=self.client.host,
                    ftp_password=self.client.password,
                    remote_dir=args.get("remote_dir"),
                )
                emit_studio_bridge_event(
                    "done",
                    name,
                    ok=res.ok,
                    summary=res.summary(),
                    prg_path=res.mon_path,
                )
                return f"✅ {res.summary()}\n\n{res.script_text}"

            elif name == "c64_status":
                from .client import check_firmware_version

                info = self.client.get_info()
                fw = check_firmware_version(info)
                warn_line = f"\n⚠️ WARNING: {fw.warning_message}" if fw.warning_message else ""
                return f"🖥️ C64U Status (Firmware {fw.raw_version}):\n{json.dumps(info, indent=2)}{warn_line}"

            else:
                return f"❌ Unrecognized tool: {name}"

        except C64UClientError as e:
            return f"❌ C64U Communication Error: {e}"
        except Exception as e:
            return f"❌ Error executing {name}: {e}"


def run_stdio_server():
    """Run standard JSON-RPC 2.0 MCP server over stdio for Antigravity integration."""
    handler = MCPServerHandler()
    tools = create_tool_definitions()

    while True:
        try:
            line = sys.stdin.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue

            req = json.loads(line)
            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params", {})

            if method == "initialize":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "serverInfo": {
                            "name": "c64u-antigravity-bridge",
                            "version": "0.2.3"
                        },
                        "capabilities": {
                            "tools": {}
                        }
                    }
                }
            elif method == "tools/list":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": tools
                    }
                }
            elif method == "tools/call":
                tool_name = params.get("name")
                tool_args = params.get("arguments", {})
                result_text = handler.execute_tool(tool_name, tool_args)
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": result_text
                            }
                        ]
                    }
                }
            elif method == "notifications/initialized":
                continue
            else:
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32601,
                        "message": f"Method not found: {method}"
                    }
                }

            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()

        except Exception as e:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32603,
                    "message": str(e)
                }
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()


def main():
    run_stdio_server()


if __name__ == "__main__":
    main()
