"""
C64U Antigravity Bridge
Connecting Google Antigravity to the Commodore 64 Ultimate (C64U) for real-time 6502 development.
"""

__version__ = "0.2.3"
__author__ = "Andrew Thomas"

from .async_jobs import AsyncJobManager, AsyncJobRecord, SoakSample
from .client import (
    MIN_RECOMMENDED_FIRMWARE,
    C64UClient,
    C64UClientError,
    FirmwareStatus,
    check_firmware_version,
    parse_firmware_version,
)
from .compiler import CrossCompiler
from .crt import (
    STOCK_64K_BANKS,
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
from .error_log import append_build_error, classify_build_error, get_build_error_log_path
from .ftp_deploy import (
    C64UFTPDeployer,
    C64UFTPDeployError,
    DEFAULT_C64U_FTP_DIR,
    DEFAULT_C64U_FTP_PORT,
    FTPDeployResult,
    deploy_to_c64u_ftp,
)
from .ftp_server import C64StudioFTPServer, FTPServerStatus, get_lan_ip, is_lan_ip
from .monitor_sync import (
    MemoryByteDiff,
    MonitorBreakpoint,
    MonitorSyncResult,
    build_monitor_script,
    diff_memory_snapshots,
    extract_breakpoints_from_source,
    sync_monitor_session,
)
from .raster_profiler import (
    RasterProfileReport,
    RasterSegmentProfile,
    available_cycles_for_line,
    is_bad_line,
    profile_6502_asm,
    profile_oscar64_c,
    profile_python_c64,
    profile_source_file,
)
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
    "AsyncJobManager",
    "AsyncJobRecord",
    "C64Color",
    "C64StudioFTPServer",
    "C64UClient",
    "C64UClientError",
    "C64UFTPDeployError",
    "C64UFTPDeployer",
    "CrossCompiler",
    "DEFAULT_C64U_FTP_DIR",
    "DEFAULT_C64U_FTP_PORT",
    "DebugSymbol",
    "FTPDeployResult",
    "FTPServerStatus",
    "FirmwareStatus",
    "MIN_RECOMMENDED_FIRMWARE",
    "MemoryByteDiff",
    "MonitorBreakpoint",
    "MonitorSyncResult",
    "RasterProfileReport",
    "RasterSegmentProfile",
    "ReleasePackageResult",
    "STOCK_64K_BANKS",
    "SoakSample",
    "Sprite",
    "SpriteMode",
    "SpriteTool",
    "TitleConfig",
    "asm_to_crt",
    "asm_to_d64",
    "asm_to_tap",
    "append_build_error",
    "available_cycles_for_line",
    "banks_to_crt",
    "build_monitor_script",
    "build_release_readme",
    "check_firmware_version",
    "chip_packet",
    "classify_build_error",
    "copy_to_clipboard",
    "create_airwolf_sprite",
    "create_commodore_logo_sprite",
    "create_crt",
    "create_d64",
    "create_multicolor_airwolf_sprite",
    "crt_header",
    "deploy_to_c64u_ftp",
    "diff_memory_snapshots",
    "export_kickass_symbols",
    "export_vice_symbols",
    "extract_breakpoints_from_source",
    "filter_symbols",
    "format_monitor_table",
    "format_screen",
    "get_build_error_log_path",
    "get_lan_ip",
    "infer_title_config",
    "is_bad_line",
    "is_lan_ip",
    "load_symbols_for_project",
    "package_release",
    "parse_firmware_version",
    "parse_symbol_file",
    "parse_symbol_text",
    "parse_title_cfg",
    "prg_to_crt",
    "prg_to_tap",
    "profile_6502_asm",
    "profile_oscar64_c",
    "profile_python_c64",
    "profile_source_file",
    "read_crt",
    "read_d64",
    "save_prg_to_crt",
    "save_prg_to_d64",
    "save_prg_to_tap",
    "screen_code_to_ascii",
    "sync_monitor_session",
    "write_title_config",
]
