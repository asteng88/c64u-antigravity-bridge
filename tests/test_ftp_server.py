import ftplib
import io
import struct

import pytest

from c64u_bridge.crt import save_prg_to_crt
from c64u_bridge.d64 import save_prg_to_d64
from c64u_bridge.ftp_server import C64StudioFTPServer, is_lan_ip
from c64u_bridge.title_config import write_title_config


def test_is_lan_ip_allows_home_networks_and_blocks_public_ips():
    for ok_ip in ("127.0.0.1", "10.0.0.42", "172.16.2.64", "192.168.1.64", "169.254.10.20", "::1"):
        assert is_lan_ip(ok_ip) is True
    for bad_ip in ("8.8.8.8", "1.1.1.1", "203.0.113.10", "not-an-ip"):
        assert is_lan_ip(bad_ip) is False


def test_read_only_lan_ftp_server_serves_builds_and_blocks_writes(tmp_path):
    prg = tmp_path / "tornado.prg"
    prg.write_bytes(struct.pack("<H", 0x0810) + b"\xA9\x06\x8D\x20\xD0\x60")
    d64 = save_prg_to_d64(prg)
    crt = save_prg_to_crt(prg, title="TORNADO")
    cfg = write_title_config(prg)

    with C64StudioFTPServer(tmp_path, host="127.0.0.1", port=0, lan_only=True) as srv:
        st = srv.status()
        assert st.running is True
        assert st.port > 0
        assert st.url.startswith("ftp://127.0.0.1:")

        ftp = ftplib.FTP()
        ftp.connect("127.0.0.1", st.port, timeout=5)
        ftp.login()  # anonymous login for C64 Ultimate 1.2.1 FTP client

        listing = set(ftp.nlst())
        assert {"tornado.prg", "tornado.d64", "tornado.crt", "tornado.cfg"} <= listing

        # Pull .prg, .d64, .crt, and .cfg byte-for-byte
        for artifact in (prg, d64, crt, cfg):
            buf = io.BytesIO()
            ftp.retrbinary(f"RETR {artifact.name}", buf.write)
            assert buf.getvalue() == artifact.read_bytes()

        # Strictly read-only: uploads & deletes must be refused
        with pytest.raises(ftplib.error_perm):
            ftp.storbinary("STOR hijack.prg", io.BytesIO(b"nope"))
        with pytest.raises(ftplib.error_perm):
            ftp.delete("tornado.prg")

        ftp.quit()

    assert srv.is_running is False
