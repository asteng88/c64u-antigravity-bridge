"""
Tests for C64U Firmware 1.2.1 features:
1. Persistent FTP deploy client using stdlib `ftplib` (`.prg`, `.d64`, `.crt` + sibling `.cfg`)
2. Expanded Pydantic v2 per-title `.cfg` (turbo, REU, cartridge settings) + Heliscape/Tornado configs
3. Firmware `< 1.2.1` awareness via `httpx` and Built-in Monitor hint in Validation Report
4. EasyFlash `.crt` save-bank reservation & `Shift+F7` Export CRT binding
5. C64U Studio naming & backwards-compatible aliases
6. Made For U(ltimate) game template (REU + Turbo detection) and 1 MHz compatibility validation check
"""

from __future__ import annotations

import ftplib
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from c64u_studio.client import (
    C64UClient,
    MIN_RECOMMENDED_FIRMWARE,
    check_firmware_version,
    parse_firmware_version,
)
from c64u_studio.crt import BANK_HALF_SIZE, prg_to_crt, read_crt
from c64u_studio.ftp_deploy import C64UFTPDeployer, deploy_to_c64u_ftp
from c64u_studio.project import create_made_for_u_game
from c64u_studio.server import MCPServerHandler
from c64u_studio.title_config import TitleConfig, infer_title_config, parse_title_cfg
from c64u_studio.validation_report import DeploymentValidator


REPO_ROOT = Path(__file__).resolve().parent.parent
GAME_CHECK = REPO_ROOT / "tools" / "gamecheck" / "game_check.py"
BUILD_TOOL = REPO_ROOT / "tools" / "build" / "build_tool.py"


class _FakeFTP:
    """In-memory stdlib-compatible `ftplib.FTP` fake to test persistent uploads cleanly."""

    def __init__(self):
        self.connected_to = None
        self.logged_in = None
        self.passive = None
        self.cwd_path = "/"
        self.dirs = {"/"}
        self.files: dict[str, bytes] = {}
        self.closed = False

    def connect(self, host, port=21, timeout=None):
        self.connected_to = (host, port, timeout)

    def login(self, user="anonymous", passwd=""):
        self.logged_in = (user, passwd)

    def set_pasv(self, val):
        self.passive = val

    def cwd(self, pathname):
        if pathname == "/":
            self.cwd_path = "/"
            return
        cand = pathname if pathname.startswith("/") else (
            f"/{pathname}" if self.cwd_path == "/" else f"{self.cwd_path}/{pathname}"
        )
        if cand not in self.dirs:
            raise ftplib.error_perm(f"550 {cand}: No such directory")
        self.cwd_path = cand

    def mkd(self, dirname):
        cand = dirname if dirname.startswith("/") else (
            f"/{dirname}" if self.cwd_path == "/" else f"{self.cwd_path}/{dirname}"
        )
        self.dirs.add(cand)
        return cand

    def storbinary(self, cmd, fp, blocksize=8192):
        assert cmd.startswith("STOR ")
        fname = cmd[5:].strip()
        full = f"{self.cwd_path.rstrip('/')}/{fname}"
        self.files[full] = fp.read()

    def nlst(self):
        prefix = self.cwd_path.rstrip("/") + "/"
        return [k[len(prefix):] for k in self.files if k.startswith(prefix)]

    def quit(self):
        self.closed = True

    def close(self):
        self.closed = True


def test_ftp_deploy_uploads_prg_d64_crt_and_sibling_cfg(tmp_path):
    prg = tmp_path / "mappy.prg"
    d64 = tmp_path / "mappy.d64"
    crt = tmp_path / "mappy.crt"
    cfg = tmp_path / "mappy.cfg"
    prg.write_bytes(b"\x01\x08\x00\x00")
    d64.write_bytes(b"\x00" * 256)
    crt.write_bytes(b"C64 CARTRIDGE   " + b"\x00" * 48)
    cfg.write_text("[U64 Specific Settings]\nSystem Mode=PAL\n", encoding="utf-8")

    fake_ftp = _FakeFTP()
    deployer = C64UFTPDeployer(
        host="192.168.1.64",
        port=21,
        password="secret",
        remote_dir="/SD/games/mappy",
        ftp_factory=lambda: fake_ftp,
    )
    res = deployer.deploy_files([prg, d64, crt], include_cfg=True)

    assert res.ok is True
    assert fake_ftp.connected_to[:2] == ("192.168.1.64", 21)
    assert fake_ftp.logged_in == ("anonymous", "secret")
    assert fake_ftp.passive is True
    assert set(res.uploaded_files) == {"mappy.prg", "mappy.d64", "mappy.crt", "mappy.cfg"}
    assert "/SD/games/mappy/mappy.crt" in fake_ftp.files
    assert "/SD/games/mappy/mappy.cfg" in fake_ftp.files
    assert res.total_bytes == prg.stat().st_size + d64.stat().st_size + crt.stat().st_size + cfg.stat().st_size


def test_per_title_cfg_reu_turbo_cart_and_heliscape_tornado():
    cfg = TitleConfig(
        title="MAPPY",
        video_standard="PAL",
        sid_model="6581",
        cpu_speed_mhz=8,
        turbo_control="U64 Turbo Registers",
        reu_enabled=True,
        reu_size="16mb",  # normalized via Pydantic v2 validator
        cartridge_preference="EasyFlash",
    )
    assert cfg.reu_size == "16 MB"
    parsed = parse_title_cfg(cfg.render_cfg())
    assert parsed["U64 Specific Settings"]["CPU Speed"] == "8"
    assert parsed["U64 Specific Settings"]["Turbo Control"] == "U64 Turbo Registers"
    assert parsed["C64 and Cartridge Settings"]["RAM Expansion Unit"] == "Enabled"
    assert parsed["C64 and Cartridge Settings"]["REU Size"] == "16 MB"
    assert parsed["C64 and Cartridge Settings"]["Cartridge Preference"] == "EasyFlash"

    # Inline @c64u directives for REU, turbo, and cart
    inferred = infer_title_config(
        manifest_path=REPO_ROOT / "game_dev" / "Heliscape" / "build.py",
    )
    assert inferred.title == "HELISCAPE"
    assert inferred.cpu_speed_mhz == 1
    assert inferred.reu_enabled is False
    assert inferred.cartridge_preference == "None"
    assert (REPO_ROOT / "game_dev" / "Heliscape" / "heliscape.cfg").is_file()
    assert (REPO_ROOT / "game_dev" / "tornado" / "game" / "tornado.cfg").is_file()


def test_firmware_awareness_and_monitor_hint_in_validation_report(tmp_path):
    assert parse_firmware_version({"version": "1.2.1 (build 302)"})[1] == (1, 2, 1)

    old_fw = check_firmware_version({"version": "1.1.0"})
    assert old_fw.is_below_recommended is True
    assert old_fw.supports_monitor is False
    assert MIN_RECOMMENDED_FIRMWARE in (old_fw.warning_message or "")

    ok_fw = check_firmware_version({"version": "1.2.1"})
    assert ok_fw.is_below_recommended is False
    assert ok_fw.supports_monitor is True
    assert ok_fw.warning_message is None

    # Validate report surfaces both firmware warning and Break Into Monitor hint + symbols
    prg = tmp_path / "demo.prg"
    prg.write_bytes(struct.pack("<H", 0x0810) + b"\x78\xA9\x00\x8D\x20\xD0\x60")
    sym = tmp_path / "demo.sym"
    sym.write_text(".label start=$0810\n.label main_loop=$0820\n", encoding="utf-8")

    fake_client = MagicMock(spec=C64UClient)
    fake_client.host = "192.168.1.64"
    fake_client.port = 80
    fake_client.get_info.return_value = {"version": "1.1.4", "product": "C64 Ultimate"}
    fake_client.read_memory.side_effect = lambda addr, length: bytes([0x20] * length)

    validator = DeploymentValidator(state_file=tmp_path / "state.json")
    report = validator.validate_deployment(
        client=fake_client,
        source_name="demo.asm",
        prg_path=prg,
        load_and_exec_success=True,
        settle_delay_sec=0.0,
    )
    txt = report.format_report(include_full_screen=False)
    assert report.firmware_warning is not None
    assert "below recommended 1.2.1" in txt
    assert "BREAK INTO MONITOR HINT" in txt
    assert "d 0810" in txt
    assert "start=$0810" in txt

    # MCP c64_status also warns on firmware < 1.2.1
    handler = MCPServerHandler(client=fake_client, validator=validator)
    status_out = handler.execute_tool("c64_status", {})
    assert "WARNING" in status_out and "1.2.1" in status_out


def test_easyflash_save_bank_and_c64u_studio_branding():
    prg = struct.pack("<H", 0x0810) + b"\xA9\x01\x8D\x20\xD0\x60" * 10
    crt_bytes = prg_to_crt(prg, title="MAPPY", reserve_save_bank=True)
    img = read_crt(crt_bytes)
    save_chips = [c for c in img.chips if c.bank == 63 and c.load_address == 0x8000]
    assert len(save_chips) == 1
    assert save_chips[0].size == BANK_HALF_SIZE
    assert save_chips[0].data == b"\xff" * BANK_HALF_SIZE

    from c64u_studio.c64_studio import C64StudioApp, C64UStudioApp

    assert C64UStudioApp is C64StudioApp
    assert any(b.key == "shift+f7" and b.action == "compile_crt" for b in C64UStudioApp.BINDINGS)
    assert (REPO_ROOT / "C64U-Studio.bat").is_file()


def test_made_for_u_template_and_1mhz_compatibility_check(tmp_path):
    manifest = create_made_for_u_game("Hyper Nova", tmp_path)
    asm_file = manifest.parent / "hyper_nova.asm"
    assert manifest.is_file() and asm_file.is_file()

    asm_text = asm_file.read_text(encoding="utf-8")
    assert "detect_reu:" in asm_text
    assert "detect_turbo:" in asm_text
    assert "$DF00" in asm_text

    manifest_text = manifest.read_text(encoding="utf-8")
    assert "CHECK_1MHZ = True" in manifest_text
    assert '"reu_enabled": True' in manifest_text
    assert '"turbo_control": "U64 Turbo Registers"' in manifest_text

    # 1. Verify a deliberately REU-dependent PRG (infinite $DF00 poll loop) FAILS --check-1mhz
    #    $0810: LDA $DF00 (AD 00 DF); AND #$40 (29 40); BEQ $0810 (F0 F9)
    bad_prg = tmp_path / "reu_hang.prg"
    bad_prg.write_bytes(struct.pack("<H", 0x0810) + bytes([0xAD, 0x00, 0xDF, 0x29, 0x40, 0xF0, 0xF9]))
    bad_res = subprocess.run(
        [sys.executable, str(GAME_CHECK), str(bad_prg), "--frames", "30", "--check-1mhz"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_res.returncode == 1
    assert "1MHZ / NO-REU HANG" in bad_res.stdout

    # 2. If Java is installed, build the Made For U(ltimate) starter project and verify it PASSES --check-1mhz!
    if shutil.which("java") is not None:
        build_res = subprocess.run(
            [sys.executable, str(BUILD_TOOL), str(manifest), "--crt", "--check-1mhz"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert build_res.returncode == 0, build_res.stdout + build_res.stderr
        assert "1 MHz stock compatibility: PASS" in build_res.stdout
        assert (manifest.parent / "hyper_nova.crt").is_file()
        assert (manifest.parent / "hyper_nova.cfg").is_file()
