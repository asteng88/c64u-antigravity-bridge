"""
Read-Only Home-Network FTP Server for Commodore 64 Ultimate (Firmware 1.2.1).

Firmware 1.2.1 includes a built-in FTP client so the C64 Ultimate can browse a
LAN FTP server directly from its file browser and load `.prg`, `.d64`, `.crt`,
and sibling `.cfg` files without copying to SD — and builds remain available
after a reset.

Powered by `pyftpdlib`:
- Anonymous read-only permissions (`perm="elr"`: list, change dir, retrieve only).
- Restricted to private home-network / loopback IP ranges by default.
- Runs in a background daemon thread with clean start/stop lifecycle for C64 Studio.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, Tuple, Union

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

DEFAULT_FTP_BIND_HOST = "0.0.0.0"
DEFAULT_FTP_PORT = 2121
DEFAULT_LAN_NETWORKS: Tuple[ipaddress._BaseNetwork, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def is_lan_ip(ip_str: str, allowed_networks: Sequence[ipaddress._BaseNetwork] = DEFAULT_LAN_NETWORKS) -> bool:
    """Return True if `ip_str` belongs to an allowed private home-network or loopback range."""
    try:
        addr = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return any(addr in net for net in allowed_networks)


def get_lan_ip() -> str:
    """Best-effort discovery of this workstation's local LAN IPv4 address for display in C64 Studio."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Does not transmit packets; asks the OS routing table for the default outbound LAN interface
        sock.connect(("192.168.1.1", 80))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    try:
        hostname_ip = socket.gethostbyname(socket.gethostname())
        if hostname_ip:
            return hostname_ip
    except OSError:
        pass
    return "127.0.0.1"


@dataclass(frozen=True)
class FTPServerStatus:
    running: bool
    root_dir: Path
    bind_host: str
    port: int
    lan_ip: str
    lan_only: bool

    @property
    def url(self) -> str:
        display_host = self.lan_ip if self.bind_host in ("0.0.0.0", "") else self.bind_host
        return f"ftp://{display_host}:{self.port}"


class C64StudioFTPServer:
    """
    Background read-only FTP server serving a C64 Studio build directory so the
    C64 Ultimate (Firmware 1.2.1 FTP Client) can pull `.prg`, `.d64`, `.crt`, and
    `.cfg` files directly over the home network.
    """

    def __init__(
        self,
        root_dir: Union[str, Path],
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        lan_only: bool = True,
        allowed_networks: Sequence[ipaddress._BaseNetwork] = DEFAULT_LAN_NETWORKS,
        passive_ports: Optional[range] = None,
        banner: str = "C64 Studio Read-Only Build Server (C64 Ultimate 1.2.1)",
    ):
        self.root_dir = Path(root_dir).resolve()
        self.host = host if host is not None else os.getenv("C64U_FTP_SERVER_HOST", DEFAULT_FTP_BIND_HOST)
        if port is not None:
            self.port = int(port)
        elif os.getenv("C64U_FTP_SERVER_PORT"):
            self.port = int(os.environ["C64U_FTP_SERVER_PORT"])
        else:
            self.port = DEFAULT_FTP_PORT
        self.lan_only = lan_only
        self.allowed_networks = tuple(allowed_networks)
        self.passive_ports = passive_ports
        self.banner = banner

        self._server: Optional[FTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._actual_port: int = self.port
        self._lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    @property
    def actual_port(self) -> int:
        return self._actual_port

    def status(self) -> FTPServerStatus:
        return FTPServerStatus(
            running=self.is_running,
            root_dir=self.root_dir,
            bind_host=self.host,
            port=self._actual_port,
            lan_ip=get_lan_ip(),
            lan_only=self.lan_only,
        )

    def start(self, root_dir: Optional[Union[str, Path]] = None) -> FTPServerStatus:
        """Start the read-only LAN FTP server in a background daemon thread."""
        with self._lock:
            if root_dir is not None:
                self.root_dir = Path(root_dir).resolve()
            if self.is_running:
                return self.status()

            if not self.root_dir.is_dir():
                raise FileNotFoundError(f"FTP serve directory does not exist: {self.root_dir}")

            # Quiet pyftpdlib's default console logger unless explicitly configured
            ftp_logger = logging.getLogger("pyftpdlib")
            if not ftp_logger.handlers:
                ftp_logger.addHandler(logging.NullHandler())
            ftp_logger.setLevel(logging.WARNING)

            authorizer = DummyAuthorizer()
            # Strictly read-only: e=CWD, l=LIST/NLST/STAT, r=RETR
            authorizer.add_anonymous(str(self.root_dir), perm="elr")

            lan_only = self.lan_only
            allowed_nets = self.allowed_networks
            banner_txt = self.banner
            pasv_ports = self.passive_ports

            class _LanReadOnlyFTPHandler(FTPHandler):
                banner = banner_txt
                passive_ports = pasv_ports

                def on_connect(self) -> None:
                    if lan_only and not is_lan_ip(self.remote_ip, allowed_nets):
                        self.respond("421 Access denied: home network connections only.")
                        self.close_when_done()

            _LanReadOnlyFTPHandler.authorizer = authorizer

            server = FTPServer((self.host, self.port), _LanReadOnlyFTPHandler)
            server.max_cons = 16
            server.max_cons_per_ip = 8

            bound_addr = server.socket.getsockname()
            self._actual_port = int(bound_addr[1])
            self._server = server

            def _serve() -> None:
                try:
                    server.serve_forever(timeout=0.2, blocking=True, handle_exit=False)
                except Exception:
                    pass

            thread = threading.Thread(
                target=_serve,
                name=f"c64studio-ftp-{self._actual_port}",
                daemon=True,
            )
            self._thread = thread
            thread.start()
            return self.status()

    def stop(self) -> None:
        """Stop the background FTP server and release its listening socket."""
        with self._lock:
            server = self._server
            thread = self._thread
            self._server = None
            self._thread = None

        if server is not None:
            try:
                server.close_all()
            except Exception:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def restart(self, root_dir: Union[str, Path]) -> FTPServerStatus:
        """Restart the server pointing at a new build directory."""
        self.stop()
        return self.start(root_dir=root_dir)

    def __enter__(self) -> "C64StudioFTPServer":
        self.start()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.stop()


__all__ = [
    "C64StudioFTPServer",
    "DEFAULT_FTP_BIND_HOST",
    "DEFAULT_FTP_PORT",
    "DEFAULT_LAN_NETWORKS",
    "FTPServerStatus",
    "get_lan_ip",
    "is_lan_ip",
]
