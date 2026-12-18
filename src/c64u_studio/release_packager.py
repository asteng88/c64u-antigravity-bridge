"""
One-Step C64 Release Packager (`.prg` + `.d64` + optional `.crt` + `.cfg` + `README.txt` -> `.zip`).

Produces distribution-ready release archives for itch.io, CSDb, or C64 competitions:
- Always includes the compiled `.prg` binary
- Packages a formatted 35-track 1541 `.d64` disk image (via `d64.py`)
- Optionally wraps a bootable EasyFlash `.crt` cartridge image (via `crt.py`)
- Writes Commodore 64 Ultimate Firmware 1.2.1 per-title `.cfg` config file(s)
- Supports single-region releases or dual **PAL + NTSC** release bundles
- Includes an auto-generated (or custom) `README.txt` with loading instructions
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from .crt import save_prg_to_crt
from .d64 import save_prg_to_d64
from .title_config import TitleConfig, infer_title_config


@dataclass
class ReleasePackageResult:
    ok: bool
    zip_path: Path
    entries: List[str] = field(default_factory=list)
    total_uncompressed_bytes: int = 0
    zip_size_bytes: int = 0
    readme_text: str = ""
    error: Optional[str] = None

    def summary(self) -> str:
        if not self.ok:
            return f"Release packaging failed: {self.error}"
        return (
            f"Packaged {self.zip_path.name} ({self.zip_size_bytes:,} bytes, "
            f"{len(self.entries)} files): {', '.join(self.entries)}"
        )


def build_release_readme(
    *,
    title: str,
    version: str,
    stem: str,
    config: TitleConfig,
    included_files: List[str],
    author: str = "",
    description: str = "",
    pal_ntsc_variants: bool = False,
) -> str:
    """Generate a clean plain-text README.txt suited for itch.io, CSDb, and compo packs."""
    border = "=" * 68
    lines = [
        border,
        f"  {title.upper()} (v{version}) — COMMODORE 64 RELEASE",
        border,
        "",
    ]
    if author:
        lines.append(f"Author      : {author}")
    if description:
        lines.append(f"Description : {description}")
    lines.extend(
        [
            f"Platform    : Commodore 64 / Commodore 64 Ultimate",
            f"Video Mode  : {'PAL & NTSC variants included' if pal_ntsc_variants else config.video_standard}",
            f"SID Chip    : {config.sid_model} ({config.sid_address})"
            + (f" + Dual SID ({config.second_sid_address})" if config.second_sid_address != "Unmapped" else ""),
            f"Controls    : Joystick Port {config.joystick_port}",
            "",
            "CONTENTS",
            "--------",
        ]
    )
    for entry in included_files:
        lines.append(f"  * {entry}")

    lines.extend(
        [
            "",
            "HOW TO RUN",
            "----------",
            f"  * Commodore 64 Ultimate (Firmware 1.2.1+):",
            f"      Copy the folder to SD/USB or browse via the built-in FTP client.",
            f"      Select {stem}.prg, {stem}.d64, or {stem}.crt — the sibling .cfg file",
            f"      automatically applies the recommended PAL/NTSC, SID, and joystick settings.",
            f"  * Real C64 / 1541 Disk Drive ({stem}.d64):",
            f'      LOAD "*",8,1   then   RUN',
            f"  * EasyFlash Cartridge / VICE ({stem}.crt):",
            f"      Attach cartridge image (or double-click in VICE) for instant boot.",
            "",
            "Packaged with C64 Studio.",
        ]
    )
    return "\n".join(lines) + "\n"


def package_release(
    prg_path: Union[str, Path],
    *,
    output_zip: Optional[Union[str, Path]] = None,
    title: Optional[str] = None,
    version: str = "1.0",
    author: str = "",
    description: str = "",
    include_d64: bool = True,
    include_crt: bool = True,
    include_cfg: bool = True,
    pal_ntsc_variants: bool = False,
    variant_prgs: Optional[Dict[str, Union[str, Path]]] = None,
    source_path: Optional[Union[str, Path]] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    title_config: Optional[TitleConfig] = None,
    readme_text: Optional[str] = None,
    extra_files: Optional[List[Union[str, Path]]] = None,
) -> ReleasePackageResult:
    """
    Package a Commodore 64 release `.zip` in one step.

    Bundles `.prg`, formatted 1541 `.d64`, optional EasyFlash `.crt`, Commodore 64
    Ultimate 1.2.1 per-title `.cfg`, and `README.txt` (plus optional PAL/NTSC variants).
    """
    src_prg = Path(prg_path).resolve()
    if not src_prg.is_file():
        return ReleasePackageResult(
            ok=False,
            zip_path=Path(output_zip) if output_zip else src_prg.with_suffix(".zip"),
            error=f"PRG binary not found: {src_prg}",
        )

    stem = src_prg.stem
    release_title = (title or stem).strip()
    clean_ver = version.strip().lstrip("vV") or "1.0"
    zip_target = (
        Path(output_zip).resolve()
        if output_zip
        else src_prg.parent / f"{stem}_v{clean_ver}_release.zip"
    )

    base_cfg = title_config or infer_title_config(
        title=release_title.upper(),
        source_path=source_path,
        manifest_path=manifest_path,
    )

    # Determine builds to package: either single default set or PAL + NTSC variants
    variants: List[Tuple[str, Path, TitleConfig]] = []
    if variant_prgs:
        for region_label, v_prg in variant_prgs.items():
            vp = Path(v_prg).resolve()
            if not vp.is_file():
                return ReleasePackageResult(ok=False, zip_path=zip_target, error=f"Variant PRG not found: {vp}")
            reg = region_label.upper()
            v_cfg = base_cfg.model_copy(
                update={"video_standard": reg if reg in ("PAL", "NTSC", "PAL-60", "NTSC-50") else base_cfg.video_standard}
            )
            variants.append((reg, vp, v_cfg))
        pal_ntsc_variants = True
    elif pal_ntsc_variants:
        for reg in ("PAL", "NTSC"):
            v_cfg = base_cfg.model_copy(update={"video_standard": reg})
            variants.append((reg, src_prg, v_cfg))
    else:
        variants.append(("", src_prg, base_cfg))

    staged: List[Tuple[str, bytes]] = []
    try:
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            for prefix, v_prg, v_cfg in variants:
                folder = f"{prefix}/" if prefix else ""
                v_stem = f"{stem}_{prefix.lower()}" if prefix else stem

                prg_bytes = v_prg.read_bytes()
                staged.append((f"{folder}{v_stem}.prg", prg_bytes))

                if include_d64:
                    d64_file = save_prg_to_d64(
                        v_prg,
                        d64_path=tmp / f"{v_stem}.d64",
                        disk_name=release_title.upper()[:16],
                        file_name=stem.upper()[:16],
                    )
                    staged.append((f"{folder}{v_stem}.d64", d64_file.read_bytes()))

                if include_crt:
                    crt_file = save_prg_to_crt(
                        v_prg,
                        crt_path=tmp / f"{v_stem}.crt",
                        title=f"{release_title} {prefix}".strip().upper()[:32],
                    )
                    staged.append((f"{folder}{v_stem}.crt", crt_file.read_bytes()))

                if include_cfg:
                    staged.append((f"{folder}{v_stem}.cfg", v_cfg.render_cfg().encode("utf-8")))

        # Include any extra documentation / assets requested by the caller
        if extra_files:
            for extra in extra_files:
                ep = Path(extra).resolve()
                if ep.is_file():
                    staged.append((ep.name, ep.read_bytes()))

        included_names = [name for name, _ in staged] + ["README.txt"]
        final_readme = readme_text or build_release_readme(
            title=release_title,
            version=clean_ver,
            stem=stem,
            config=base_cfg,
            included_files=included_names,
            author=author,
            description=description,
            pal_ntsc_variants=pal_ntsc_variants,
        )
        staged.append(("README.txt", final_readme.encode("utf-8")))

        zip_target.parent.mkdir(parents=True, exist_ok=True)
        total_raw = 0
        with zipfile.ZipFile(zip_target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arc_name, payload in staged:
                zf.writestr(arc_name, payload)
                total_raw += len(payload)

        return ReleasePackageResult(
            ok=True,
            zip_path=zip_target,
            entries=[name for name, _ in staged],
            total_uncompressed_bytes=total_raw,
            zip_size_bytes=zip_target.stat().st_size,
            readme_text=final_readme,
        )
    except Exception as exc:
        return ReleasePackageResult(
            ok=False,
            zip_path=zip_target,
            error=str(exc),
        )


__all__ = [
    "ReleasePackageResult",
    "build_release_readme",
    "package_release",
]
