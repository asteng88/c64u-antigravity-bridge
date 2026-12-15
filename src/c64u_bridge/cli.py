"""
Hub Launcher for C64U Studio & C64U Antigravity Bridge.

Launches the full-screen Tkinter **C64U Studio** (`c64_studio.py`) multi-language IDE
(6502 Assembly, C/Oscar64, Python + Google Antigravity / Claude Code CLI) as the central
hub by default, while routing headless `mcp` and `deploy` invocations cleanly.
"""

from __future__ import annotations

import argparse
import sys
from typing import Optional


def _run_ftp_deploy_cli(argv: list[str]) -> None:
    from .ftp_deploy import DEFAULT_C64U_FTP_DIR, DEFAULT_C64U_FTP_PORT, deploy_to_c64u_ftp

    ap = argparse.ArgumentParser(
        prog="c64u-bridge deploy",
        description="Persist .prg, .d64, .crt (and sibling .cfg) files to C64U storage over FTP (ftplib).",
    )
    ap.add_argument("files", nargs="+", help="Build artifact(s) to upload (.prg, .d64, .crt, .cfg)")
    ap.add_argument("--host", help="C64U hostname or IP (defaults to C64U_HOST)")
    ap.add_argument("--port", type=int, default=None, help=f"C64U FTP port (default: {DEFAULT_C64U_FTP_PORT})")
    ap.add_argument("--user", default=None, help="FTP username (default: anonymous)")
    ap.add_argument("--password", default=None, help="FTP password (defaults to C64U_FTP_PASSWORD / C64U_PASSWORD)")
    ap.add_argument(
        "--remote-dir",
        default=None,
        help=f"Target storage directory on C64U (default: {DEFAULT_C64U_FTP_DIR})",
    )
    ap.add_argument("--no-cfg", action="store_true", help="Do not automatically upload sibling .cfg files")
    ns = ap.parse_args(argv)

    res = deploy_to_c64u_ftp(
        ns.files,
        host=ns.host,
        port=ns.port,
        username=ns.user,
        password=ns.password,
        remote_dir=ns.remote_dir,
        include_cfg=not ns.no_cfg,
    )
    print(res.summary())
    if not res.ok:
        sys.exit(1)


def main(argv: Optional[list[str]] = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)

    # Headless MCP server mode for AI agents
    if args and args[0].lower() == "mcp":
        from .server import run_stdio_server

        run_stdio_server()
        return

    # Persistent FTP deploy path (`c64u-bridge deploy game.crt --remote-dir /SD/games`)
    if args and args[0].lower() in ("deploy", "ftp-deploy"):
        _run_ftp_deploy_cli(args[1:])
        return

    # Subcommand aliases (`c64u-bridge c64u-studio`, `c64-studio`, `studio`, `tui`) -> boot into C64U Studio
    if args and args[0].lower() in ("c64u-studio", "c64-studio", "studio", "tui"):
        args = args[1:]

    from .c64_studio import main as run_studio_hub

    run_studio_hub(args)


if __name__ == "__main__":
    main()
