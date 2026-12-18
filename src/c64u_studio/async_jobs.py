"""
Async MCP Job Manager for Non-Blocking C64U Hardware Soak Tests.

Implements the async ``"status": "running"`` tool-status pattern inside ``c64u-mcp``
so AI agents can kick off an Oscar64 / KickAssembler / ACME / Python-to-6502 compile,
DMA push, raster scanline profile, and multi-second C64U hardware soak test without
blocking the agent's main loop.

Lifecycle states:
  - ``"running"``   : Background thread is compiling, pushing via DMA, or sampling hardware.
  - ``"completed"`` : Soak finished and final Deployment Validation Report is attached.
  - ``"failed"``    : Compilation, DMA upload, or fatal runtime error occurred.
  - ``"cancelled"`` : Cancelled early via ``c64_job_status(job_id=..., cancel=True)``.
"""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .client import C64UClient
from .compiler import CompilationResult, CrossCompiler
from .raster_profiler import profile_source_file
from .validation_report import DeploymentValidator


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class SoakSample:
    """Single telemetry snapshot captured during a hardware soak test."""

    index: int
    elapsed_sec: float
    screen_sha256: str = ""
    non_blank_chars: int = 0
    raster_line: Optional[int] = None
    border_color: Optional[int] = None
    bg_color: Optional[int] = None
    sprite_enable: Optional[int] = None
    irq_flags: Optional[int] = None
    sid_volume: Optional[int] = None
    watched_memory: Dict[str, str] = field(default_factory=dict)
    read_error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "screen_sha256": self.screen_sha256,
            "non_blank_chars": self.non_blank_chars,
            "raster_line": self.raster_line,
            "border_color": self.border_color,
            "bg_color": self.bg_color,
            "sprite_enable": self.sprite_enable,
            "irq_flags": self.irq_flags,
            "sid_volume": self.sid_volume,
            "watched_memory": dict(self.watched_memory),
            "read_error": self.read_error,
        }


@dataclass
class AsyncJobRecord:
    """Thread-safe serializable state for an asynchronous MCP hardware job."""

    job_id: str
    job_type: str
    status: str = "running"  # "running" | "completed" | "failed" | "cancelled"
    phase: str = "queued"
    progress_pct: int = 0
    source_path: str = ""
    assembler: str = "auto"
    duration_sec: float = 5.0
    sample_interval_sec: float = 0.5
    started_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)
    completed_at: Optional[str] = None
    elapsed_sec: float = 0.0
    prg_path: Optional[str] = None
    prg_size_bytes: int = 0
    samples: List[SoakSample] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    raster_profile: Optional[Dict[str, Any]] = None
    validation_report: Optional[str] = None
    summary: str = ""
    error: Optional[str] = None

    def to_dict(self, *, include_samples: bool = True) -> Dict[str, Any]:
        unique_screens = len({s.screen_sha256 for s in self.samples if s.screen_sha256})
        read_errors = sum(1 for s in self.samples if s.read_error)
        payload: Dict[str, Any] = {
            "status": self.status,
            "job_id": self.job_id,
            "job_type": self.job_type,
            "phase": self.phase,
            "progress_pct": self.progress_pct,
            "source_path": self.source_path,
            "assembler": self.assembler,
            "duration_sec": self.duration_sec,
            "sample_interval_sec": self.sample_interval_sec,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "prg_path": self.prg_path,
            "prg_size_bytes": self.prg_size_bytes,
            "sample_count": len(self.samples),
            "unique_screen_states": unique_screens,
            "read_error_count": read_errors,
            "warnings": list(self.warnings),
            "summary": self.summary,
            "error": self.error,
        }
        if self.status == "running":
            payload["poll_hint"] = (
                f"Job is running in background (phase={self.phase}, {self.progress_pct}%). "
                f"Call c64_job_status(job_id='{self.job_id}') to poll progress or cancel=true to stop."
            )
        if self.raster_profile is not None:
            payload["raster_profile"] = self.raster_profile
        if include_samples:
            payload["samples"] = [s.to_dict() for s in self.samples]
        if self.validation_report is not None:
            payload["validation_report"] = self.validation_report
        return payload


class _ManagedJob:
    def __init__(self, record: AsyncJobRecord):
        self.record = record
        self.cancel_event = threading.Event()
        self.done_event = threading.Event()
        self.thread: Optional[threading.Thread] = None


def _sample_hardware(
    client: C64UClient,
    sample_index: int,
    elapsed_sec: float,
    watch_addresses: Optional[List[Tuple[int, int]]] = None,
) -> SoakSample:
    """Capture one lightweight non-invasive DMA snapshot from C64U hardware."""
    sample = SoakSample(index=sample_index, elapsed_sec=elapsed_sec)
    errors: List[str] = []

    try:
        screen = client.read_memory(0x0400, 1000)
        if screen:
            sample.screen_sha256 = hashlib.sha256(screen[:1000]).hexdigest()[:12]
            sample.non_blank_chars = sum(1 for b in screen[:1000] if b not in (0x20, 0xA0))
    except Exception as exc:
        errors.append(f"screen: {exc}")

    try:
        vic = client.read_memory(0xD011, 0x12)
        if len(vic) >= 0x12:
            d011 = vic[0x00]
            d012 = vic[0x01] | ((d011 & 0x80) << 1)
            sample.raster_line = d012
            sample.sprite_enable = vic[0x04]
            sample.irq_flags = vic[0x08]
            sample.border_color = vic[0x0F] & 0x0F
            sample.bg_color = vic[0x10] & 0x0F
    except Exception as exc:
        errors.append(f"vic: {exc}")

    try:
        sid = client.read_memory(0xD418, 1)
        if sid:
            sample.sid_volume = sid[0] & 0x0F
    except Exception as exc:
        errors.append(f"sid: {exc}")

    if watch_addresses:
        for addr, length in watch_addresses:
            try:
                raw = client.read_memory(addr, max(1, min(64, int(length))))
                sample.watched_memory[f"${addr:04X}"] = " ".join(f"{b:02X}" for b in raw)
            except Exception as exc:
                errors.append(f"watch ${addr:04X}: {exc}")

    if errors:
        sample.read_error = "; ".join(errors)
    return sample


class AsyncJobManager:
    """Thread-safe manager for background C64U compile + DMA + hardware soak jobs."""

    def __init__(self, max_history: int = 64):
        self._lock = threading.Lock()
        self._jobs: Dict[str, _ManagedJob] = {}
        self._order: List[str] = []
        self._max_history = max(4, int(max_history))

    def _prune_locked(self) -> None:
        while len(self._order) > self._max_history:
            oldest = self._order[0]
            job = self._jobs.get(oldest)
            if job is not None and job.record.status == "running":
                # Keep active jobs; drop oldest completed job instead
                removable = next(
                    (jid for jid in self._order if self._jobs.get(jid) and self._jobs[jid].record.status != "running"),
                    None,
                )
                if removable is None:
                    break
                self._order.remove(removable)
                self._jobs.pop(removable, None)
            else:
                self._order.pop(0)
                self._jobs.pop(oldest, None)

    def start_soak_test(
        self,
        source_path: Union[str, Path],
        *,
        client: C64UClient,
        compiler: CrossCompiler,
        validator: DeploymentValidator,
        assembler: str = "auto",
        duration_sec: float = 5.0,
        sample_interval_sec: float = 0.5,
        watch_addresses: Optional[List[Tuple[int, int]]] = None,
        on_event: Optional[Callable[[str, str, bool], None]] = None,
    ) -> Dict[str, Any]:
        """
        Start a non-blocking compile -> DMA deploy -> multi-second hardware soak test.

        Returns immediately with ``{"status": "running", "job_id": ..., ...}``.
        """
        src = Path(source_path).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Source or binary file not found: {src}")

        dur = max(0.05, min(300.0, float(duration_sec)))
        interval = max(0.02, min(dur, float(sample_interval_sec)))
        job_id = f"soak-{uuid.uuid4().hex[:10]}"

        record = AsyncJobRecord(
            job_id=job_id,
            job_type="soak_test",
            status="running",
            phase="compiling" if src.suffix.lower() not in (".prg", ".crt") else "deploying",
            progress_pct=5,
            source_path=str(src),
            assembler=assembler,
            duration_sec=dur,
            sample_interval_sec=interval,
            summary=f"Started async hardware soak test ({dur:.1f}s) for {src.name}.",
        )
        managed = _ManagedJob(record)

        with self._lock:
            self._jobs[job_id] = managed
            self._order.append(job_id)
            self._prune_locked()

        def _update(**fields: Any) -> None:
            with self._lock:
                for k, v in fields.items():
                    setattr(record, k, v)
                record.updated_at = _utc_now_iso()

        def _worker() -> None:
            t0 = time.monotonic()
            comp_result: Optional[CompilationResult] = None
            bin_path: Optional[Path] = None
            is_crt = src.suffix.lower() == ".crt"
            source_for_profile: Optional[Path] = None

            try:
                if on_event:
                    on_event("start", f"Async soak test {job_id} started for {src.name} ({dur:.1f}s)", True)

                # Phase 1: Compile (unless already a .prg or .crt)
                if src.suffix.lower() in (".prg", ".crt"):
                    bin_path = src
                    _update(
                        prg_path=str(bin_path),
                        prg_size_bytes=bin_path.stat().st_size,
                        phase="deploying",
                        progress_pct=25,
                        elapsed_sec=time.monotonic() - t0,
                    )
                else:
                    source_for_profile = src
                    _update(phase="compiling", progress_pct=10, elapsed_sec=time.monotonic() - t0)
                    comp_result = compiler.compile(src, assembler=assembler)
                    if not comp_result.success or not comp_result.output_prg:
                        err_msg = comp_result.error_message or comp_result.stderr or comp_result.stdout or "Compilation failed"
                        _update(
                            status="failed",
                            phase="failed",
                            progress_pct=100,
                            completed_at=_utc_now_iso(),
                            elapsed_sec=time.monotonic() - t0,
                            error=err_msg,
                            summary=f"Soak test {job_id} failed during compilation of {src.name}.",
                        )
                        if on_event:
                            on_event("done", record.summary, False)
                        return
                    bin_path = comp_result.output_prg
                    _update(
                        prg_path=str(bin_path),
                        prg_size_bytes=bin_path.stat().st_size if bin_path.is_file() else 0,
                        phase="profiling",
                        progress_pct=22,
                        elapsed_sec=time.monotonic() - t0,
                    )

                if managed.cancel_event.is_set():
                    _update(
                        status="cancelled",
                        phase="cancelled",
                        completed_at=_utc_now_iso(),
                        elapsed_sec=time.monotonic() - t0,
                        summary=f"Soak test {job_id} cancelled before DMA deployment.",
                    )
                    return

                # Phase 2: Deploy via DMA / CRT runner
                _update(phase="deploying", progress_pct=30, elapsed_sec=time.monotonic() - t0)
                if is_crt:
                    run_resp = client.run_crt(bin_path)
                else:
                    run_resp = client.run_prg(bin_path)

                # Phase 3: Multi-second hardware soak sampling loop
                _update(phase="soaking", progress_pct=35, elapsed_sec=time.monotonic() - t0)
                soak_start = time.monotonic()
                sample_idx = 0
                active_sprites = 0

                while True:
                    if managed.cancel_event.is_set():
                        _update(
                            status="cancelled",
                            phase="cancelled",
                            completed_at=_utc_now_iso(),
                            elapsed_sec=time.monotonic() - t0,
                            summary=f"Soak test {job_id} cancelled after {sample_idx} sample(s).",
                        )
                        if on_event:
                            on_event("done", record.summary, False)
                        return

                    soak_elapsed = time.monotonic() - soak_start
                    sample = _sample_hardware(
                        client,
                        sample_index=sample_idx,
                        elapsed_sec=soak_elapsed,
                        watch_addresses=watch_addresses,
                    )
                    if sample.sprite_enable is not None:
                        active_sprites = max(active_sprites, bin(sample.sprite_enable).count("1"))
                    sample_idx += 1

                    frac = min(1.0, soak_elapsed / dur) if dur > 0 else 1.0
                    pct = 35 + int(frac * 55)
                    with self._lock:
                        record.samples.append(sample)
                        record.progress_pct = pct
                        record.elapsed_sec = time.monotonic() - t0
                        record.updated_at = _utc_now_iso()
                        record.summary = (
                            f"Soaking {src.name}: {sample_idx} sample(s) captured "
                            f"({soak_elapsed:.1f}s / {dur:.1f}s)."
                        )

                    if soak_elapsed >= dur:
                        break

                    remaining = dur - (time.monotonic() - soak_start)
                    if remaining <= 0:
                        break
                    wait_for = min(interval, remaining)
                    if managed.cancel_event.wait(timeout=wait_for):
                        _update(
                            status="cancelled",
                            phase="cancelled",
                            completed_at=_utc_now_iso(),
                            elapsed_sec=time.monotonic() - t0,
                            summary=f"Soak test {job_id} cancelled after {sample_idx} sample(s).",
                        )
                        if on_event:
                            on_event("done", record.summary, False)
                        return

                # Phase 4: Per-scanline cycle-budget profiler + final Deployment Validation Report
                _update(phase="validating", progress_pct=94, elapsed_sec=time.monotonic() - t0)
                warnings: List[str] = []
                raster_dict: Optional[Dict[str, Any]] = None
                if source_for_profile is not None:
                    try:
                        rp = profile_source_file(source_for_profile, active_sprites=active_sprites)
                        raster_dict = rp.to_dict()
                        if rp.has_overflow:
                            warnings.append(
                                f"Raster scanline cycle-budget overflow detected in {src.name} "
                                f"({rp.pal_overflows} PAL / {rp.ntsc_overflows} NTSC)."
                            )
                    except Exception as exc:
                        warnings.append(f"Raster profiling skipped: {exc}")

                read_err_count = sum(1 for s in record.samples if s.read_error)
                if read_err_count > 0:
                    warnings.append(f"{read_err_count}/{len(record.samples)} soak telemetry sample(s) had DMA read errors.")

                report = validator.validate_deployment(
                    client=client,
                    source_name=src.name,
                    prg_path=bin_path,
                    source_path=source_for_profile,
                    compilation_result=comp_result,
                    assembler_used=assembler,
                    execution_mode="CRT_RUN" if is_crt else "DMA_RUN",
                    load_and_exec_success=True,
                    runner_response=str(run_resp),
                    settle_delay_sec=0.0,
                    watch_addresses=watch_addresses,
                )
                if report.firmware_warning:
                    warnings.append(report.firmware_warning)

                unique_screens = len({s.screen_sha256 for s in record.samples if s.screen_sha256})
                summary = (
                    f"Soak test {job_id} completed for {src.name} in {time.monotonic() - t0:.2f}s: "
                    f"{len(record.samples)} sample(s), {unique_screens} unique screen state(s), "
                    f"{len(warnings)} warning(s)."
                )
                _update(
                    status="completed",
                    phase="done",
                    progress_pct=100,
                    completed_at=_utc_now_iso(),
                    elapsed_sec=time.monotonic() - t0,
                    warnings=warnings,
                    raster_profile=raster_dict,
                    validation_report=report.format_report(include_full_screen=False),
                    summary=summary,
                )
                if on_event:
                    on_event("done", summary, True)

            except Exception as exc:
                _update(
                    status="failed",
                    phase="failed",
                    progress_pct=100,
                    completed_at=_utc_now_iso(),
                    elapsed_sec=time.monotonic() - t0,
                    error=str(exc),
                    summary=f"Soak test {job_id} failed: {exc}",
                )
                if on_event:
                    on_event("done", record.summary, False)
            finally:
                managed.done_event.set()

        t = threading.Thread(target=_worker, name=f"c64u-{job_id}", daemon=True)
        managed.thread = t
        t.start()

        with self._lock:
            return record.to_dict(include_samples=False)

    def get_status(self, job_id: str, *, include_samples: bool = True) -> Optional[Dict[str, Any]]:
        """Return the current JSON-serializable status of ``job_id``, or None if unknown."""
        with self._lock:
            managed = self._jobs.get(job_id)
            if managed is None:
                return None
            return managed.record.to_dict(include_samples=include_samples)

    def cancel_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Signal a running background job to cancel and return its latest status."""
        with self._lock:
            managed = self._jobs.get(job_id)
            if managed is None:
                return None
            if managed.record.status == "running":
                managed.cancel_event.set()
            return managed.record.to_dict(include_samples=False)

    def list_jobs(self) -> List[Dict[str, Any]]:
        """Return compact summaries of all tracked jobs (most recent first)."""
        with self._lock:
            result: List[Dict[str, Any]] = []
            for jid in reversed(self._order):
                managed = self._jobs.get(jid)
                if managed is not None:
                    result.append(managed.record.to_dict(include_samples=False))
            return result

    def wait_for_job(self, job_id: str, timeout: float = 10.0) -> Optional[Dict[str, Any]]:
        """Block until ``job_id`` reaches a terminal state or ``timeout`` expires."""
        with self._lock:
            managed = self._jobs.get(job_id)
        if managed is None:
            return None
        managed.done_event.wait(timeout=timeout)
        return self.get_status(job_id, include_samples=True)
