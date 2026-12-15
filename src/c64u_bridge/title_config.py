"""
Commodore 64 Ultimate Firmware 1.2.1 Automatic Per-Title Configuration (`.cfg`) Generator.

With official Commodore 64 Ultimate Firmware 1.2.0 / 1.2.1, launching a `.prg`,
`.d64`, `.d71`, `.d81`, `.tap`, or `.crt` file automatically searches for a
sibling `<stem>.cfg` file in the same directory and applies its settings
(PAL/NTSC video standard, SID chip model & addressing, joystick port, CPU speed)
before starting the title.

Settings are stored in each project's `build.py` via `TITLE_CONFIG = {...}`
(or inferred from source directives / `c64u_title.json`) and written next to
every build automatically. Unknown sections or items are safely skipped by the
firmware on hardware variants that do not expose them.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator


VideoStandard = Literal["PAL", "NTSC", "PAL-60", "NTSC-50"]
SidModel = Literal["6581", "8580"]
JoystickPort = Literal[1, 2]
JoystickSwapperMode = Literal[
    "Normal",
    "Swapped",
    "WASD Port 2",
    "WASD Port 1",
    "WASD P2 No KB",
    "WASD P1 No KB",
]
TurboControlMode = Literal["Off", "Manual", "U64 Turbo Registers", "TurboEnable Bit"]
FilterResonance = Literal["Low", "High"]
DigiLevel = Literal["Off", "Low", "Medium", "High"]
REUSize = Literal["128 KB", "256 KB", "512 KB", "1 MB", "2 MB", "4 MB", "8 MB", "16 MB"]
CartridgePreference = Literal[
    "Auto",
    "None",
    "Internal",
    "External",
    "EasyFlash",
    "Action Replay",
    "Retro Replay",
    "Super Snapshot",
    "Final Cartridge III",
]

VALID_CPU_SPEEDS = {1, 2, 3, 4, 5, 6, 8, 10, 12, 14, 16, 20, 24, 32, 40, 48}
_REU_SIZE_ALIASES: Dict[str, REUSize] = {
    "128": "128 KB", "128k": "128 KB", "128kb": "128 KB",
    "256": "256 KB", "256k": "256 KB", "256kb": "256 KB",
    "512": "512 KB", "512k": "512 KB", "512kb": "512 KB",
    "1m": "1 MB", "1mb": "1 MB",
    "2m": "2 MB", "2mb": "2 MB",
    "4m": "4 MB", "4mb": "4 MB",
    "8m": "8 MB", "8mb": "8 MB",
    "16m": "16 MB", "16mb": "16 MB",
}

VALID_SID_ADDRESSES = {
    "Unmapped",
    "$D400", "$D420", "$D440", "$D460", "$D480", "$D4A0", "$D4C0", "$D4E0",
    "$D500", "$D520", "$D540", "$D560", "$D580", "$D5A0", "$D5C0", "$D5E0",
    "$D600", "$D620", "$D640", "$D660", "$D680", "$D6A0", "$D6C0", "$D6E0",
    "$D700", "$D720", "$D740", "$D760", "$D780", "$D7A0", "$D7C0", "$D7E0",
    "$DE00", "$DE20", "$DE40", "$DE60", "$DE80", "$DEA0", "$DEC0", "$DEE0",
    "$DF00", "$DF20", "$DF40", "$DF60", "$DF80", "$DFA0", "$DFC0", "$DFE0",
}

_DIRECTIVE_RE = re.compile(r"@c64u\s+(.+)$", re.IGNORECASE | re.MULTILINE)


def _normalize_sid_addr(val: str) -> str:
    s = val.strip()
    if s.lower() in ("unmapped", "none", "off", ""):
        return "Unmapped"
    if s.lower().startswith("0x"):
        s = "$" + s[2:]
    elif not s.startswith("$"):
        s = "$" + s
    s = s.upper()
    if s not in VALID_SID_ADDRESSES:
        raise ValueError(f"Unsupported Ultimate SID address {val!r}")
    return s


class TitleConfig(BaseModel):
    """High-level per-title hardware profile serialized to C64 Ultimate Firmware 1.2.1 `.cfg`."""

    model_config = ConfigDict(extra="ignore")

    title: Optional[str] = None
    video_standard: VideoStandard = "PAL"
    sid_model: SidModel = "6581"
    sid_address: str = "$D400"
    sid_filter_curve: Optional[str] = None
    sid_resonance: FilterResonance = "High"
    sid_digis_level: DigiLevel = "Medium"

    second_sid_model: Optional[SidModel] = None
    second_sid_address: str = "Unmapped"

    joystick_port: JoystickPort = 2
    joystick_swapper: Optional[JoystickSwapperMode] = None

    cpu_speed_mhz: int = 1
    turbo_control: TurboControlMode = "Off"
    badline_timing: bool = True

    reu_enabled: bool = False
    reu_size: REUSize = "512 KB"
    reu_preload: bool = False
    cartridge_preference: CartridgePreference = "Auto"
    dma_load_mimics_id: Optional[int] = None

    extra_sections: Dict[str, Dict[str, Union[str, int]]] = Field(default_factory=dict)

    @field_validator("reu_size", mode="before")
    @classmethod
    def _normalize_reu_size(cls, v: Any) -> str:
        if isinstance(v, str):
            compact = v.strip().lower().replace(" ", "")
            if compact in _REU_SIZE_ALIASES:
                return _REU_SIZE_ALIASES[compact]
        return v

    @field_validator("dma_load_mimics_id")
    @classmethod
    def _check_dma_id(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and not (8 <= v <= 15):
            raise ValueError(f"dma_load_mimics_id={v} must be between 8 and 15")
        return v

    @field_validator("sid_address", "second_sid_address")
    @classmethod
    def _check_sid_addr(cls, v: str) -> str:
        return _normalize_sid_addr(v)

    @field_validator("cpu_speed_mhz")
    @classmethod
    def _check_speed(cls, v: int) -> int:
        if v not in VALID_CPU_SPEEDS:
            raise ValueError(f"cpu_speed_mhz={v} not supported; valid values: {sorted(VALID_CPU_SPEEDS)}")
        return v

    def resolved_filter_curve(self, model: SidModel) -> str:
        if model == "8580":
            return "8580 Lo"
        return "6581"

    def resolved_joystick_swapper(self) -> JoystickSwapperMode:
        if self.joystick_swapper is not None:
            return self.joystick_swapper
        # Standard C64 games use Port 2 (Normal); Port 1 games benefit from Swapped when playing on Port 2 stick
        return "Swapped" if self.joystick_port == 1 else "Normal"

    def to_sections(self) -> Dict[str, Dict[str, Union[str, int]]]:
        """Return exact Ultimate 64 Firmware 3.15 section -> item -> value mapping."""
        primary_curve = self.sid_filter_curve or self.resolved_filter_curve(self.sid_model)
        ultisid_sec: Dict[str, Union[str, int]] = {
            "UltiSID 1 Filter Curve": primary_curve,
            "UltiSID 1 Combined Waveforms": self.sid_model,
            "UltiSID 1 Filter Resonance": self.sid_resonance,
            "UltiSID 1 Digis Level": self.sid_digis_level,
        }
        if self.second_sid_model is not None or self.second_sid_address != "Unmapped":
            sec_model: SidModel = self.second_sid_model or self.sid_model
            ultisid_sec["UltiSID 2 Filter Curve"] = self.resolved_filter_curve(sec_model)
            ultisid_sec["UltiSID 2 Combined Waveforms"] = sec_model
            ultisid_sec["UltiSID 2 Filter Resonance"] = self.sid_resonance
            ultisid_sec["UltiSID 2 Digis Level"] = self.sid_digis_level

        sid_addr_sec: Dict[str, Union[str, int]] = {
            "UltiSID 1 Address": self.sid_address,
            "UltiSID 2 Address": self.second_sid_address,
        }

        u64_sec: Dict[str, Union[str, int]] = {
            "System Mode": self.video_standard,
            "Joystick Swapper": self.resolved_joystick_swapper(),
            "CPU Speed": str(self.cpu_speed_mhz),
            "Turbo Control": self.turbo_control,
            "Badline Timing": "Enabled" if self.badline_timing else "Disabled",
        }

        cart_sec: Dict[str, Union[str, int]] = {
            "Cartridge Preference": self.cartridge_preference,
            "RAM Expansion Unit": "Enabled" if self.reu_enabled else "Disabled",
            "REU Size": self.reu_size,
        }
        if self.reu_preload:
            cart_sec["REU Preload"] = "Enabled"
        if self.dma_load_mimics_id is not None:
            cart_sec["DMA Load Mimics ID"] = str(self.dma_load_mimics_id)

        sections: Dict[str, Dict[str, Union[str, int]]] = {
            "U64 Specific Settings": u64_sec,
            "C64 and Cartridge Settings": cart_sec,
            "UltiSID Configuration": ultisid_sec,
            "SID Addressing": sid_addr_sec,
        }
        for sec_name, items in self.extra_sections.items():
            merged = dict(sections.get(sec_name, {}))
            merged.update(items)
            sections[sec_name] = merged
        return sections

    def to_rest_config_update(self) -> Dict[str, Dict[str, Union[str, int]]]:
        """Return a dict ready for `POST /v1/configs` (`ConfigUpdate`)."""
        return self.to_sections()

    def render_cfg(self) -> str:
        """Render as a Commodore 64 Ultimate Firmware 1.2.1 per-title `.cfg` INI file."""
        lines = [
            "# Commodore 64 Ultimate Firmware 1.2.1 Per-Title Configuration",
            "# Generated automatically by C64U Studio",
        ]
        if self.title:
            lines.append(f"# Title: {self.title}")
        reu_desc = f"REU {self.reu_size}" if self.reu_enabled else "REU Off"
        lines.append(
            f"# Profile: {self.video_standard}, SID {self.sid_model} ({self.sid_address}), "
            f"Joystick Port {self.joystick_port} ({self.resolved_joystick_swapper()}), "
            f"{self.cpu_speed_mhz} MHz (Turbo: {self.turbo_control}), {reu_desc}, Cart: {self.cartridge_preference}"
        )
        lines.append("")

        for sec_name, items in self.to_sections().items():
            lines.append(f"[{sec_name}]")
            for key, value in items.items():
                lines.append(f"{key}={value}")
            lines.append("")

        return "\n".join(lines)


def parse_title_cfg(text: str) -> Dict[str, Dict[str, str]]:
    """Parse an Ultimate `.cfg` file into `{section_name: {item: value}}`."""
    sections: Dict[str, Dict[str, str]] = {}
    current_section: Optional[str] = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current_section = line[1:-1].strip()
            sections.setdefault(current_section, {})
            continue
        if "=" in line and current_section is not None:
            k, v = line.split("=", 1)
            sections[current_section][k.strip()] = v.strip()
    return sections


def _extract_manifest_title_config(manifest_path: Path) -> Dict[str, Any]:
    """Safely extract `TITLE` and `TITLE_CONFIG = {...}` from a `build.py` using AST."""
    out: Dict[str, Any] = {}
    try:
        tree = ast.parse(manifest_path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, SyntaxError, ValueError):
        return out

    for node in tree.body:
        target_name: Optional[str] = None
        val_node = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_name = node.targets[0].id
            val_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            val_node = node.value

        if target_name == "TITLE" and val_node is not None:
            try:
                val = ast.literal_eval(val_node)
                if isinstance(val, str):
                    out["title"] = val
            except Exception:
                pass
        elif target_name == "TITLE_CONFIG" and val_node is not None:
            try:
                val = ast.literal_eval(val_node)
                if isinstance(val, dict):
                    out.update(val)
            except Exception:
                pass
    return out


def _extract_source_directives(source_text: str) -> Dict[str, Any]:
    """Parse inline `@c64u key=value ...` comment directives and light hardware heuristics."""
    overrides: Dict[str, Any] = {}

    # Heuristics first (overridden by explicit directives)
    upper = source_text.upper()
    if "$D420" in upper or "0XD420" in upper:
        overrides.setdefault("second_sid_address", "$D420")
    elif "$D500" in upper or "0XD500" in upper:
        overrides.setdefault("second_sid_address", "$D500")

    has_dc00 = "$DC00" in upper or "0XDC00" in upper
    has_dc01 = "$DC01" in upper or "0XDC01" in upper
    if has_dc01 and not has_dc00:
        overrides.setdefault("joystick_port", 1)

    if "$DF00" in upper or "0XDF00" in upper:
        overrides.setdefault("reu_enabled", True)

    # Explicit `@c64u sid=8580 joystick=port2 swapper=Normal speed=1 dual_sid=$D420 reu=512kb cart=EasyFlash`
    for m in _DIRECTIVE_RE.finditer(source_text):
        tokens = m.group(1).strip().split()
        for tok in tokens:
            if "=" not in tok:
                continue
            k, v = tok.split("=", 1)
            k = k.strip().lower()
            v = v.strip().strip("'\"")
            if k in ("video", "video_standard", "system", "region"):
                vu = v.upper()
                if vu in ("PAL", "NTSC", "PAL-60", "NTSC-50"):
                    overrides["video_standard"] = vu
            elif k in ("sid", "sid_model") and v in ("6581", "8580"):
                overrides["sid_model"] = v
            elif k in ("sid_addr", "sid_address"):
                overrides["sid_address"] = v
            elif k in ("dual_sid", "second_sid", "second_sid_address"):
                overrides["second_sid_address"] = v
            elif k in ("second_sid_model",) and v in ("6581", "8580"):
                overrides["second_sid_model"] = v
            elif k in ("joy", "joystick", "joystick_port"):
                vl = v.lower().replace("port", "")
                if vl in ("1", "2"):
                    overrides["joystick_port"] = int(vl)
            elif k in ("swapper", "joystick_swapper"):
                overrides["joystick_swapper"] = v.replace("_", " ")
            elif k in ("speed", "cpu_speed", "cpu_speed_mhz"):
                try:
                    overrides["cpu_speed_mhz"] = int(v.lower().rstrip("mhz"))
                except ValueError:
                    pass
            elif k in ("turbo", "turbo_control"):
                tv = v.replace("_", " ").strip()
                for cand in ("Off", "Manual", "U64 Turbo Registers", "TurboEnable Bit"):
                    if tv.lower() == cand.lower():
                        overrides["turbo_control"] = cand
                        break
            elif k in ("reu", "reu_enabled", "reu_size"):
                rv = v.strip().lower()
                if rv in ("off", "false", "0", "no", "disabled"):
                    overrides["reu_enabled"] = False
                elif rv in ("on", "true", "1", "yes", "enabled"):
                    overrides["reu_enabled"] = True
                elif rv.replace(" ", "") in _REU_SIZE_ALIASES:
                    overrides["reu_enabled"] = True
                    overrides["reu_size"] = _REU_SIZE_ALIASES[rv.replace(" ", "")]
            elif k in ("cart", "cartridge", "cartridge_preference"):
                cv = v.replace("_", " ").strip()
                for cand in (
                    "Auto", "None", "Internal", "External", "EasyFlash",
                    "Action Replay", "Retro Replay", "Super Snapshot", "Final Cartridge III",
                ):
                    if cv.lower() == cand.lower():
                        overrides["cartridge_preference"] = cand
                        break
    return overrides


def infer_title_config(
    *,
    title: Optional[str] = None,
    source_path: Optional[Union[str, Path]] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> TitleConfig:
    """
    Build a `TitleConfig` by layering:
      1. Sensible C64 defaults (6581 @ $D400, Joystick Port 2 Normal, 1 MHz)
      2. Source directives & heuristics (`@c64u ...`)
      3. Sibling `c64u_title.json` if present
      4. `TITLE_CONFIG` dict in `build.py` manifest if present
      5. Explicit caller `overrides`
    """
    merged: Dict[str, Any] = {}

    if source_path is not None:
        sp = Path(source_path)
        if sp.is_file():
            try:
                text = sp.read_text(encoding="utf-8", errors="ignore")
                merged.update(_extract_source_directives(text))
            except OSError:
                pass
            json_cfg = sp.parent / "c64u_title.json"
            if json_cfg.is_file():
                try:
                    data = json.loads(json_cfg.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        merged.update(data)
                except Exception:
                    pass
            merged.setdefault("title", sp.stem.upper())

    if manifest_path is not None:
        mp = Path(manifest_path)
        if mp.is_file():
            json_cfg = mp.parent / "c64u_title.json"
            if json_cfg.is_file():
                try:
                    data = json.loads(json_cfg.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        merged.update(data)
                except Exception:
                    pass
            merged.update(_extract_manifest_title_config(mp))

    if title:
        merged["title"] = title
    if overrides:
        merged.update({k: v for k, v in overrides.items() if v is not None})

    return TitleConfig.model_validate(merged)


def write_title_config(
    artifact_path: Union[str, Path],
    config: Optional[TitleConfig] = None,
    *,
    source_path: Optional[Union[str, Path]] = None,
    manifest_path: Optional[Union[str, Path]] = None,
    overrides: Optional[Dict[str, Any]] = None,
    cfg_path: Optional[Union[str, Path]] = None,
) -> Path:
    """
    Write an Ultimate Firmware 3.15 per-title `<stem>.cfg` file next to `artifact_path`.

    Example: `write_title_config("game_dev/tornado/game/tornado.prg")` writes
    `game_dev/tornado/game/tornado.cfg`.
    """
    target = Path(artifact_path).resolve()
    out_cfg = Path(cfg_path).resolve() if cfg_path else target.with_suffix(".cfg")

    if config is None:
        config = infer_title_config(
            title=target.stem.upper(),
            source_path=source_path,
            manifest_path=manifest_path,
            overrides=overrides,
        )
    elif overrides:
        data = config.model_dump()
        data.update({k: v for k, v in overrides.items() if v is not None})
        config = TitleConfig.model_validate(data)

    out_cfg.parent.mkdir(parents=True, exist_ok=True)
    out_cfg.write_text(config.render_cfg(), encoding="utf-8", newline="\n")
    return out_cfg


__all__ = [
    "CartridgePreference",
    "DigiLevel",
    "FilterResonance",
    "JoystickPort",
    "JoystickSwapperMode",
    "REUSize",
    "SidModel",
    "TitleConfig",
    "TurboControlMode",
    "VALID_CPU_SPEEDS",
    "VALID_SID_ADDRESSES",
    "VideoStandard",
    "infer_title_config",
    "parse_title_cfg",
    "write_title_config",
]
