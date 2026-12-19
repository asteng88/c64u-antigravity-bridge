"""
AI CLI (`agy` & `claude`) Auto-Detection, Setup Walkthrough & Prompt Orchestrator
for C64 Studio IDE.

Supports:
- Automatic discovery of Antigravity CLI (`agy`) and Claude Code CLI (`claude`)
  across PATH and standard OS install roots.
- Guided & automated installation via official install scripts.
- One-click `c64u-studio` MCP server registration with `agy mcp add` or `claude mcp add`.
- Multi-language C64 prompt orchestration (6502 KickAssembler, C/Oscar64/CC65, Python-to-6502)
  with live line streaming, multi-turn `--continue`, and fenced code block extraction.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .env import get_app_root


INSTALL_URL_PS1 = "https://antigravity.google/cli/install.ps1"
INSTALL_URL_CMD = "https://antigravity.google/cli/install.cmd"
INSTALL_URL_SH = "https://antigravity.google/cli/install.sh"

INSTALL_CMD_WINDOWS_PS1 = f"irm {INSTALL_URL_PS1} | iex"
INSTALL_CMD_WINDOWS_CMD = (
    f"curl -fsSL {INSTALL_URL_CMD} -o install.cmd && install.cmd && del install.cmd"
)
INSTALL_CMD_UNIX = f"curl -fsSL {INSTALL_URL_SH} | bash"

CLAUDE_INSTALL_URL_PS1 = "https://claude.ai/install.ps1"
CLAUDE_INSTALL_URL_CMD = "https://claude.ai/install.cmd"
CLAUDE_INSTALL_URL_SH = "https://claude.ai/install.sh"

CLAUDE_INSTALL_CMD_WINDOWS_PS1 = f"irm {CLAUDE_INSTALL_URL_PS1} | iex"
CLAUDE_INSTALL_CMD_WINDOWS_CMD = (
    f"curl -fsSL {CLAUDE_INSTALL_URL_CMD} -o install.cmd && install.cmd && del install.cmd"
)
CLAUDE_INSTALL_CMD_UNIX = f"curl -fsSL {CLAUDE_INSTALL_URL_SH} | bash"

AI_PROVIDERS: Tuple[Tuple[str, str], ...] = (
    ("agy", "Antigravity (agy)"),
    ("claude", "Claude Code (claude)"),
)

DEFAULT_AGY_MODELS: List[Tuple[str, str]] = [
    ("", "Default CLI Model"),
    ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (High)"),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
    ("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)"),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Medium)"),
    ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
    ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)"),
]

DEFAULT_CLAUDE_MODELS: List[Tuple[str, str]] = [
    ("", "Default CLI Model"),
    ("sonnet", "Claude Sonnet (Latest)"),
    ("opus", "Claude Opus (Latest)"),
    ("haiku", "Claude Haiku (Latest)"),
]

AGY_EFFORT_LEVELS: Tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")

_EFFORT_ORDER_LONGEST: Tuple[str, ...] = ("xhigh", "medium", "high", "max", "low")
_EFFORT_ID_RE = re.compile(
    r"(?:^|[-_.\s/])(xhigh|medium|high|max|low)(?:$|[-_.\s/)])",
    re.IGNORECASE,
)
_EFFORT_PAREN_RE = re.compile(
    r"\(\s*(xhigh|medium|high|max|low)\s*\)",
    re.IGNORECASE,
)


def infer_effort_from_model(model_id: str, label: str = "") -> Optional[str]:
    """
    Extract an explicit reasoning effort level (``low``, ``medium``, ``high``, ``xhigh``, ``max``)
    encoded inside a model ID or display label (e.g. ``'gemini-4-neon-high'`` or
    ``'Gemini 4 Neon (High)'``). Returns ``None`` if the model does not hardcode an effort tier.
    """
    for text in (model_id or "", label or ""):
        s = text.strip()
        if not s:
            continue
        m_paren = _EFFORT_PAREN_RE.search(s)
        if m_paren:
            val = m_paren.group(1).lower()
            if val in AGY_EFFORT_LEVELS:
                return val
        m_id = _EFFORT_ID_RE.search(s)
        if m_id:
            val = m_id.group(1).lower()
            if val in AGY_EFFORT_LEVELS:
                return val
    return None


def _strip_effort_token(model_id: str) -> str:
    """Return the base model stem with any trailing/embedded effort token removed."""
    s = (model_id or "").strip().lower()
    for eff in _EFFORT_ORDER_LONGEST:
        if s.endswith(f"-{eff}") or s.endswith(f"_{eff}") or s.endswith(f" {eff}"):
            return s[: -(len(eff) + 1)].strip("-_ ")
    return s


def match_model_for_effort(
    model_id: str,
    target_effort: str,
    choices: Sequence[Tuple[str, str]],
) -> Optional[str]:
    """
    If ``model_id`` has a sibling variant in ``choices`` matching ``target_effort``
    (e.g. ``'gemini-4-neon-high'`` -> ``'gemini-4-neon-medium'``), return that sibling's ID.
    """
    eff = (target_effort or "").strip().lower()
    if eff not in AGY_EFFORT_LEVELS or not (model_id or "").strip():
        return None
    base = _strip_effort_token(model_id)
    if not base:
        return None
    for mid, lbl in choices:
        if not mid:
            continue
        if _strip_effort_token(mid) == base and infer_effort_from_model(mid, lbl) == eff:
            return mid
    return None


def available_efforts_for_model(
    model_id: str,
    choices: Sequence[Tuple[str, str]],
    label: str = "",
) -> Tuple[str, ...]:
    """
    Return the valid effort choices for ``model_id``.
    - If the model has no built-in effort tier (e.g. Default CLI Model or Claude ``sonnet``),
      returns all ``AGY_EFFORT_LEVELS``.
    - If the model encodes an effort tier, returns the exact effort tiers available among
      sibling variants of that same base model (e.g. ``('medium', 'high')`` or ``('high',)``).
    """
    inferred = infer_effort_from_model(model_id, label)
    if inferred is None:
        return AGY_EFFORT_LEVELS
    base = _strip_effort_token(model_id)
    found: List[str] = []
    for mid, lbl in choices:
        if mid and _strip_effort_token(mid) == base:
            e = infer_effort_from_model(mid, lbl)
            if e and e not in found:
                found.append(e)
    if inferred not in found:
        found.append(inferred)
    ordered = tuple(e for e in AGY_EFFORT_LEVELS if e in found)
    return ordered or (inferred,)


def normalize_provider(provider: Optional[str]) -> str:
    """Normalize an AI CLI provider identifier to 'agy' or 'claude'."""
    val = (provider or "").strip().lower()
    if val in ("claude", "claude-code", "claude_code", "claude.exe"):
        return "claude"
    return "agy"


def provider_display_name(provider: str) -> str:
    """Human-readable display name for an AI CLI provider."""
    return "Claude Code CLI" if normalize_provider(provider) == "claude" else "Antigravity CLI"


def provider_short_tag(provider: str) -> str:
    """Short uppercase badge/log tag for an AI CLI provider."""
    return "CLAUDE" if normalize_provider(provider) == "claude" else "AGY"


def default_models_for_provider(provider: str) -> List[Tuple[str, str]]:
    """Return default model choices for the specified AI CLI provider."""
    if normalize_provider(provider) == "claude":
        return list(DEFAULT_CLAUDE_MODELS)
    return list(DEFAULT_AGY_MODELS)


def install_commands_for_provider(provider: str) -> Tuple[str, str]:
    """Return (primary_install_cmd, alt_install_cmd) for the current OS and provider."""
    is_win = os.name == "nt"
    if normalize_provider(provider) == "claude":
        return (
            CLAUDE_INSTALL_CMD_WINDOWS_PS1 if is_win else CLAUDE_INSTALL_CMD_UNIX,
            CLAUDE_INSTALL_CMD_WINDOWS_CMD if is_win else "",
        )
    return (
        INSTALL_CMD_WINDOWS_PS1 if is_win else INSTALL_CMD_UNIX,
        INSTALL_CMD_WINDOWS_CMD if is_win else "",
    )


CODE_BLOCK_RE = re.compile(
    r"```([a-zA-Z0-9_+-]*)\s*\n(.*?)```",
    re.DOTALL,
)


@dataclass
class ExtractedCodeBlock:
    """A fenced code block extracted from an AI CLI response."""

    language_tag: str
    studio_mode: str  # "asm", "c", or "py"
    code: str


@dataclass
class AgyStatus:
    """Snapshot of local AI CLI (`agy` or `claude`) installation and configuration state."""

    installed: bool
    binary_path: Optional[Path] = None
    version: Optional[str] = None
    mcp_configured: bool = False
    settings_exists: bool = False
    models: List[Tuple[str, str]] = field(default_factory=lambda: list(DEFAULT_AGY_MODELS))
    install_command: str = ""
    install_command_alt: str = ""
    status_message: str = ""
    error: Optional[str] = None
    provider: str = "agy"


@dataclass
class AgyPromptResult:
    """Result of executing a prompt through the Antigravity CLI (`agy`)."""

    success: bool
    response_text: str
    stderr: str
    return_code: int
    command: List[str]
    code_blocks: List[ExtractedCodeBlock] = field(default_factory=list)
    error_message: Optional[str] = None
    touched_files: List[Path] = field(default_factory=list)
    conversation_id: Optional[str] = None

    @property
    def primary_code_block(self) -> Optional[ExtractedCodeBlock]:
        """Return the most relevant C64 code block (preferring the largest valid block)."""
        if not self.code_blocks:
            return None
        return max(self.code_blocks, key=lambda b: len(b.code))


_SKIPPED_FENCE_TAGS = {
    "bash",
    "sh",
    "zsh",
    "powershell",
    "ps1",
    "cmd",
    "bat",
    "json",
    "toml",
    "yaml",
    "markdown",
    "md",
    "text",
    "txt",
}


def classify_code_block(lang_tag: str, code: str, preferred_mode: str = "asm") -> str:
    """Map a markdown code fence tag or code heuristics to 'asm', 'c', 'py', or 'def'."""
    tag = (lang_tag or "").strip().lower()
    if tag in {"asm", "s", "6502", "6510", "kickass", "kickassembler", "acme", "ca65"}:
        return "asm"
    if tag in {"c", "cpp", "c++", "cc", "cxx", "h", "hpp", "oscar64", "cc65"}:
        return "c"
    if tag in {"py", "python", "python3"}:
        return "def" if preferred_mode == "def" else "py"

    # Content-based fallback when fence has no language tag
    if "#include" in code or "int main(" in code or "void main(" in code:
        return "c"
    if "BasicUpstart2" in code or re.search(
        r"^\s*(lda|sta|ldx|ldy|jsr|jmp|sei)\b", code, re.IGNORECASE | re.MULTILINE
    ):
        return "asm"
    if preferred_mode == "def" and (
        "PATTERNS" in code or "SPRITES" in code or "STEPS" in code or "TILES" in code or "LEVELS" in code
    ):
        return "def"
    if "def " in code or "while True:" in code or "border_color(" in code or "wait_raster(" in code:
        return "py"
    return preferred_mode


def extract_code_blocks(markdown_text: str, preferred_mode: str = "asm") -> List[ExtractedCodeBlock]:
    """Extract all fenced code blocks from an Antigravity CLI markdown response."""
    blocks: List[ExtractedCodeBlock] = []
    for match in CODE_BLOCK_RE.finditer(markdown_text or ""):
        raw_tag = match.group(1) or ""
        raw_code = match.group(2).strip("\r\n")
        if not raw_code.strip():
            continue
        # Skip tiny shell/install/config snippets
        if raw_tag.strip().lower() in _SKIPPED_FENCE_TAGS:
            continue
        mode = classify_code_block(raw_tag, raw_code, preferred_mode=preferred_mode)
        blocks.append(
            ExtractedCodeBlock(
                language_tag=raw_tag.strip().lower() or mode,
                studio_mode=mode,
                code=raw_code + "\n",
            )
        )
    return blocks


def extract_streaming_code_preview(
    markdown_text: str,
    preferred_mode: str = "asm",
) -> Optional[ExtractedCodeBlock]:
    """
    Extract an in-progress (unclosed) or completed fenced code block from partial
    streaming markdown so C64 Studio can live-render generated code in the editor.
    """
    if not markdown_text:
        return None
    # Check if there is a trailing unclosed ```<tag>\n<code> block actively streaming
    remainder = CODE_BLOCK_RE.sub("", markdown_text)
    open_match = re.search(r"```([a-zA-Z0-9_+-]*)[ \t]*\r?\n(.*)$", remainder, re.DOTALL)
    if open_match:
        raw_tag = open_match.group(1) or ""
        raw_code = open_match.group(2).lstrip("\r\n")
        if raw_code.strip() and raw_tag.strip().lower() not in _SKIPPED_FENCE_TAGS:
            mode = classify_code_block(raw_tag, raw_code, preferred_mode=preferred_mode)
            return ExtractedCodeBlock(
                language_tag=raw_tag.strip().lower() or mode,
                studio_mode=mode,
                code=raw_code,
            )

    completed = extract_code_blocks(markdown_text, preferred_mode=preferred_mode)
    if completed:
        return max(completed, key=lambda b: len(b.code))
    return None


def infer_prompt_language(user_prompt: str, fallback_mode: str = "asm") -> str:
    """Detect when a prompt explicitly asks for Assembly, C/Oscar64, or Python."""
    low = (user_prompt or "").lower()
    if re.search(r"\b(kickassembler|kickass|6502\s+asm|6502\s+assembly|in\s+assembly|in\s+asm|\.asm)\b", low):
        return "asm"
    if re.search(r"\b(oscar64|cc65|in\s+c\+\+|in\s+c99|in\s+c\b|\.c\b)", low):
        return "c"
    if re.search(r"\b(in\s+python|python-to-6502|\.py\b)", low) and fallback_mode != "def":
        return "py"
    return fallback_mode


GAME_PROJECT_STRUCTURE_GUIDANCE = (
    "Game Project Structure (REQUIRED for multi-asset C64 games under `game_dev/<slug>/`):\n"
    "Always organize games using the standard `tools/build/build_tool.py` layout:\n"
    "- `game_dev/<slug>/build.py`: Declarative manifest (`TITLE = \"...\"` and `STEPS = [...]`) with steps:\n"
    "  `(\"sprites\", \"sprites/<slug>_sprites.py\")`, `(\"tileset\", \"map/<slug>_map.py\")`, "
    "`(\"song\", \"music/<slug>_theme.py\")`, `(\"koala\", \"loading/loading_scene.py\")`, "
    "and `(\"asm\", \"game/<slug>.asm\")` (plus `(\"levels\", ...)` if needed).\n"
    "- `game_dev/<slug>/sprites/<slug>_sprites.py`: Sprite bank definition for `tools/sprites/sprite_tool.py`.\n"
    "- `game_dev/<slug>/map/<slug>_map.py`: Charset/tileset/map definition for `tools/charset/tileset_tool.py`.\n"
    "- `game_dev/<slug>/music/<slug>_theme.py`: Song definition for `tools/sid/song_tool.py` "
    "(`ASM = \"music.asm\"`, `INSTRUMENTS`, `PATTERNS`, `ORDERS`, `FILTER_CUTOFF`, `FILTER_ROUTING`).\n"
    "- `game_dev/<slug>/loading/loading_scene.py`: Koala title screen for `tools/bitmap/koala_tool.py` (`OUTPUT = \"loading\"`).\n"
    "- `game_dev/<slug>/game/<slug>.asm`: Main KickAssembler source (`BasicUpstart2(boot)`) importing generated "
    "assets/constants BEFORE code references them, built via `python tools/build/build_tool.py game_dev/<slug>/build.py`.\n"
    "- **CRITICAL 6510 Boot/IRQ Safety**: When banking out KERNAL (`$01 = #$35`), ALWAYS disable CIA1/CIA2 IRQs "
    "(`lda #$7F; sta $DC0D; sta $DD0D; lda $DC0D; lda $DD0D`) and install `$FFFE/$FFFF` + `$FFFA/$FFFB` vectors "
    "(e.g., an `rti` stub or raster IRQ) BEFORE `cli`, and set `$DD02 |= 3` before selecting VIC bank via `$DD00`.\n"
    "- Isometric terrain: `(\"isotiles\", \"map/<slug>_iso.py\")` step; full-resolution title art: `FULL_RES = True`.\n"
    "Game engine checklist (each item was a real bug; details and fixes in references/game_engine_pitfalls.md):\n"
    "1. Scrolling: publish fine scroll, screen page ($D018) and sprite positions as ONE frame state and let the\n"
    "   raster IRQ apply them together; never apply fine scroll before the coarse-shifted screen is ready.\n"
    "2. Coarse scroll by shifting the double-buffered screen and drawing only the new edge; rebuild colour RAM\n"
    "   from a colour map in the IRQ right after the page flip; measure the latest raster line the main loop\n"
    "   publishes on its heaviest frame and keep ~10 lines of margin.\n"
    "3. Raster splits: write $D011 first in the handler, at a line that is never a bad line for any fine-scroll\n"
    "   value, and keep the VIC idle between the playfield and a HUD so no partial row shifts the HUD.\n"
    "4. Switching screens (title, briefing, map, game over): switch the game's raster IRQ off ($D01A = 0) first,\n"
    "   on every path; re-install it when play starts.\n"
    "5. Double buffering: banners, HUD rows and sprite pointers go to BOTH screen pages.\n"
    "6. Sound: before any wait-for-fire loop or banner, finish or silence sound effects; play music only on the\n"
    "   screens meant for it and silence the SID when leaving them.\n"
    "7. Spawn/target points: validate at build time that the player can reach them (movement clamps + pickup\n"
    "   tolerance + margin), that nothing hides them, and spread them with a stride coprime to the area count.\n"
    "8. Verify with tools/gamecheck/game_check.py (studio GAME CHECK, build_tool --check N), then on VICE/hardware.\n"
)


def _is_game_project_prompt(
    user_prompt: str,
    language_mode: str = "asm",
    active_file: Optional[Path] = None,
) -> bool:
    """Return True only when the request or active file is for a multi-asset C64 game project."""
    if language_mode == "def":
        return True
    if active_file is not None:
        parts_low = {p.lower() for p in active_file.parts}
        if "game_dev" in parts_low or active_file.name.lower() == "build.py":
            return True
    low = (user_prompt or "").lower()
    return bool(
        re.search(
            r"\b(game_dev|build\.py|full\s+game|new\s+game|build\s+(?:a|an|the|this)\s+[\w\s-]*game|"
            r"create\s+(?:a|an|the)\s+[\w\s-]*game|make\s+(?:a|an|the)\s+[\w\s-]*game|"
            r"arcade\s+game|platformer|shooter|shmup)\b",
            low,
        )
    )


def _is_broad_or_app_dir(path: Path) -> bool:
    """Return True if ``path`` is too broad to expose as an AI working directory.

    Prevents the AI CLI from wandering across the user's home directory, Desktop,
    Documents, Downloads, drive/filesystem roots, or C64U Studio's own install directory.
    """
    try:
        resolved = path.resolve()
    except OSError:
        return True
    # Filesystem or drive root (e.g. '/', 'C:\\', 'P:\\')
    if resolved == resolved.parent:
        return True
    try:
        home = Path.home().resolve()
        broad_home_dirs = {
            home,
            home / "Desktop",
            home / "Documents",
            home / "Downloads",
            home / "Projects",
        }
        if resolved in broad_home_dirs:
            return True
    except Exception:
        pass
    try:
        app_root = get_app_root().resolve()
        if resolved == app_root:
            return True
    except Exception:
        pass
    return False


def is_path_in_ai_scope(
    candidate: Path,
    *,
    allowed_files: Set[Path],
    allowed_dirs: Set[Path],
) -> bool:
    """Return True iff ``candidate`` is one of the opened IDE files or inside an allowed project dir."""
    try:
        resolved = candidate.resolve()
    except OSError:
        return False
    if resolved in allowed_files:
        return True
    for d in allowed_dirs:
        try:
            resolved.relative_to(d)
            return True
        except ValueError:
            continue
    return False


def resolve_ai_workspace_scope(
    *,
    active_file: Optional[Path] = None,
    open_files: Optional[Sequence[Path]] = None,
    fallback_workspace: Optional[Path] = None,
    restrict_to_ide_scope: bool = False,
    isolate_sandbox: bool = False,
) -> Tuple[Optional[Path], Set[Path], Set[Path], bool]:
    """Resolve ``(scoped_cwd, allowed_files, allowed_dirs, use_temp_sandbox)`` for an AI CLI run.

    When ``restrict_to_ide_scope`` is True:
    - Only files currently opened in the IDE (and their tight project directory, when not a
      broad folder like Home/Desktop/AppRoot) are allowed.
    - If no saved IDE file is open (or the opened file sits directly in Home/Desktop/AppRoot,
      or ``isolate_sandbox=True``), ``use_temp_sandbox=True`` runs the CLI in an isolated empty
      temporary directory so it cannot inspect or wander into unrelated files on the computer.
    """
    saved_files: List[Path] = []
    seen: Set[Path] = set()
    for raw in ([active_file] if active_file is not None else []) + list(open_files or ()):
        if raw is None:
            continue
        try:
            rp = Path(raw).resolve()
        except OSError:
            continue
        if rp not in seen:
            seen.add(rp)
            saved_files.append(rp)

    allowed_files: Set[Path] = set(saved_files)
    allowed_dirs: Set[Path] = set()

    if isolate_sandbox:
        return (None, allowed_files, set(), True)

    if not restrict_to_ide_scope:
        fb = (fallback_workspace or Path.cwd()).resolve()
        allowed_dirs.add(fb)
        for sf in saved_files:
            if sf.parent.is_dir():
                allowed_dirs.add(sf.parent.resolve())
        return (fb, allowed_files, allowed_dirs, False)

    # Strict IDE scoping: only expose tight project directories of opened IDE files
    for sf in saved_files:
        parent = sf.parent.resolve()
        if parent.is_dir() and not _is_broad_or_app_dir(parent):
            allowed_dirs.add(parent)

    primary_cwd: Optional[Path] = None
    if active_file is not None:
        ap = Path(active_file).resolve().parent
        if ap.is_dir() and not _is_broad_or_app_dir(ap):
            primary_cwd = ap
    if primary_cwd is None and allowed_dirs:
        primary_cwd = sorted(allowed_dirs)[0]

    if primary_cwd is None:
        return (None, allowed_files, set(), True)

    return (primary_cwd, allowed_files, allowed_dirs, False)


def build_c64_prompt(
    user_prompt: str,
    language_mode: str = "asm",
    current_code: str = "",
    active_file: Optional[Path] = None,
    include_code_context: bool = True,
    open_files: Optional[Sequence[Path]] = None,
    open_buffers: Optional[Sequence[Tuple[str, str, Optional[Path], str]]] = None,
    scoped_dir: Optional[Path] = None,
    restrict_to_ide_scope: bool = True,
) -> str:
    """
    Wrap the user's prompt with concise C64 Studio target guidance and strict IDE-only
    workspace scoping so `agy`/`claude` focuses exclusively on the opened IDE program(s).
    """
    # Pass slash commands through verbatim
    stripped = user_prompt.strip()
    if stripped.startswith("/") or stripped.startswith("!"):
        return stripped

    if language_mode == "c":
        lang_guidance = (
            "Target Platform: Commodore 64 (MOS 6510 / VIC-II $D000 / SID $D400) in C (Oscar64 / CC65).\n"
            "Return complete, compilable C source code inside a single ```c fenced block.\n"
            "Prefer Oscar64 conventions (e.g. `<c64/vic.h>`, `<c64/sid.h>`, or direct volatile uint8_t* "
            "memory-mapped registers at 0x0400, 0xD800, 0xD020, 0xD021, 0xD400 so it compiles cleanly)."
        )
        fence_tag = "c"
    elif language_mode == "def":
        lang_guidance = (
            "Target Platform: C64 Studio Game Dev Python Asset / Build Definition.\n"
            "Return the complete updated Python definition file inside a single ```python fenced block, "
            "preserving the file's top-level schema constants (such as `INSTRUMENTS`/`PATTERNS`/`ORDERS`, "
            "`SPRITES`, `TILES`/`MAP`, `STEPS`, or `LEVELS`) so F7 builds it cleanly."
        )
        fence_tag = "python"
    elif language_mode == "py":
        lang_guidance = (
            "Target Platform: C64 Studio Python-to-6502 AST Transpiler.\n"
            "Return complete Python code inside a single ```python fenced block using ONLY supported "
            "bare-metal C64 intrinsics: `poke(addr, val)`, `peek(addr)`, `border_color(c)`, "
            "`background_color(c)`, `wait_raster(line)`, `clear_screen()`, `print_str(col, row, text, color)`, "
            "`sid_tone(freq, waveform)`, `delay(loops)`, `asm(\"\"\"...\"\"\")`, integer variables, "
            "`while`/`for range(...)`/`if` statements, and `COLOR_*` constants."
        )
        fence_tag = "python"
    else:
        lang_guidance = (
            "Target Platform: Commodore 64 (MOS 6510 / VIC-II / SID) using KickAssembler v5.x syntax.\n"
            "Return complete, assemblable 6502 assembly inside a single ```asm fenced block starting with "
            "`BasicUpstart2(start)` and `* = $0810`, using `//` comments."
        )
        fence_tag = "asm"

    ide_fast_path = (
        "IDE Execution Note: You are streaming live inside the C64U Studio IDE editor window. "
        "Generate and stream the complete requested code directly in your reply inside the fenced code block "
        "right away. C64U Studio automatically loads your fenced code block into the live editor "
        "and handles compilation and DMA execution."
    )

    scope_lines = [
        "STRICT IDE WORKSPACE SCOPE (MANDATORY):",
        "- ONLY look at, reference, modify, or create the program(s) currently opened in C64U Studio IDE (provided below).",
        "- DO NOT browse, list, search, read, or modify any other files or directories on this computer.",
        "- NEVER wander into the user's home directory, Desktop, Documents, OS folders, unrelated projects, "
        "or C64U Studio's own application/source files.",
        "- Do NOT invoke `run_command` / Bash shell commands or filesystem searches; rely on the opened IDE buffer(s) below "
        "and return the complete updated or newly created program in your fenced code block.",
    ]
    if scoped_dir is not None:
        scope_lines.append(f"- Allowed Project Directory (strict boundary): {scoped_dir}")
    else:
        scope_lines.append("- Allowed Disk Scope: NONE (unsaved/isolated IDE buffer — return code directly in your reply).")

    parts = [
        f"[C64U Studio IDE Context — Active Language: {language_mode.upper()}]",
        lang_guidance,
        ide_fast_path,
    ]
    if restrict_to_ide_scope:
        parts.append("\n".join(scope_lines))

    if _is_game_project_prompt(stripped, language_mode=language_mode, active_file=active_file):
        parts.append(GAME_PROJECT_STRUCTURE_GUIDANCE)

    opened_list: List[str] = []
    if open_buffers:
        for title, mode, fpath, _code in open_buffers:
            is_act = active_file is not None and fpath is not None and Path(fpath).resolve() == Path(active_file).resolve()
            marker = " [ACTIVE]" if is_act else ""
            loc = str(fpath) if fpath is not None else "(unsaved IDE tab)"
            opened_list.append(f"- {title} ({mode.upper()}): {loc}{marker}")
    elif open_files:
        for fp in open_files:
            is_act = active_file is not None and Path(fp).resolve() == Path(active_file).resolve()
            opened_list.append(f"- {Path(fp).name}: {fp}{' [ACTIVE]' if is_act else ''}")
    elif active_file is not None:
        opened_list.append(f"- {Path(active_file).name}: {active_file} [ACTIVE]")

    if opened_list:
        parts.append("Opened IDE Programs (focus ONLY on these):\n" + "\n".join(opened_list))
    elif active_file is not None:
        parts.append(f"Active Workspace File: {active_file}")

    if include_code_context and current_code.strip():
        trimmed = current_code.strip()
        if len(trimmed) <= 18000:
            parts.append(f"Current Editor Buffer:\n```{fence_tag}\n{trimmed}\n```")
        else:
            parts.append(
                f"Current Editor Buffer (truncated to 18000 chars):\n```{fence_tag}\n{trimmed[:18000]}\n```"
            )

    if include_code_context and open_buffers:
        other_sections: List[str] = []
        active_res = Path(active_file).resolve() if active_file is not None else None
        for title, mode, fpath, buf_code in open_buffers:
            if active_res is not None and fpath is not None and Path(fpath).resolve() == active_res:
                continue
            cleaned = (buf_code or "").strip()
            if not cleaned or cleaned == current_code.strip():
                continue
            tag = "c" if mode == "c" else ("python" if mode in ("py", "def") else "asm")
            excerpt = cleaned[:2500] + ("\n... (truncated)" if len(cleaned) > 2500 else "")
            other_sections.append(f"### {title} ({fpath or 'unsaved'})\n```{tag}\n{excerpt}\n```")
            if len(other_sections) >= 4:
                break
        if other_sections:
            parts.append("Other Opened IDE Program Buffers:\n" + "\n\n".join(other_sections))

    parts.append(f"User Request:\n{stripped}")
    return "\n\n".join(parts)


class AgyCliConnector:
    """Manages AI CLI (`agy` & `claude`) discovery, setup, MCP linking, and prompt execution."""

    def __init__(
        self,
        agy_bin: Optional[str] = None,
        workspace_dir: Optional[Path] = None,
        claude_bin: Optional[str] = None,
        provider: str = "agy",
    ):
        self._explicit_bin = agy_bin or os.getenv("AGY_BIN")
        self._explicit_claude_bin = claude_bin or os.getenv("CLAUDE_BIN")
        self.provider = normalize_provider(provider)
        self.workspace_dir = (workspace_dir or Path.cwd()).resolve()
        self.last_status: Optional[AgyStatus] = None
        self.last_statuses: Dict[str, AgyStatus] = {}
        self._fetched_models: Dict[str, List[Tuple[str, str]]] = {}

    @staticmethod
    def candidate_binary_paths(provider: str = "agy") -> List[Path]:
        """Return ordered platform-specific candidate paths where the CLI binary is installed."""
        prov = normalize_provider(provider)
        candidates: List[Path] = []
        home = Path.home()
        if prov == "claude":
            if os.name == "nt":
                local_appdata = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
                appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
                candidates.extend(
                    [
                        home / ".local" / "bin" / "claude.exe",
                        home / ".claude" / "local" / "claude.exe",
                        local_appdata / "Claude" / "claude.exe",
                        local_appdata / "Programs" / "claude" / "claude.exe",
                        appdata / "npm" / "claude.cmd",
                    ]
                )
            else:
                candidates.extend(
                    [
                        home / ".local" / "bin" / "claude",
                        home / ".claude" / "local" / "claude",
                        Path("/usr/local/bin/claude"),
                        Path("/opt/homebrew/bin/claude"),
                        home / ".npm-global" / "bin" / "claude",
                    ]
                )
            return candidates

        if os.name == "nt":
            local_appdata = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
            candidates.extend(
                [
                    local_appdata / "agy" / "bin" / "agy.exe",
                    local_appdata / "Programs" / "agy" / "bin" / "agy.exe",
                    local_appdata / "Programs" / "Antigravity" / "bin" / "agy.exe",
                    local_appdata
                    / "Programs"
                    / "Antigravity IDE"
                    / "resources"
                    / "app"
                    / "extensions"
                    / "agy"
                    / "bin"
                    / "agy.exe",
                    home / ".agy" / "bin" / "agy.exe",
                    home / ".local" / "bin" / "agy.exe",
                ]
            )
        else:
            candidates.extend(
                [
                    home / ".agy" / "bin" / "agy",
                    home / ".local" / "bin" / "agy",
                    Path("/usr/local/bin/agy"),
                    Path("/opt/homebrew/bin/agy"),
                ]
            )
        return candidates

    def find_binary(self, provider: Optional[str] = None) -> Optional[Path]:
        """Auto-detect the CLI executable for `provider` ('agy' or 'claude')."""
        prov = normalize_provider(provider or self.provider)
        explicit = self._explicit_claude_bin if prov == "claude" else self._explicit_bin
        if explicit:
            exp = Path(explicit)
            if exp.is_file():
                return exp.resolve()
            found_exp = shutil.which(explicit)
            if found_exp:
                return Path(found_exp).resolve()

        if prov == "claude":
            cmd_names = ("claude.exe", "claude.cmd", "claude") if os.name == "nt" else ("claude",)
        else:
            cmd_names = ("agy.exe", "agy") if os.name == "nt" else ("agy",)

        for cmd_name in cmd_names:
            which_hit = shutil.which(cmd_name)
            if which_hit:
                return Path(which_hit).resolve()

        cands = (
            self.candidate_binary_paths()
            if prov == "agy"
            else self.candidate_binary_paths("claude")
        )
        for cand in cands:
            if cand.is_file():
                return cand.resolve()

        return None

    def detect_cli(
        self,
        fetch_models: bool = False,
        provider: Optional[str] = None,
    ) -> AgyStatus:
        """Inspect CLI installation, version, settings, and C64U MCP registration."""
        prov = normalize_provider(provider or self.provider)
        disp_name = provider_display_name(prov)
        install_cmd, install_alt = install_commands_for_provider(prov)

        bin_path = self.find_binary(provider=prov)
        if prov == "claude":
            settings_file = Path.home() / ".claude" / "settings.json"
            global_mcp_file = Path.home() / ".claude.json"
        else:
            settings_file = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
            global_mcp_file = Path.home() / ".gemini" / "config" / "mcp_config.json"

        mcp_linked = False
        if global_mcp_file.is_file():
            try:
                mcp_txt = global_mcp_file.read_text(encoding="utf-8", errors="ignore")
                mcp_linked = "c64u-studio" in mcp_txt or "c64u-mcp" in mcp_txt
            except Exception:
                pass

        default_models = default_models_for_provider(prov)
        if bin_path is None:
            status = AgyStatus(
                installed=False,
                binary_path=None,
                version=None,
                mcp_configured=mcp_linked,
                settings_exists=settings_file.is_file(),
                models=default_models,
                install_command=install_cmd,
                install_command_alt=install_alt,
                status_message=f"{disp_name} ({prov}) not detected on this system.",
                provider=prov,
            )
            self.last_statuses[prov] = status
            if prov == self.provider:
                self.last_status = status
            return status

        version_str: Optional[str] = None
        err_str: Optional[str] = None
        try:
            res = subprocess.run(
                [str(bin_path), "--version"],
                capture_output=True,
                text=True,
                timeout=6.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
            m = re.search(r"(\d+\.\d+\.\d+[a-zA-Z0-9.-]*)", out)
            version_str = m.group(1) if m else (out.splitlines()[0].strip() if out else "detected")
        except Exception as exc:
            err_str = str(exc)

        if not mcp_linked:
            try:
                mcp_res = subprocess.run(
                    [str(bin_path), "mcp", "list"],
                    capture_output=True,
                    text=True,
                    timeout=6.0,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                combined_mcp = (mcp_res.stdout or "") + (mcp_res.stderr or "")
                if "c64u" in combined_mcp.lower():
                    mcp_linked = True
            except Exception:
                pass

        models = list(self._fetched_models.get(prov) or default_models)
        if fetch_models:
            fetched = self.fetch_available_models(bin_path=bin_path, provider=prov)
            if fetched:
                models = fetched

        ver_disp = f"v{version_str}" if version_str else "(unknown version)"
        status = AgyStatus(
            installed=True,
            binary_path=bin_path,
            version=version_str,
            mcp_configured=mcp_linked,
            settings_exists=settings_file.is_file(),
            models=models,
            install_command=install_cmd,
            install_command_alt=install_alt,
            status_message=f"{disp_name} {ver_disp} detected at {bin_path}",
            error=err_str,
            provider=prov,
        )
        self.last_statuses[prov] = status
        if prov == self.provider:
            self.last_status = status
        return status

    def fetch_available_models(
        self,
        bin_path: Optional[Path] = None,
        provider: Optional[str] = None,
    ) -> List[Tuple[str, str]]:
        """Query the installed AI CLI for currently available models and cache the result."""
        prov = normalize_provider(provider or self.provider)
        exe = bin_path or self.find_binary(provider=prov)
        fallback = list(self._fetched_models.get(prov) or default_models_for_provider(prov))
        if exe is None:
            return fallback

        if prov == "agy":
            try:
                mod_res = subprocess.run(
                    [str(exe), "models"],
                    capture_output=True,
                    text=True,
                    timeout=15.0,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                parsed_models: List[Tuple[str, str]] = [("", "Default CLI Model")]
                seen: set[str] = {""}
                for line in (mod_res.stdout or "").splitlines():
                    stripped = line.strip()
                    if not stripped:
                        continue
                    if "\t" in line:
                        mid, mlabel = line.split("\t", 1)
                        mid = mid.strip()
                        mlabel = mlabel.strip() or mid
                    else:
                        # Skip progress/header lines if stdout ever contains them
                        parts = stripped.split(None, 1)
                        if len(parts) < 2 or not re.match(r"^[a-z0-9][a-z0-9._-]{2,}$", parts[0]):
                            continue
                        mid, mlabel = parts[0].strip(), parts[1].strip()
                    if mid and mid not in seen:
                        seen.add(mid)
                        parsed_models.append((mid, mlabel))
                if len(parsed_models) > 1:
                    self._fetched_models[prov] = list(parsed_models)
                    return parsed_models
            except Exception:
                pass
            return fallback

        # Claude Code CLI: start with standard aliases and enrich with any aliases exposed by
        # `claude --help` (e.g. 'fable', 'opus', 'sonnet') or configured in ~/.claude/settings.json.
        parsed_claude: List[Tuple[str, str]] = list(DEFAULT_CLAUDE_MODELS)
        seen_c: set[str] = {mid for mid, _ in parsed_claude}
        try:
            help_res = subprocess.run(
                [str(exe), "--help"],
                capture_output=True,
                text=True,
                timeout=8.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            help_text = (help_res.stdout or "") + "\n" + (help_res.stderr or "")
            m_block = re.search(r"--model\s+<model>(.+?)(?:\n\s+--|\nCommands:|\Z)", help_text, re.DOTALL)
            if m_block:
                aliases = re.findall(r"'([a-zA-Z0-9._-]+)'", m_block.group(1))
                for alias in aliases:
                    low = alias.strip().lower()
                    if low and low not in seen_c:
                        seen_c.add(low)
                        parsed_claude.append((low, f"Claude {low.capitalize()} (Alias)"))
        except Exception:
            pass

        settings_file = Path.home() / ".claude" / "settings.json"
        if settings_file.is_file():
            try:
                cfg = json.loads(settings_file.read_text(encoding="utf-8", errors="ignore"))
                cfg_model = str(cfg.get("model", "") or "").strip()
                if cfg_model and cfg_model not in seen_c:
                    seen_c.add(cfg_model)
                    parsed_claude.append((cfg_model, f"{cfg_model} (Configured)"))
            except Exception:
                pass

        self._fetched_models[prov] = list(parsed_claude)
        return parsed_claude

    def detect_all_clis(self, fetch_models: bool = False) -> Dict[str, AgyStatus]:
        """Detect both Antigravity (`agy`) and Claude Code (`claude`) CLIs."""
        return {
            prov_id: self.detect_cli(fetch_models=fetch_models, provider=prov_id)
            for prov_id, _ in AI_PROVIDERS
        }

    def install_cli(
        self,
        progress_callback: Optional[Callable[[str], None]] = None,
        provider: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Download and install the official CLI (`agy` or `claude`)."""
        prov = normalize_provider(provider or self.provider)
        disp_name = provider_display_name(prov)
        install_ps1, _ = install_commands_for_provider(prov)
        install_unix = CLAUDE_INSTALL_CMD_UNIX if prov == "claude" else INSTALL_CMD_UNIX

        def _emit(msg: str) -> None:
            if progress_callback:
                progress_callback(msg)

        if os.name == "nt":
            _emit(f"Running official Windows installer: {install_ps1}")
            ps_exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
            cmd = [
                ps_exe,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                install_ps1,
            ]
        else:
            _emit(f"Running official Unix installer: {install_unix}")
            bash_exe = shutil.which("bash") or "/bin/bash"
            cmd = [bash_exe, "-c", install_unix]

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=180.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if res.stdout:
                for ln in res.stdout.strip().splitlines()[-6:]:
                    _emit(ln)
            st = self.detect_cli(fetch_models=True, provider=prov)
            if st.installed and st.binary_path:
                if prov == "agy":
                    try:
                        subprocess.run(
                            [str(st.binary_path), "install"],
                            capture_output=True,
                            text=True,
                            timeout=15.0,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                    except Exception:
                        pass
                return True, f"Installed {disp_name} v{st.version or ''} at {st.binary_path}"
            err_detail = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
            return False, f"Installer finished without detecting {prov} binary: {err_detail}"
        except Exception as exc:
            return False, f"Automatic {disp_name} installation failed: {exc}"

    def update_cli(self, provider: Optional[str] = None) -> Tuple[bool, str]:
        """Update an existing `agy` or `claude` installation."""
        prov = normalize_provider(provider or self.provider)
        disp_name = provider_display_name(prov)
        bin_path = self.find_binary(provider=prov)
        if not bin_path:
            return False, f"{disp_name} ({prov}) is not installed yet."
        try:
            res = subprocess.run(
                [str(bin_path), "update"],
                capture_output=True,
                text=True,
                timeout=120.0,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            st = self.detect_cli(fetch_models=True, provider=prov)
            out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
            model_count = max(0, len(st.models) - 1)
            models_suffix = f" ({model_count} models refreshed)" if model_count else ""
            if res.returncode == 0:
                base_msg = out or f"{disp_name} updated (v{st.version})."
                return True, f"{base_msg}{models_suffix}"
            return False, out or f"Update exited with code {res.returncode}"
        except Exception as exc:
            return False, f"Failed to run `{prov} update`: {exc}"

    def register_c64u_mcp(
        self,
        host: str = "c64u.local",
        port: int = 80,
        provider: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Register the `c64u-studio` MCP server with the selected CLI (`agy` or `claude`)."""
        prov = normalize_provider(provider or self.provider)
        disp_name = provider_display_name(prov)
        bin_path = self.find_binary(provider=prov)
        if not bin_path:
            return False, f"Install {disp_name} ({prov}) first before linking MCP."

        venv_mcp = self.workspace_dir / ".venv" / ("Scripts" if os.name == "nt" else "bin") / (
            "c64u-mcp.exe" if os.name == "nt" else "c64u-mcp"
        )
        # Remove any stale entry quietly first so `add` cleanly updates
        rm_cmds = (
            [[str(bin_path), "mcp", "remove", "-s", "user", "c64u-studio"], [str(bin_path), "mcp", "remove", "c64u-studio"]]
            if prov == "claude"
            else [[str(bin_path), "mcp", "remove", "c64u-studio"]]
        )
        for rm_cmd in rm_cmds:
            try:
                subprocess.run(
                    rm_cmd,
                    capture_output=True,
                    text=True,
                    timeout=8.0,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass

        env_flag = "-e" if prov == "claude" else "--env"
        env_flags = [
            env_flag,
            f"C64U_HOST={host}",
            env_flag,
            f"C64U_PORT={port}",
            env_flag,
            f"PYTHONPATH={self.workspace_dir / 'src'}",
        ]
        scope_flags = ["-s", "user"] if prov == "claude" else []
        venv_py = self.workspace_dir / ".venv" / ("Scripts" if os.name == "nt" else "bin") / (
            "python.exe" if os.name == "nt" else "python"
        )
        if venv_py.is_file():
            cmd = [
                str(bin_path),
                "mcp",
                "add",
                *scope_flags,
                *env_flags,
                "c64u-studio",
                "--",
                str(venv_py),
                "-m",
                "c64u_studio",
                "mcp",
            ]
        elif venv_mcp.is_file():
            cmd = [str(bin_path), "mcp", "add", *scope_flags, *env_flags, "c64u-studio", "--", str(venv_mcp)]
        else:
            py_exe = shutil.which("python") or "python"
            cmd = [
                str(bin_path),
                "mcp",
                "add",
                *scope_flags,
                *env_flags,
                "c64u-studio",
                "--",
                py_exe,
                "-m",
                "c64u_studio",
                "mcp",
            ]

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=15.0,
                cwd=self.workspace_dir,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
            self.detect_cli(provider=prov)
            if res.returncode == 0:
                return True, out or f"Linked `c64u-studio` MCP server to {disp_name}."
            return False, out or f"`{prov} mcp add` exited with code {res.returncode}"
        except Exception as exc:
            return False, f"Failed to register MCP server with {prov}: {exc}"

    def launch_interactive_terminal(
        self,
        initial_args: Optional[List[str]] = None,
        model: str = "",
        effort: str = "",
        provider: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Open `agy` or `claude` inside a visible OS terminal window rooted in the workspace."""
        prov = normalize_provider(provider or self.provider)
        disp_name = provider_display_name(prov)
        bin_path = self.find_binary(provider=prov)
        if not bin_path:
            return False, f"{disp_name} ({prov}) is not installed."
        extra: List[str] = []
        eff = infer_effort_from_model(model) or effort.strip()
        if model.strip():
            extra.extend(["--model", model.strip()])
        if eff:
            extra.extend(["--effort", eff])
        if initial_args:
            extra.extend(initial_args)
        try:
            if os.name == "nt":
                subprocess.Popen(
                    [
                        "cmd.exe",
                        "/c",
                        "start",
                        f"{disp_name} ({prov}) — C64 Studio Live Sync",
                        "cmd.exe",
                        "/k",
                        str(bin_path),
                        *extra,
                    ],
                    cwd=self.workspace_dir,
                )
            elif platform.system() == "Darwin":
                escaped = " ".join(
                    [f'cd "{self.workspace_dir}" && "{bin_path}"', *[f'"{a}"' for a in extra]]
                )
                subprocess.Popen(["osascript", "-e", f'tell app "Terminal" to do script "{escaped}"'])
            else:
                for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xterm"):
                    if shutil.which(term):
                        subprocess.Popen([term, "-e", str(bin_path), *extra], cwd=self.workspace_dir)
                        break
                else:
                    return False, f"Run `{bin_path}` in your terminal to complete authentication."
            return True, f"Launched interactive {disp_name} terminal ({bin_path.name})."
        except Exception as exc:
            return False, f"Could not open terminal window: {exc}"

    @staticmethod
    def _summarize_tool_target(params: dict) -> str:
        """Format a short target hint for live CLI tool status display."""
        for key in ("Path", "TargetFile", "file_path", "path", "source_path", "prg_path", "sid_path", "output_path"):
            val = params.get(key)
            if isinstance(val, str) and val.strip():
                return Path(val.strip()).name
        for key in ("CommandLine", "command", "query", "action"):
            val = params.get(key)
            if isinstance(val, str) and val.strip():
                clean = " ".join(val.strip().split())
                return clean[:38] + ("..." if len(clean) > 38 else "")
        return ""

    def run_prompt(
        self,
        prompt: str,
        *,
        language_mode: str = "asm",
        current_code: str = "",
        active_file: Optional[Path] = None,
        open_files: Optional[Sequence[Path]] = None,
        open_buffers: Optional[Sequence[Tuple[str, str, Optional[Path], str]]] = None,
        include_code_context: bool = True,
        continue_conversation: bool = False,
        exec_mode: str = "auto",
        model: str = "",
        effort: str = "",
        provider: Optional[str] = None,
        on_line: Optional[Callable[[str], None]] = None,
        on_delta: Optional[Callable[[str], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_file_write: Optional[Callable[[Path, Optional[str]], None]] = None,
        on_file_edit_start: Optional[Callable[[Path], None]] = None,
        raw_prompt: bool = False,
        restrict_to_ide_scope: bool = False,
        isolate_sandbox: bool = False,
    ) -> AgyPromptResult:
        """
        Execute a prompt via `agy` or `claude` (`--output-format stream-json -p`) in the
        scoped IDE workspace, streaming live tokens (`on_delta`), lines (`on_line`),
        tool/thinking status (`on_status`), and in-scope file writes (`on_file_write`).
        """
        prov = normalize_provider(provider or self.provider)
        disp_name = provider_display_name(prov)
        tag = provider_short_tag(prov)
        install_cmd, _ = install_commands_for_provider(prov)

        bin_path = self.find_binary(provider=prov)
        if not bin_path:
            return AgyPromptResult(
                success=False,
                response_text="",
                stderr="",
                return_code=-1,
                command=[],
                error_message=(
                    f"{disp_name} (`{prov}`) is not installed. Click 'CLI SETUP' to auto-install "
                    f"or run: {install_cmd}"
                ),
            )

        scoped_cwd, allowed_files, allowed_dirs, use_temp_sandbox = resolve_ai_workspace_scope(
            active_file=active_file,
            open_files=open_files,
            fallback_workspace=self.workspace_dir,
            restrict_to_ide_scope=restrict_to_ide_scope,
            isolate_sandbox=isolate_sandbox,
        )

        temp_sandbox_obj: Optional[tempfile.TemporaryDirectory[str]] = None
        sandbox_dir: Optional[Path] = None
        if use_temp_sandbox:
            temp_sandbox_obj = tempfile.TemporaryDirectory(prefix="c64u_ai_scope_")
            sandbox_dir = Path(temp_sandbox_obj.name).resolve()
            effective_cwd = sandbox_dir
            allowed_dirs = set(allowed_dirs) | {sandbox_dir}
        else:
            effective_cwd = scoped_cwd or self.workspace_dir

        full_prompt = (
            prompt
            if raw_prompt
            else build_c64_prompt(
                user_prompt=prompt,
                language_mode=language_mode,
                current_code=current_code,
                active_file=active_file,
                include_code_context=include_code_context,
                open_files=open_files,
                open_buffers=open_buffers,
                scoped_dir=scoped_cwd,
                restrict_to_ide_scope=True,
            )
        )

        eff = infer_effort_from_model(model) or effort.strip()
        cmd: List[str] = [str(bin_path)]
        extra_dirs = sorted(d for d in allowed_dirs if d != effective_cwd and (sandbox_dir is None or d != sandbox_dir))
        if prov == "claude":
            claude_mode_map = {
                "accept-edits": "acceptEdits",
                "plan": "plan",
                "auto": "auto",
            }
            if exec_mode in claude_mode_map:
                cmd.extend(["--permission-mode", claude_mode_map[exec_mode]])
            if restrict_to_ide_scope:
                cmd.extend(["--disallowedTools", "Bash"])
                for d in extra_dirs:
                    cmd.extend(["--add-dir", str(d)])
            if continue_conversation:
                cmd.append("--continue")
            if model.strip():
                cmd.extend(["--model", model.strip()])
            if eff:
                cmd.extend(["--effort", eff])
            cmd.extend(["--output-format", "stream-json", "--verbose", "--include-partial-messages", "-p", full_prompt])
        else:
            if exec_mode in {"accept-edits", "plan", "auto"}:
                cmd.extend(["--mode", exec_mode])
            if restrict_to_ide_scope:
                cmd.append("--sandbox")
                for d in extra_dirs:
                    cmd.extend(["--add-dir", str(d)])
            if continue_conversation:
                cmd.append("--continue")
            if model.strip():
                cmd.extend(["--model", model.strip()])
            if eff:
                cmd.extend(["--effort", eff])
            cmd.extend(["--output-format", "stream-json", "-p", full_prompt])

        text_chunks: List[str] = []
        line_buffer = ""
        stderr_chunks: List[str] = []
        touched_files: List[Path] = []
        sandbox_written_files: List[Path] = []
        conv_id: Optional[str] = None
        result_error: Optional[str] = None
        saw_stream_deltas = False
        file_write_tools = {
            "write_file",
            "edit_file",
            "create_file",
            "replace_file_content",
            "multi_replace_file_content",
            "Write",
            "Edit",
            "MultiEdit",
            "write",
            "edit",
        }

        def _emit_delta(delta: str) -> None:
            nonlocal line_buffer
            if not delta:
                return
            text_chunks.append(delta)
            if on_delta is not None:
                on_delta(delta)
            if on_line is not None:
                line_buffer += delta
                while "\n" in line_buffer:
                    ln, line_buffer = line_buffer.split("\n", 1)
                    on_line(ln.rstrip("\r"))

        def _emit_status(msg: str) -> None:
            if on_status is not None and msg:
                on_status(msg)

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=effective_cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert proc.stdout is not None

            def _drain_stderr() -> None:
                if proc.stderr is not None:
                    try:
                        data = proc.stderr.read()
                        if data:
                            stderr_chunks.append(data)
                    except Exception:
                        pass

            stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
            stderr_thread.start()

            for raw_line in proc.stdout:
                clean_line = raw_line.rstrip("\r\n")
                if not clean_line:
                    continue

                parsed_evt = None
                stripped_ln = clean_line.lstrip()
                if stripped_ln.startswith("{"):
                    try:
                        cand = json.loads(stripped_ln)
                        if isinstance(cand, dict) and ("event" in cand or "type" in cand):
                            parsed_evt = cand
                    except Exception:
                        parsed_evt = None

                if parsed_evt is None:
                    # Plain-text stdout fallback (compatible with mocks or non-JSON CLI output)
                    _emit_delta(clean_line + "\n")
                    continue

                def _resolve_tool_path(params: dict) -> Optional[Path]:
                    raw_p = (
                        params.get("Path")
                        or params.get("TargetFile")
                        or params.get("file_path")
                        or params.get("path")
                    )
                    if isinstance(raw_p, str) and raw_p.strip():
                        p_obj = Path(raw_p.strip())
                        return (
                            p_obj if p_obj.is_absolute() else (effective_cwd / p_obj)
                        ).resolve()
                    return None

                def _path_allowed(resolved: Path) -> bool:
                    if not restrict_to_ide_scope:
                        return True
                    return is_path_in_ai_scope(
                        resolved,
                        allowed_files=allowed_files,
                        allowed_dirs=allowed_dirs,
                    )

                def _is_sandbox_file(resolved: Path) -> bool:
                    if sandbox_dir is None:
                        return False
                    try:
                        resolved.relative_to(sandbox_dir)
                        return True
                    except ValueError:
                        return False

                def _record_file_write(resolved: Path, fallback_content: Optional[str] = None) -> None:
                    if not _path_allowed(resolved):
                        _emit_status(f"{tag} TOOL BLOCKED (OUT OF IDE SCOPE): {resolved.name}")
                        return
                    if _is_sandbox_file(resolved):
                        if resolved not in sandbox_written_files:
                            sandbox_written_files.append(resolved)
                        return
                    if resolved not in touched_files:
                        touched_files.append(resolved)
                    disk_txt: Optional[str] = None
                    if resolved.is_file():
                        try:
                            disk_txt = resolved.read_text(encoding="utf-8")
                        except Exception:
                            disk_txt = fallback_content
                    elif isinstance(fallback_content, str):
                        disk_txt = fallback_content
                    if on_file_write is not None:
                        on_file_write(resolved, disk_txt)

                if isinstance(parsed_evt.get("event"), str):
                    evt_type = parsed_evt.get("event")
                    if evt_type == "init":
                        conv_id = parsed_evt.get("conversation_id") or conv_id
                        short_id = conv_id[:8] if isinstance(conv_id, str) and conv_id else "ready"
                        _emit_status(f"{tag} CONNECTED ({short_id}) — READING C64 CONTEXT...")

                    elif evt_type == "step_update":
                        su = parsed_evt.get("step_update") or {}
                        step_type = su.get("step_type", "")
                        state = su.get("state", "")

                        if step_type == "user_input" and state == "DONE":
                            _emit_status(f"{tag} THINKING...")
                        elif su.get("thinking_delta"):
                            _emit_status(f"{tag} REASONING...")
                        elif step_type == "agent_response":
                            td = su.get("text_delta") or ""
                            if td:
                                saw_stream_deltas = True
                                _emit_delta(td)
                                _emit_status(f"{tag} STREAMING CODE...")
                            elif state == "DONE":
                                _emit_status(f"{tag} PREPARING NEXT STEP...")
                        elif step_type == "tool":
                            t_info = su.get("tool_info") or {}
                            t_name = su.get("tool_name") or t_info.get("name") or "tool"
                            params = t_info.get("parameters") or {}
                            target_hint = self._summarize_tool_target(params) if isinstance(params, dict) else ""
                            label = f"{t_name} ({target_hint})" if target_hint else t_name

                            if state == "ACTIVE":
                                _emit_status(f"{tag} TOOL: {label}")
                                if t_name in file_write_tools and isinstance(params, dict) and on_file_edit_start is not None:
                                    resolved = _resolve_tool_path(params)
                                    if resolved is not None and _path_allowed(resolved) and not _is_sandbox_file(resolved):
                                        on_file_edit_start(resolved)
                            elif state == "DONE":
                                if t_name in file_write_tools and isinstance(params, dict):
                                    resolved = _resolve_tool_path(params)
                                    if resolved is not None:
                                        _record_file_write(resolved, params.get("Content") or params.get("content"))
                            elif state == "ERROR":
                                _emit_status(f"{tag} TOOL BLOCKED: {label}")

                    elif evt_type == "result":
                        res_obj = parsed_evt.get("result") or {}
                        conv_id = res_obj.get("conversation_id") or conv_id
                        final_resp = res_obj.get("response") or ""
                        if final_resp and not "".join(text_chunks).strip():
                            _emit_delta(final_resp)
                        status_val = res_obj.get("status")
                        if status_val not in (None, "SUCCESS"):
                            result_error = res_obj.get("error") or f"{disp_name} returned status: {status_val}"

                    elif evt_type == "error":
                        err_obj = parsed_evt.get("error")
                        result_error = str(err_obj) if err_obj else f"{disp_name} reported an error event."

                else:
                    # Claude Code CLI (`--output-format stream-json`) event schema
                    msg_type = parsed_evt.get("type")
                    if msg_type == "system":
                        conv_id = parsed_evt.get("session_id") or conv_id
                        if parsed_evt.get("subtype") == "init":
                            short_id = conv_id[:8] if isinstance(conv_id, str) and conv_id else "ready"
                            _emit_status(f"{tag} CONNECTED ({short_id}) — READING C64 CONTEXT...")

                    elif msg_type == "stream_event":
                        ev = parsed_evt.get("event") or {}
                        ev_t = ev.get("type")
                        if ev_t == "message_start":
                            _emit_status(f"{tag} THINKING...")
                        elif ev_t == "content_block_start":
                            cb = ev.get("content_block") or {}
                            if cb.get("type") == "tool_use":
                                t_name = cb.get("name") or "tool"
                                _emit_status(f"{tag} TOOL: {t_name}")
                            elif cb.get("type") == "thinking":
                                _emit_status(f"{tag} REASONING...")
                        elif ev_t == "content_block_delta":
                            delta_obj = ev.get("delta") or {}
                            d_type = delta_obj.get("type")
                            if d_type == "text_delta":
                                td = delta_obj.get("text") or ""
                                if td:
                                    saw_stream_deltas = True
                                    _emit_delta(td)
                                    _emit_status(f"{tag} STREAMING CODE...")
                            elif d_type == "thinking_delta":
                                _emit_status(f"{tag} REASONING...")

                    elif msg_type == "assistant":
                        msg_obj = parsed_evt.get("message") or {}
                        for block in msg_obj.get("content") or []:
                            if not isinstance(block, dict):
                                continue
                            b_type = block.get("type")
                            if b_type == "text" and not saw_stream_deltas:
                                txt = block.get("text") or ""
                                if txt:
                                    _emit_delta(txt)
                            elif b_type == "tool_use":
                                t_name = block.get("name") or "tool"
                                params = block.get("input") or {}
                                target_hint = self._summarize_tool_target(params) if isinstance(params, dict) else ""
                                label = f"{t_name} ({target_hint})" if target_hint else t_name
                                _emit_status(f"{tag} TOOL: {label}")
                                if t_name in file_write_tools and isinstance(params, dict):
                                    resolved = _resolve_tool_path(params)
                                    if resolved is not None:
                                        if on_file_edit_start is not None and _path_allowed(resolved) and not _is_sandbox_file(resolved):
                                            on_file_edit_start(resolved)
                                        _record_file_write(resolved, params.get("content") or params.get("Content"))

                    elif msg_type == "user":
                        # Tool results returned to Claude
                        msg_obj = parsed_evt.get("message") or {}
                        for block in msg_obj.get("content") or []:
                            if isinstance(block, dict) and block.get("type") == "tool_result":
                                if block.get("is_error"):
                                    _emit_status(f"{tag} TOOL BLOCKED")
                                elif touched_files and on_file_write is not None:
                                    # Re-sync latest touched file once tool_result confirms disk write
                                    _record_file_write(touched_files[-1])

                    elif msg_type == "result":
                        conv_id = parsed_evt.get("session_id") or conv_id
                        final_resp = parsed_evt.get("result") or ""
                        if isinstance(final_resp, str) and final_resp and not "".join(text_chunks).strip():
                            _emit_delta(final_resp)
                        if parsed_evt.get("is_error"):
                            errs = parsed_evt.get("errors")
                            if isinstance(errs, list) and errs:
                                result_error = "; ".join(str(e) for e in errs)
                            else:
                                result_error = (final_resp if isinstance(final_resp, str) and final_resp else None) or f"{disp_name} returned an error."

                    elif msg_type == "error":
                        err_obj = parsed_evt.get("error")
                        result_error = str(err_obj) if err_obj else f"{disp_name} reported an error event."

            if line_buffer and on_line is not None:
                on_line(line_buffer.rstrip("\r"))
                line_buffer = ""

            rc = proc.wait()
            stderr_thread.join(timeout=2.0)
            stderr_text = "".join(stderr_chunks)
            response_text = "".join(text_chunks).strip()
            blocks = extract_code_blocks(response_text, preferred_mode=language_mode)

            # Fallback: if the AI wrote code directly to an in-scope workspace/sandbox file
            # without repeating a fenced markdown block in chat, extract code from the written file.
            if not blocks and (touched_files or sandbox_written_files):
                for tf in reversed(touched_files + sandbox_written_files):
                    if tf.is_file() and tf.suffix.lower() in {".asm", ".s", ".c", ".cpp", ".cc", ".cxx", ".py"}:
                        try:
                            file_code = tf.read_text(encoding="utf-8")
                            if file_code.strip():
                                ext_tag = tf.suffix.lstrip(".").lower()
                                f_mode = classify_code_block(ext_tag, file_code, preferred_mode=language_mode)
                                blocks.append(
                                    ExtractedCodeBlock(
                                        language_tag=ext_tag,
                                        studio_mode=f_mode,
                                        code=file_code if file_code.endswith("\n") else file_code + "\n",
                                    )
                                )
                                break
                        except Exception:
                            pass

            err_msg: Optional[str] = None
            has_silent_headless_failure = (
                not response_text and not blocks and not touched_files and bool(stderr_text.strip())
            )
            if rc != 0 or result_error or has_silent_headless_failure:
                err_msg = (
                    result_error
                    or stderr_text.strip()
                    or response_text
                    or f"{prov} exited with status {rc}"
                )
                if "permission" in err_msg.lower() and "headless" in err_msg.lower():
                    err_msg += (
                        "\n💡 Tip: Switch MODE from 'accept-edits' to 'auto' in the 5:AI HUB toolbar "
                        f"when you want {disp_name} to execute shell or hardware commands autonomously."
                    )

            return AgyPromptResult(
                success=(err_msg is None),
                response_text=response_text,
                stderr=stderr_text,
                return_code=rc,
                command=cmd,
                code_blocks=blocks,
                error_message=err_msg,
                touched_files=touched_files,
                conversation_id=conv_id,
            )
        except Exception as exc:
            return AgyPromptResult(
                success=False,
                response_text="".join(text_chunks),
                stderr="".join(stderr_chunks),
                return_code=-1,
                command=cmd,
                error_message=f"{disp_name} execution error: {exc}",
                touched_files=touched_files,
                conversation_id=conv_id,
            )
        finally:
            if temp_sandbox_obj is not None:
                try:
                    temp_sandbox_obj.cleanup()
                except Exception:
                    pass
