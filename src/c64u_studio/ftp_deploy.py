"""
FTP Deploy Client for Commodore 64 Ultimate (Firmware 1.2.1+ Persistent Storage).

Uses Python's standard-library `ftplib` to upload compiled `.prg`, `.d64`, `.crt`
(and sibling per-title `.cfg`) files directly to the C64 Ultimate's SD / USB
storage so builds persist across power cycles and resets.

DMA-over-HTTP (`C64UClient.run_prg`) remains the instant edit-run fast path;
FTP Deploy is the persistent storage path.
"""

from __future__ import annotations

import ftplib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence, Tuple, Union

from .env import load_env

load_env()

DEPLOYABLE_SUFFIXES = (".prg", ".d64", ".crt", ".tap", ".sid", ".cfg")
DEFAULT_C64U_FTP_PORT = 21
DEFAULT_C64U_FTP_DIR = "/SD/c64u-studio"


class C64UFTPDeployError(Exception):
    """Raised when an FTP upload to C64U persistent storage fails."""


@dataclass
class FTPDeployResult:
    """Summary of a persistent FTP deployment to C64U storage."""

    ok: bool
    host: str
    port: int
    remote_dir: str
    uploaded_files: List[str] = field(default_factory=list)
    total_bytes: int = 0
    error: Optional[str] = None

    def summary(self) -> str:
        if not self.ok:
            return f"FTP deploy failed ({self.host}:{self.port}): {self.error}"
        names = ", ".join(self.uploaded_files)
        return (
            f"Deployed {len(self.uploaded_files)} file(s) ({self.total_bytes:,} bytes) "
            f"to ftp://{self.host}:{self.port}{self.remote_dir}: {names}"
        )


def _normalize_remote_dir(remote_dir: str) -> str:
    cleaned = (remote_dir or DEFAULT_C64U_FTP_DIR).strip().replace("\\", "/")
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    cleaned = "/" + "/".join(part for part in cleaned.split("/") if part)
    return cleaned


def _ensure_remote_dir(ftp: ftplib.FTP, remote_dir: str) -> str:
    """Navigate to `remote_dir`, creating missing segments along the path."""
    norm = _normalize_remote_dir(remote_dir)
    if norm == "/":
        ftp.cwd("/")
        return "/"

    parts = [p for p in norm.split("/") if p]
    try:
        ftp.cwd("/")
    except ftplib.all_errors:
        pass

    current = ""
    for part in parts:
        current = f"{current}/{part}"
        try:
            ftp.cwd(part)
        except ftplib.error_perm:
            try:
                ftp.mkd(part)
            except ftplib.error_perm:
                pass
            ftp.cwd(part)
    return norm


def _collect_deploy_paths(
    paths: Sequence[Union[str, Path]],
    *,
    include_cfg: bool = True,
) -> List[Path]:
    """Resolve deployable files and optionally append sibling `.cfg` files."""
    resolved: List[Path] = []
    seen: set[Path] = set()

    for raw in paths:
        p = Path(raw).resolve()
        if not p.is_file():
            raise C64UFTPDeployError(f"File not found for FTP deploy: {p}")
        if p not in seen:
            seen.add(p)
            resolved.append(p)
        if include_cfg and p.suffix.lower() in (".prg", ".d64", ".crt", ".tap"):
            cfg = p.with_suffix(".cfg")
            if cfg.is_file() and cfg.resolve() not in seen:
                seen.add(cfg.resolve())
                resolved.append(cfg.resolve())

    return resolved


class C64UFTPDeployer:
    """Standard-library `ftplib` client for persisting builds onto C64U storage."""

    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        remote_dir: Optional[str] = None,
        timeout: float = 15.0,
        passive: bool = True,
        ftp_factory: Callable[[], ftplib.FTP] = ftplib.FTP,
    ):
        self.host = (host or os.getenv("C64U_HOST", "c64u.local")).strip()
        if port is not None:
            self.port = int(port)
        elif os.getenv("C64U_FTP_PORT"):
            self.port = int(os.environ["C64U_FTP_PORT"])
        else:
            self.port = DEFAULT_C64U_FTP_PORT

        self.username = (
            username
            if username is not None
            else os.getenv("C64U_FTP_USER", "anonymous")
        )
        self.password = (
            password
            if password is not None
            else (os.getenv("C64U_FTP_PASSWORD") or os.getenv("C64U_PASSWORD") or "")
        )
        self.remote_dir = _normalize_remote_dir(
            remote_dir or os.getenv("C64U_FTP_DIR", DEFAULT_C64U_FTP_DIR)
        )
        self.timeout = float(timeout)
        self.passive = bool(passive)
        self._ftp_factory = ftp_factory

    def _connect(self) -> ftplib.FTP:
        ftp = self._ftp_factory()
        ftp.connect(self.host, self.port, timeout=self.timeout)
        ftp.login(self.username or "anonymous", self.password or "")
        ftp.set_pasv(self.passive)
        return ftp

    def deploy_files(
        self,
        paths: Sequence[Union[str, Path]],
        *,
        remote_dir: Optional[str] = None,
        include_cfg: bool = True,
    ) -> FTPDeployResult:
        """Upload one or more `.prg`/`.d64`/`.crt` (plus sibling `.cfg`) files to C64U storage."""
        target_dir = _normalize_remote_dir(remote_dir or self.remote_dir)
        try:
            files = _collect_deploy_paths(paths, include_cfg=include_cfg)
        except C64UFTPDeployError as exc:
            return FTPDeployResult(
                ok=False,
                host=self.host,
                port=self.port,
                remote_dir=target_dir,
                error=str(exc),
            )

        if not files:
            return FTPDeployResult(
                ok=False,
                host=self.host,
                port=self.port,
                remote_dir=target_dir,
                error="No files provided to deploy.",
            )

        ftp: Optional[ftplib.FTP] = None
        uploaded: List[str] = []
        total_bytes = 0
        try:
            ftp = self._connect()
            target_dir = _ensure_remote_dir(ftp, target_dir)
            for local_path in files:
                with local_path.open("rb") as fh:
                    ftp.storbinary(f"STOR {local_path.name}", fh)
                uploaded.append(local_path.name)
                total_bytes += local_path.stat().st_size
            try:
                ftp.quit()
            except Exception:
                ftp.close()
            return FTPDeployResult(
                ok=True,
                host=self.host,
                port=self.port,
                remote_dir=target_dir,
                uploaded_files=uploaded,
                total_bytes=total_bytes,
            )
        except Exception as exc:
            if ftp is not None:
                try:
                    ftp.close()
                except Exception:
                    pass
            return FTPDeployResult(
                ok=False,
                host=self.host,
                port=self.port,
                remote_dir=target_dir,
                uploaded_files=uploaded,
                total_bytes=total_bytes,
                error=str(exc),
            )

    def deploy_file(
        self,
        path: Union[str, Path],
        *,
        remote_dir: Optional[str] = None,
        include_cfg: bool = True,
    ) -> FTPDeployResult:
        """Convenience wrapper for uploading a single build artifact (+ optional sibling `.cfg`)."""
        return self.deploy_files([path], remote_dir=remote_dir, include_cfg=include_cfg)

    def list_storage(self, remote_dir: Optional[str] = None) -> List[str]:
        """List entries in a remote C64U storage directory over FTP."""
        target_dir = _normalize_remote_dir(remote_dir or self.remote_dir)
        ftp = self._connect()
        try:
            ftp.cwd(target_dir)
            entries = list(ftp.nlst())
            try:
                ftp.quit()
            except Exception:
                ftp.close()
            return entries
        except Exception as exc:
            try:
                ftp.close()
            except Exception:
                pass
            raise C64UFTPDeployError(f"Failed to list {target_dir} on {self.host}:{self.port}: {exc}") from exc


def deploy_to_c64u_ftp(
    paths: Union[str, Path, Iterable[Union[str, Path]]],
    *,
    host: Optional[str] = None,
    port: Optional[int] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    remote_dir: Optional[str] = None,
    include_cfg: bool = True,
    timeout: float = 15.0,
) -> FTPDeployResult:
    """Upload `.prg`, `.d64`, and/or `.crt` build files (plus sibling `.cfg`) to C64U FTP storage."""
    if isinstance(paths, (str, Path)):
        file_list: List[Union[str, Path]] = [paths]
    else:
        file_list = list(paths)
    deployer = C64UFTPDeployer(
        host=host,
        port=port,
        username=username,
        password=password,
        remote_dir=remote_dir,
        timeout=timeout,
    )
    return deployer.deploy_files(file_list, remote_dir=remote_dir, include_cfg=include_cfg)


__all__ = [
    "C64UFTPDeployError",
    "C64UFTPDeployer",
    "DEFAULT_C64U_FTP_DIR",
    "DEFAULT_C64U_FTP_PORT",
    "DEPLOYABLE_SUFFIXES",
    "FTPDeployResult",
    "deploy_to_c64u_ftp",
]
