"""
C64U Antigravity Bridge
Connecting Google Antigravity to the Commodore 64 Ultimate (C64U) for real-time 6502 development.
"""

__version__ = "0.2.1"
__author__ = "Andrew Thomas"

from .client import C64UClient, C64UClientError
from .compiler import CrossCompiler
from .crt import (
    asm_to_crt,
    banks_to_crt,
    chip_packet,
    create_crt,
    crt_header,
    prg_to_crt,
    read_crt,
    save_prg_to_crt,
)
from .d64 import asm_to_d64, create_d64, read_d64, save_prg_to_d64
from .ftp_server import C64StudioFTPServer, FTPServerStatus, get_lan_ip, is_lan_ip
from .release_packager import ReleasePackageResult, build_release_readme, package_release
from .screen import format_screen, screen_code_to_ascii
from .sprite import (
    C64Color,
    Sprite,
    SpriteMode,
    SpriteTool,
    copy_to_clipboard,
    create_airwolf_sprite,
    create_commodore_logo_sprite,
    create_multicolor_airwolf_sprite,
)
from .symbols import (
    DebugSymbol,
    export_kickass_symbols,
    export_vice_symbols,
    filter_symbols,
    format_monitor_table,
    load_symbols_for_project,
    parse_symbol_file,
    parse_symbol_text,
)
from .tap import asm_to_tap, prg_to_tap, save_prg_to_tap
from .title_config import TitleConfig, infer_title_config, parse_title_cfg, write_title_config

__all__ = [
    "C64Color",
    "C64StudioFTPServer",
    "C64UClient",
    "C64UClientError",
    "CrossCompiler",
    "DebugSymbol",
    "FTPServerStatus",
    "ReleasePackageResult",
    "Sprite",
    "SpriteMode",
    "SpriteTool",
    "TitleConfig",
    "asm_to_crt",
    "asm_to_d64",
    "asm_to_tap",
    "banks_to_crt",
    "build_release_readme",
    "chip_packet",
    "copy_to_clipboard",
    "create_airwolf_sprite",
    "create_commodore_logo_sprite",
    "create_crt",
    "create_d64",
    "create_multicolor_airwolf_sprite",
    "crt_header",
    "export_kickass_symbols",
    "export_vice_symbols",
    "filter_symbols",
    "format_monitor_table",
    "format_screen",
    "get_lan_ip",
    "infer_title_config",
    "is_lan_ip",
    "load_symbols_for_project",
    "package_release",
    "parse_symbol_file",
    "parse_symbol_text",
    "parse_title_cfg",
    "prg_to_crt",
    "prg_to_tap",
    "read_crt",
    "read_d64",
    "save_prg_to_crt",
    "save_prg_to_d64",
    "save_prg_to_tap",
    "screen_code_to_ascii",
    "write_title_config",
]
