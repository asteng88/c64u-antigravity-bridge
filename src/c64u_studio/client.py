"""
C64U REST API Client
Provides synchronous and asynchronous methods to interact with the Commodore 64 Ultimate (C64U) hardware.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import httpx

from .env import load_env

# Ensure .env is loaded
load_env()

MIN_RECOMMENDED_FIRMWARE = "1.2.1"
_FW_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


@dataclass(frozen=True)
class FirmwareStatus:
    """Parsed C64 Ultimate firmware version and 1.2.1 capability check."""

    raw_version: str
    parsed_version: Tuple[int, ...] = ()
    minimum_recommended: str = MIN_RECOMMENDED_FIRMWARE
    is_below_recommended: bool = False
    supports_monitor: bool = True
    supports_per_title_cfg: bool = True
    supports_ftp: bool = True
    warning_message: Optional[str] = None


def parse_firmware_version(
    info_or_version: Union[str, Dict[str, Any], None],
) -> Tuple[str, Tuple[int, ...]]:
    """Extract raw firmware version string and `(major, minor, patch)` tuple from C64U `/v1/info`."""
    raw = ""
    if isinstance(info_or_version, dict):
        for key in ("firmware_version", "firmware", "version", "product_version"):
            val = info_or_version.get(key)
            if val not in (None, ""):
                raw = str(val).strip()
                break
        if not raw and info_or_version.get("product"):
            raw = str(info_or_version["product"]).strip()
    elif info_or_version is not None:
        raw = str(info_or_version).strip()

    if not raw:
        return ("UNKNOWN", ())
    m = _FW_VERSION_RE.search(raw)
    if not m:
        return (raw, ())
    major = int(m.group(1))
    minor = int(m.group(2))
    patch = int(m.group(3)) if m.group(3) is not None else 0
    return (raw, (major, minor, patch))


def check_firmware_version(
    info_or_version: Union[str, Dict[str, Any], None],
    minimum: str = MIN_RECOMMENDED_FIRMWARE,
) -> FirmwareStatus:
    """Check whether a connected C64U reports firmware >= 1.2.1 and build a warning if older."""
    raw, parsed = parse_firmware_version(info_or_version)
    _, min_tuple = parse_firmware_version(minimum)
    if not min_tuple:
        min_tuple = (1, 2, 1)

    if parsed and parsed < min_tuple:
        warn = (
            f"C64U firmware {raw} is below recommended {minimum}. "
            f"Update to Firmware {minimum}+ for per-title .cfg auto-load, "
            f"the built-in machine code monitor, FTP storage support, and 4 MB .crt cartridges."
        )
        return FirmwareStatus(
            raw_version=raw,
            parsed_version=parsed,
            minimum_recommended=minimum,
            is_below_recommended=True,
            supports_monitor=False,
            supports_per_title_cfg=False,
            supports_ftp=False,
            warning_message=warn,
        )

    return FirmwareStatus(
        raw_version=raw,
        parsed_version=parsed,
        minimum_recommended=minimum,
        is_below_recommended=False,
        supports_monitor=True,
        supports_per_title_cfg=True,
        supports_ftp=True,
        warning_message=None,
    )


_PETSCII_KEY_TOKENS: Dict[str, int] = {
    "RETURN": 0x0D,
    "CR": 0x0D,
    "ENTER": 0x0D,
    "CLR": 0x93,
    "CLEAR": 0x93,
    "HOME": 0x13,
    "DEL": 0x14,
    "BS": 0x14,
    "INS": 0x94,
    "UP": 0x91,
    "DOWN": 0x11,
    "LEFT": 0x9D,
    "RIGHT": 0x1D,
    "RUN": 0x83,
    "STOP": 0x03,
}

KERNAL_KEYBUF_ADDR = 0x0277  # $0277-$0280: 10-byte C64 KERNAL keyboard buffer (KEYD)
KERNAL_KEYBUF_LEN_ADDR = 0x00C6  # $00C6: number of chars waiting in keyboard buffer (NDX)
KERNAL_KEYBUF_MAX = 10


def encode_petscii_keys(text: str) -> bytes:
    """Encode an ASCII/token command string into C64 PETSCII keyboard-buffer bytes.

    Supports ``\\r`` / ``\\n`` (both real control chars and literal two-char escapes
    from single-line GUI entries) as PETSCII RETURN (``$0D``), plus optional
    brace tokens such as ``{CLR}``, ``{HOME}``, ``{RETURN}``, ``{UP}``, ``{DOWN}``,
    ``{LEFT}``, ``{RIGHT}``, ``{DEL}``.
    """
    out = bytearray()
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        # Handle literal \r / \n typed into a single-line Entry widget
        if ch == "\\" and i + 1 < n and text[i + 1] in ("r", "n"):
            out.append(0x0D)
            i += 2
            continue
        # Handle {TOKEN} special keys
        if ch == "{":
            end = text.find("}", i + 1)
            if end != -1:
                tok = text[i + 1 : end].strip().upper()
                if tok in _PETSCII_KEY_TOKENS:
                    out.append(_PETSCII_KEY_TOKENS[tok])
                    i = end + 1
                    continue
        if ch in ("\r", "\n"):
            out.append(0x0D)
        else:
            code = ord(ch)
            if 0x61 <= code <= 0x7A:
                # Map ASCII lowercase a-z -> standard unshifted C64 BASIC A-Z ($41-$5A)
                out.append(code - 0x20)
            elif 0x20 <= code <= 0x5F:
                out.append(code)
            elif 0x00 <= code <= 0xFF:
                out.append(code)
        i += 1
    return bytes(out)


class C64UClientError(Exception):
    """Base exception for C64U client operations."""
    pass


class C64UClient:
    """Client for controlling the Commodore 64 Ultimate (C64U) via its HTTP REST API."""

    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        password: Optional[str] = None,
        timeout: float = 10.0,
    ):
        """
        Initialize the C64U REST client.
        
        Args:
            host: IP address or hostname of the C64U (defaults to env C64U_HOST or 'c64u.local').
            port: REST API port (defaults to env C64U_PORT or 80).
            password: Optional network security password (defaults to env C64U_PASSWORD).
            timeout: Request timeout in seconds.
        """
        self.host = host or os.getenv("C64U_HOST", "c64u.local")
        if port is not None:
            self.port = port
        elif os.getenv("C64U_PORT"):
            self.port = int(os.environ["C64U_PORT"])
        else:
            self.port = 80
        self.password = password or os.getenv("C64U_PASSWORD")
        self.timeout = timeout
        self.base_url = f"http://{self.host}:{self.port}/v1"

    def configure(
        self,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        password: Optional[str] = None,
        clear_password: bool = False,
    ) -> None:
        """Update C64U target host/IP, port, and optional network password live."""
        if host is not None:
            cleaned = host.strip()
            for prefix in ("http://", "https://"):
                if cleaned.lower().startswith(prefix):
                    cleaned = cleaned[len(prefix):]
            cleaned = cleaned.split("/", 1)[0].strip()
            self.host = cleaned or "c64u.local"
        if port is not None:
            self.port = int(port)
        if clear_password:
            self.password = None
        elif password is not None:
            self.password = password if password != "" else None
        self.base_url = f"http://{self.host}:{self.port}/v1"

    def _headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        if self.password:
            headers["X-Password"] = self.password
        return headers

    def get_info(self) -> Dict[str, Any]:
        """Fetch device information, firmware version, and hardware status."""
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.get(f"{self.base_url}/info", headers=self._headers())
                if res.status_code == 200:
                    return res.json()
                # Fallback to /about endpoint if /info is not present on older firmware
                about_res = client.get(f"{self.base_url}/about", headers=self._headers())
                about_res.raise_for_status()
                return about_res.json()
        except Exception as e:
            raise C64UClientError(f"Failed to connect to C64U at {self.base_url}: {e}") from e

    def check_firmware(self, minimum: str = MIN_RECOMMENDED_FIRMWARE) -> FirmwareStatus:
        """Query C64U `/v1/info` via `httpx` and validate the firmware version against 1.2.1."""
        info = self.get_info()
        return check_firmware_version(info, minimum=minimum)

    def run_prg(self, prg: Union[bytes, Path, str]) -> Dict[str, Any]:
        """
        DMA upload and execute a compiled Commodore 64 .prg binary immediately.
        
        Args:
            prg: Raw binary bytes or path to the .prg file.
        """
        data = prg.read_bytes() if isinstance(prg, Path) else (Path(prg).read_bytes() if isinstance(prg, str) else prg)
        url = f"{self.base_url}/runners:run_prg"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(url, content=data, headers=self._headers())
                res.raise_for_status()
                return res.json() if res.content else {"status": "success", "bytes_sent": len(data)}
        except Exception as e:
            raise C64UClientError(f"Failed to DMA run PRG: {e}") from e

    def load_prg(self, prg: Union[bytes, Path, str]) -> Dict[str, Any]:
        """DMA load a .prg into memory at its start address without automatic execution."""
        data = prg.read_bytes() if isinstance(prg, Path) else (Path(prg).read_bytes() if isinstance(prg, str) else prg)
        url = f"{self.base_url}/runners:load_prg"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(url, content=data, headers=self._headers())
                res.raise_for_status()
                return res.json() if res.content else {"status": "success", "bytes_sent": len(data)}
        except Exception as e:
            raise C64UClientError(f"Failed to DMA load PRG: {e}") from e

    def run_crt(self, crt: Union[bytes, Path, str]) -> Dict[str, Any]:
        """Upload and execute a Cartridge image (.crt)."""
        data = crt.read_bytes() if isinstance(crt, Path) else (Path(crt).read_bytes() if isinstance(crt, str) else crt)
        url = f"{self.base_url}/runners:run_crt"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(url, content=data, headers=self._headers())
                res.raise_for_status()
                return res.json() if res.content else {"status": "success", "bytes_sent": len(data)}
        except Exception as e:
            raise C64UClientError(f"Failed to run Cartridge: {e}") from e

    def play_sid(
        self,
        sid: Union[bytes, Path, str],
        song: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Upload a PSID/RSID file and start the Ultimate's built-in SID player.

        Args:
            sid: Raw SID bytes or a path to a .sid file.
            song: Optional one-based subtune number. The SID's default is used
                when this is omitted.
        """
        if song is not None and song < 1:
            raise ValueError("SID song number must be 1 or greater")

        if isinstance(sid, Path):
            data = sid.read_bytes()
            filename = sid.name
        elif isinstance(sid, str):
            path = Path(sid)
            data = path.read_bytes()
            filename = path.name
        else:
            data = sid
            filename = "music.sid"

        headers = self._headers()
        headers.update(
            {
                "Content-Type": "application/octet-stream",
                "Content-Disposition": f'attachment; filename="{filename.replace(chr(34), "_")}"',
            }
        )
        params = {"songnr": str(song)} if song is not None else None
        url = f"{self.base_url}/runners:sidplay"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.post(url, content=data, params=params, headers=headers)
                res.raise_for_status()
                result = res.json() if res.content else {"status": "success"}
                errors = result.get("errors", []) if isinstance(result, dict) else []
                if errors:
                    raise C64UClientError("; ".join(str(error) for error in errors))
                if isinstance(result, dict):
                    result.setdefault("bytes_sent", len(data))
                return result
        except C64UClientError:
            raise
        except Exception as e:
            raise C64UClientError(f"Failed to play SID on C64U: {e}") from e

    def read_memory(self, address: int, length: int) -> bytes:
        """
        Read a block of memory from the C64 via DMA.
        
        Args:
            address: 16-bit start address in hex/int (e.g. 0x0400 for Screen RAM, 0xD000 for VIC-II).
            length: Number of bytes to read.
        """
        params = {"address": f"{address:04X}", "length": str(length)}
        headers = self._headers()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                # Official Ultimate 64 endpoint: /machine:readmem (without underscore)
                url = f"{self.base_url}/machine:readmem"
                res = client.get(url, params=params, headers=headers)
                if res.status_code == 404:
                    # Fallback to alternate naming if on non-standard firmware
                    res = client.get(f"{self.base_url}/machine:read_mem", params=params, headers=headers)
                res.raise_for_status()
                # API returns raw binary data
                return res.content
        except Exception as e:
            raise C64UClientError(f"Failed to read memory at ${address:04X}: {e}") from e

    def write_memory(self, address: int, data: Union[bytes, List[int], str]) -> Dict[str, Any]:
        """
        Write data directly into C64 memory / registers via DMA.
        
        Args:
            address: 16-bit start address.
            data: Raw bytes, list of integers, or hex string.
        """
        if isinstance(data, list):
            payload = bytes(data)
        elif isinstance(data, str):
            payload = bytes.fromhex(data.replace(" ", "").replace("$", ""))
        else:
            payload = data

        chunk_size = 64
        headers = self._headers()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                url = f"{self.base_url}/machine:writemem"
                for offset in range(0, len(payload), chunk_size):
                    chunk = payload[offset : offset + chunk_size]
                    cur_addr = address + offset
                    params = {"address": f"{cur_addr:04X}", "data": chunk.hex()}
                    res = client.put(url, params=params, headers=headers)
                    res.raise_for_status()
                return {"status": "success", "bytes_written": len(payload)}
        except Exception as e:
            raise C64UClientError(f"Failed to write memory at ${address:04X}: {e}") from e

    def reset(self, reboot: bool = False) -> Dict[str, Any]:
        """Reset or reboot the C64 machine."""
        endpoint = "reboot" if reboot else "reset"
        url = f"{self.base_url}/machine:{endpoint}"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.put(url, headers=self._headers())
                res.raise_for_status()
                return {"status": "success", "action": endpoint}
        except Exception as e:
            raise C64UClientError(f"Failed to {endpoint} machine: {e}") from e

    def pause(self) -> Dict[str, Any]:
        """Pause the 6510 CPU via DMA."""
        url = f"{self.base_url}/machine:pause"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.put(url, headers=self._headers())
                res.raise_for_status()
                return {"status": "paused"}
        except Exception as e:
            raise C64UClientError(f"Failed to pause machine: {e}") from e

    def resume(self) -> Dict[str, Any]:
        """Resume the 6510 CPU from paused state."""
        url = f"{self.base_url}/machine:resume"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                res = client.put(url, headers=self._headers())
                res.raise_for_status()
                return {"status": "resumed"}
        except Exception as e:
            raise C64UClientError(f"Failed to resume machine: {e}") from e

    def send_keys(self, text: str, delay_ms: int = 40) -> Dict[str, Any]:
        """
        Inject keystrokes directly into the C64 KERNAL keyboard buffer via DMA.

        Writes PETSCII bytes into ``$0277-$0280`` (KEYD) and sets the pending
        character count in ``$00C6`` (NDX), chunked into <=10-byte bursts while
        waiting for the C64 KERNAL to drain the buffer between chunks.

        Args:
            text: String to type (supports PETSCII conversions, ``\\r``/``\\n`` for Return,
                  and brace tokens like ``{CLR}``, ``{HOME}``, ``{RETURN}``).
            delay_ms: Inter-chunk polling/settle delay in milliseconds.
        """
        petscii = encode_petscii_keys(text)
        if not petscii:
            return {"status": "keys_sent", "text": text, "bytes_sent": 0, "chunks": 0, "method": "kernal_dma"}

        poll_s = max(0.015, min(delay_ms / 1000.0, 0.1))
        chunks = 0
        try:
            for offset in range(0, len(petscii), KERNAL_KEYBUF_MAX):
                chunk = petscii[offset : offset + KERNAL_KEYBUF_MAX]
                # Wait briefly for KERNAL to drain previous keys before writing into $0277
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    cur = self.read_memory(KERNAL_KEYBUF_LEN_ADDR, 1)
                    if not cur or cur[0] == 0:
                        break
                    time.sleep(poll_s)

                self.write_memory(KERNAL_KEYBUF_ADDR, chunk)
                self.write_memory(KERNAL_KEYBUF_LEN_ADDR, [len(chunk)])
                chunks += 1

                if offset + KERNAL_KEYBUF_MAX < len(petscii):
                    time.sleep(poll_s)

            return {
                "status": "keys_sent",
                "text": text,
                "bytes_sent": len(petscii),
                "chunks": chunks,
                "method": "kernal_dma",
            }
        except C64UClientError:
            raise
        except Exception as e:
            raise C64UClientError(f"Failed to send keystrokes: {e}") from e
