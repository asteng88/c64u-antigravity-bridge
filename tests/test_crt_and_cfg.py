import struct
import subprocess
import sys
from pathlib import Path

import pytest

from c64u_bridge.crt import (
    BANK_FULL_SIZE,
    BANK_HALF_SIZE,
    CHIP_TYPE_FLASH,
    CRT_HEADER_LEN,
    CRT_SIGNATURE,
    CRT_TYPE_EASYFLASH,
    CRT_TYPE_GMOD3,
    CRT_TYPE_MAGIC_DESK,
    CRT_TYPE_MAX_BYTES,
    MAX_BANKS_4MB,
    MAX_BANKS_8K_4MB,
    MAX_CARTRIDGE_BYTES,
    CRTChip,
    banks_to_crt,
    chip_packet,
    create_crt,
    crt_header,
    extract_basic_sys_entry,
    prg_to_crt,
    read_crt,
    save_prg_to_crt,
)
from c64u_bridge.title_config import (
    TitleConfig,
    infer_title_config,
    parse_title_cfg,
    write_title_config,
)


REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_TOOL = REPO_ROOT / "tools" / "build" / "build_tool.py"


def _make_basic_sys_prg(sys_addr: int = 0x0810, body: bytes = b"\xA9\x06\x8D\x20\xD0\x60") -> bytes:
    line_num = struct.pack("<H", 10)
    sys_tok = b"\x9e" + str(sys_addr).encode("ascii") + b"\x00"
    next_ptr = struct.pack("<H", 0x0801 + 4 + len(sys_tok))
    basic = next_ptr + line_num + sys_tok + b"\x00\x00"
    pad = b"\x00" * max(0, (sys_addr - 0x0801) - len(basic))
    return struct.pack("<H", 0x0801) + basic + pad + body


def test_crt_header_and_chip_packet_primitives():
    hdr = crt_header("TOKI REMASTERED", CRT_TYPE_MAGIC_DESK, exrom=0, game=1)
    assert len(hdr) == CRT_HEADER_LEN
    assert hdr[:16] == CRT_SIGNATURE

    pkt = chip_packet(bank=0, load=0x8000, data=b"\xEA" * BANK_HALF_SIZE)
    assert len(pkt) == 16 + BANK_HALF_SIZE
    assert pkt[:4] == b"CHIP"

    img = read_crt(hdr + pkt)
    assert img.header.name == "TOKI REMASTERED"
    assert img.header.hw_type == CRT_TYPE_MAGIC_DESK
    assert img.header.exrom == 0 and img.header.game == 1
    assert len(img.chips) == 1 and img.chips[0].load_address == 0x8000


def test_prg_to_crt_easyflash_layout_and_roundtrip(tmp_path):
    prg = _make_basic_sys_prg(0x0810, b"\xA9\x02\x8D\x20\xD0\x60" * 50)
    assert extract_basic_sys_entry(prg) == 0x0810

    crt_bytes = prg_to_crt(prg, title="TORNADO")
    img = read_crt(crt_bytes)

    assert img.header.signature == CRT_SIGNATURE
    assert img.header.header_length == CRT_HEADER_LEN
    assert img.header.hw_type == CRT_TYPE_EASYFLASH
    assert img.header.exrom == 1
    assert img.header.game == 0  # EasyFlash Ultimax boot mode
    assert img.header.name == "TORNADO"

    assert len(img.chips) == 3
    b0_lo, b0_hi, b1_lo = img.chips
    assert (b0_lo.bank, b0_lo.load_address, b0_lo.size) == (0, 0x8000, BANK_HALF_SIZE)
    assert (b0_hi.bank, b0_hi.load_address, b0_hi.size) == (0, 0xA000, BANK_HALF_SIZE)
    assert (b1_lo.bank, b1_lo.load_address, b1_lo.size) == (1, 0x8000, BANK_HALF_SIZE)

    magic, load_addr, payload_len, entry_addr, start_bank = struct.unpack_from("<12sHHHH", b0_lo.data, 0)
    assert magic == b"C64STUDIO-EF"
    assert load_addr == 0x0801
    assert payload_len == len(prg) - 2
    assert entry_addr == 0x0810
    assert start_bank == 1

    nmi, reset, irq = struct.unpack_from("<HHH", b0_hi.data, 0x1FFA)
    assert reset == 0xFF00
    assert nmi == 0xFF20 and irq == 0xFF20
    assert b0_hi.data[0x1F20] == 0x40  # RTI

    assert b1_lo.data[: len(prg) - 2] == prg[2:]

    prg_path = tmp_path / "tornado.prg"
    prg_path.write_bytes(prg)
    out_crt = save_prg_to_crt(prg_path)
    assert out_crt == tmp_path / "tornado.crt"
    assert read_crt(out_crt.read_bytes()).header.name == "TORNADO"


def test_crt_4mb_gmod3_and_multibank_limits():
    assert CRT_TYPE_MAX_BYTES[CRT_TYPE_GMOD3] == MAX_CARTRIDGE_BYTES

    # 4 MB GMod3 cartridge = 512 x 8 KB banks
    zero_8k = b"\x00" * BANK_HALF_SIZE
    gmod3_4mb = banks_to_crt([zero_8k] * MAX_BANKS_8K_4MB, title="TOKI 4MB", hw_type=CRT_TYPE_GMOD3)
    parsed = read_crt(gmod3_4mb)
    assert parsed.header.hw_type == CRT_TYPE_GMOD3
    assert parsed.bank_count == MAX_BANKS_8K_4MB
    assert parsed.total_rom_bytes == MAX_CARTRIDGE_BYTES

    # Over 4 MB fails clearly
    chips_over = [CRTChip(CHIP_TYPE_FLASH, b, 0x8000, zero_8k) for b in range(MAX_BANKS_4MB)]
    chips_over += [CRTChip(CHIP_TYPE_FLASH, b, 0xA000, zero_8k) for b in range(MAX_BANKS_4MB)]
    chips_over.append(CRTChip(CHIP_TYPE_FLASH, 0, 0x8000, zero_8k))
    with pytest.raises(ValueError, match="4 MB limit"):
        create_crt(chips_over, title="TOO BIG")


def test_title_config_pal_ntsc_sid_joystick_and_inference(tmp_path):
    cfg = TitleConfig(
        title="TORNADO",
        video_standard="NTSC",
        sid_model="8580",
        sid_address="$D400",
        second_sid_model="8580",
        second_sid_address="$D420",
        joystick_port=2,
        cpu_speed_mhz=1,
    )
    rendered = cfg.render_cfg()
    assert "Firmware 1.2.1" in rendered
    parsed = parse_title_cfg(rendered)

    assert parsed["U64 Specific Settings"]["System Mode"] == "NTSC"
    assert parsed["U64 Specific Settings"]["Joystick Swapper"] == "Normal"
    assert parsed["U64 Specific Settings"]["CPU Speed"] == "1"
    assert parsed["U64 Specific Settings"]["Turbo Control"] == "Off"
    assert parsed["U64 Specific Settings"]["Badline Timing"] == "Enabled"
    assert parsed["UltiSID Configuration"]["UltiSID 1 Filter Curve"] == "8580 Lo"
    assert parsed["UltiSID Configuration"]["UltiSID 1 Combined Waveforms"] == "8580"
    assert parsed["SID Addressing"]["UltiSID 1 Address"] == "$D400"
    assert parsed["SID Addressing"]["UltiSID 2 Address"] == "$D420"

    # Inference from source directives & manifest TITLE_CONFIG
    asm = tmp_path / "demo.asm"
    asm.write_text(
        "// @c64u video=NTSC sid=8580 joystick=port1 dual_sid=$D500\n"
        "lda $dc01\n",
        encoding="utf-8",
    )
    inferred = infer_title_config(source_path=asm)
    assert inferred.video_standard == "NTSC"
    assert inferred.sid_model == "8580"
    assert inferred.joystick_port == 1
    assert inferred.resolved_joystick_swapper() == "Swapped"
    assert inferred.second_sid_address == "$D500"

    manifest = tmp_path / "build.py"
    manifest.write_text(
        'TITLE = "NEBULA"\n'
        'TITLE_CONFIG = {"video_standard": "PAL", "sid_model": "6581", "joystick_port": 2}\n',
        encoding="utf-8",
    )
    prg_path = tmp_path / "nebula.prg"
    prg_path.write_bytes(_make_basic_sys_prg())
    out_cfg = write_title_config(prg_path, source_path=asm, manifest_path=manifest)
    parsed_m = parse_title_cfg(out_cfg.read_text(encoding="utf-8"))
    assert parsed_m["U64 Specific Settings"]["System Mode"] == "PAL"
    assert parsed_m["UltiSID Configuration"]["UltiSID 1 Filter Curve"] == "6581"


def test_build_tool_writes_crt_and_per_title_cfg_with_video_mode(tmp_path):
    game_dir = tmp_path / "cart_demo"
    game_dir.mkdir()
    build_py = game_dir / "build.py"
    build_py.write_text(
        "import pathlib\n"
        'TITLE = "CART DEMO"\n'
        'TITLE_CONFIG = {"video_standard": "PAL", "sid_model": "8580", "joystick_port": 2}\n'
        "here = pathlib.Path(__file__).resolve().parent\n"
        '(here / "cart_demo.prg").write_bytes(bytes([0x00, 0xC0, 0xA9, 0x05, 0x8D, 0x20, 0xD0, 0x60]))\n',
        encoding="utf-8",
    )

    res = subprocess.run(
        [sys.executable, str(BUILD_TOOL), str(build_py), "--crt", "--video", "NTSC"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert (game_dir / "cart_demo.prg").is_file()
    assert (game_dir / "cart_demo.crt").is_file()
    assert (game_dir / "cart_demo.cfg").is_file()

    cfg_map = parse_title_cfg((game_dir / "cart_demo.cfg").read_text(encoding="utf-8"))
    assert cfg_map["U64 Specific Settings"]["System Mode"] == "NTSC"
    assert cfg_map["UltiSID Configuration"]["UltiSID 1 Combined Waveforms"] == "8580"
