import struct
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import Mock

from c64u_bridge.crt import CRT_SIGNATURE, read_crt
from c64u_bridge.d64 import read_d64
from c64u_bridge.release_packager import package_release
from c64u_bridge.server import MCPServerHandler, create_tool_definitions
from c64u_bridge.symbols import (
    export_kickass_symbols,
    export_vice_symbols,
    filter_symbols,
    format_monitor_table,
    load_symbols_for_project,
    parse_symbol_text,
)
from c64u_bridge.title_config import TitleConfig, parse_title_cfg


REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_TOOL = REPO_ROOT / "tools" / "build" / "build_tool.py"


def _simple_prg() -> bytes:
    return struct.pack("<H", 0x0810) + bytes([0xA9, 0x06, 0x8D, 0x20, 0xD0, 0x60])


def test_symbol_parsers_for_kickass_vice_acme_and_cc65(tmp_path):
    # 1. KickAssembler -symbolfile (.sym) with namespace
    ka_text = (
        ".const VIC_BORDER=$d020\n"
        ".label start=$0810\n"
        ".namespace audio {\n"
        "  .label init=$1000\n"
        "  .label play=$1003\n"
        "}\n"
    )
    ka_syms = parse_symbol_text(ka_text, source_file="game.sym")
    by_name = {s.name: s for s in ka_syms}
    assert by_name["start"].address == 0x0810
    assert by_name["VIC_BORDER"].address == 0xD020 and by_name["VIC_BORDER"].kind == "const"
    assert by_name["audio.init"].address == 0x1000
    assert by_name["audio.play"].address == 0x1003

    # 2. VICE -vicesymbols (.vs)
    vs_text = "al C:0810 .start\nal C:0820 .main_loop\n"
    vs_syms = parse_symbol_text(vs_text, source_file="game.vs")
    assert [(s.name, s.address) for s in vs_syms] == [("start", 0x0810), ("main_loop", 0x0820)]

    # 3. ACME --symbollist (.lbl)
    acme_text = "start = $0810 ; unused\nirq_handler = $0900\n"
    acme_syms = parse_symbol_text(acme_text, source_file="game.lbl")
    assert [(s.name, s.address) for s in acme_syms] == [("start", 0x0810), ("irq_handler", 0x0900)]

    # 4. CC65 -Ln / Oscar64 (.lbl)
    cc65_text = "al 00080D ._main\nal 000840 ._draw_hud\n"
    cc65_syms = parse_symbol_text(cc65_text, source_file="game.lbl")
    assert [(s.name, s.address) for s in cc65_syms] == [("_main", 0x080D), ("_draw_hud", 0x0840)]

    # Filtering & exporters
    assert [s.name for s in filter_symbols(ka_syms, "1003")] == ["audio.play"]
    assert [s.name for s in filter_symbols(ka_syms, "$d020")] == ["VIC_BORDER"]
    assert "al C:0810 .start" in export_vice_symbols(ka_syms)
    assert ".label start=$0810" in export_kickass_symbols(ka_syms)
    assert "$0810" in format_monitor_table(ka_syms)

    # Project discovery merges sibling .sym & .vs cleanly
    prg = tmp_path / "demo.prg"
    prg.write_bytes(_simple_prg())
    (tmp_path / "demo.sym").write_text(ka_text, encoding="utf-8")
    loaded, files = load_symbols_for_project(prg)
    assert [f.name for f in files] == ["demo.sym"]
    assert len(loaded) == 4


def test_package_release_single_and_pal_ntsc_zip(tmp_path):
    prg = tmp_path / "spacerat.prg"
    prg.write_bytes(_simple_prg())

    # Single-region release archive (.prg + .d64 + .crt + .cfg + README.txt)
    res = package_release(
        prg,
        title="SPACE-RAT",
        version="1.2",
        author="Retro Dev",
        include_d64=True,
        include_crt=True,
        include_cfg=True,
        title_config=TitleConfig(title="SPACE-RAT", video_standard="PAL", sid_model="6581", joystick_port=2),
    )
    assert res.ok is True
    assert res.zip_path.is_file()
    assert res.zip_path.name == "spacerat_v1.2_release.zip"

    with zipfile.ZipFile(res.zip_path, "r") as zf:
        names = set(zf.namelist())
        assert names == {"spacerat.prg", "spacerat.d64", "spacerat.crt", "spacerat.cfg", "README.txt"}
        assert zf.read("spacerat.prg") == prg.read_bytes()
        assert read_d64(zf.read("spacerat.d64")).disk_name == "SPACE-RAT"
        assert read_crt(zf.read("spacerat.crt")).header.signature == CRT_SIGNATURE
        cfg_map = parse_title_cfg(zf.read("spacerat.cfg").decode("utf-8"))
        assert cfg_map["U64 Specific Settings"]["System Mode"] == "PAL"
        readme = zf.read("README.txt").decode("utf-8")
        assert "SPACE-RAT (v1.2)" in readme and "Retro Dev" in readme

    # Dual PAL + NTSC release archive (e.g. Pressure Cooker style)
    dual = package_release(
        prg,
        output_zip=tmp_path / "spacerat_dual.zip",
        title="SPACE-RAT",
        version="1.2",
        pal_ntsc_variants=True,
    )
    assert dual.ok is True
    with zipfile.ZipFile(dual.zip_path, "r") as zf:
        names = set(zf.namelist())
        assert {
            "PAL/spacerat_pal.prg",
            "PAL/spacerat_pal.d64",
            "PAL/spacerat_pal.crt",
            "PAL/spacerat_pal.cfg",
            "NTSC/spacerat_ntsc.prg",
            "NTSC/spacerat_ntsc.d64",
            "NTSC/spacerat_ntsc.crt",
            "NTSC/spacerat_ntsc.cfg",
            "README.txt",
        } == names
        assert parse_title_cfg(zf.read("PAL/spacerat_pal.cfg").decode("utf-8"))["U64 Specific Settings"]["System Mode"] == "PAL"
        assert parse_title_cfg(zf.read("NTSC/spacerat_ntsc.cfg").decode("utf-8"))["U64 Specific Settings"]["System Mode"] == "NTSC"


def test_build_tool_package_release_cli_and_mcp_tools(tmp_path):
    game_dir = tmp_path / "cooker"
    game_dir.mkdir()
    build_py = game_dir / "build.py"
    build_py.write_text(
        "import pathlib\n"
        'TITLE = "PRESSURE COOKER"\n'
        'TITLE_CONFIG = {"video_standard": "PAL", "sid_model": "8580", "joystick_port": 2}\n'
        "here = pathlib.Path(__file__).resolve().parent\n"
        '(here / "cooker.prg").write_bytes(bytes([0x10, 0x08, 0xA9, 0x05, 0x8D, 0x20, 0xD0, 0x60]))\n'
        '(here / "cooker.sym").write_text(".label start=$0810\\n", encoding="utf-8")\n',
        encoding="utf-8",
    )

    cli = subprocess.run(
        [sys.executable, str(BUILD_TOOL), str(build_py), "--package-release", "--release-version", "2.0", "--pal-ntsc"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli.returncode == 0, cli.stdout + cli.stderr
    assert (game_dir / "cooker_v2.0_release.zip").is_file()

    # Verify official 1.2.1 MCP tools are registered and work (and unofficial 3.15 ones removed)
    tool_names = {t["name"] for t in create_tool_definitions()}
    assert {"c64_build_crt", "c64_list_symbols", "c64_package_release"} <= tool_names
    assert "c64_send_joystick" not in tool_names

    handler = MCPServerHandler(client=Mock())
    sym_out = handler.execute_tool("c64_list_symbols", {"target_path": str(game_dir / "cooker.prg")})
    assert "$0810" in sym_out and "start" in sym_out

    zip_out = handler.execute_tool(
        "c64_package_release",
        {"prg_path": str(game_dir / "cooker.prg"), "title": "PRESSURE COOKER", "version": "2.1"},
    )
    assert "cooker_v2.1_release.zip" in zip_out
    assert (game_dir / "cooker_v2.1_release.zip").is_file()
