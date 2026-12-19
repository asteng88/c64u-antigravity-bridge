"""Unit tests for C64U Load Screen Studio, compositor, CIELAB Koala/Hi-Res quantizer, koala_tool upgrade & GUI."""
from __future__ import annotations

import importlib.util
import sys
import tkinter as tk
from pathlib import Path
from unittest import mock

import pytest
from PIL import Image

from c64u_studio.agy_cli import AgyCliConnector, AgyPromptResult
from c64u_studio.c64_studio import C64StudioApp
from c64u_studio.load_screen import (
    LoadScreenConfig,
    apply_crt_scanlines,
    build_retro_illustrator_prompt,
    composite_load_screen,
    convert_to_c64_load_screen,
    export_koala_scene_project,
    generate_ai_load_screen_artwork,
    generate_load_screen_asm,
    generate_procedural_retro_backdrop,
    render_clash_heatmap,
    render_commodore_logo_rgba,
)
from c64u_studio.load_screen_window import LoadScreenStudioWindow


@pytest.fixture(scope="module")
def tk_root():
    existing = getattr(tk, "_default_root", None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.withdraw()
                return existing
        except tk.TclError:
            pass
    root = tk.Tk()
    root.withdraw()
    return root


def test_commodore_logo_and_chrome_title_compositor() -> None:
    logo = render_commodore_logo_rgba(diameter=64, label="COMMODORE 64")
    assert logo.mode == "RGBA"
    assert logo.width > 64 and logo.height > 64
    px = list(logo.getdata())
    # Must contain both Commodore blue ring pixels and red lower-pennant pixels
    assert any(r < 100 and b > 150 and a > 200 for r, g, b, a in px)
    assert any(r > 170 and b < 90 and a > 200 for r, g, b, a in px)

    backdrop = generate_procedural_retro_backdrop("Synthwave Horizon", width=640, height=400)
    cfg = LoadScreenConfig(
        title_text="DODGEBALL '88",
        subtitle_text="PRESS FIRE TO PLAY",
        chrome_style="Classic 80s Chrome",
        commodore_logo="Top-Right",
        arcade_frame=True,
    )
    comp = composite_load_screen(backdrop, cfg)
    assert comp.size == (320, 200)
    assert comp.mode == "RGB"
    # Verify compositing actually drew distinct high-contrast title/logo pixels over raw backdrop
    raw_320 = backdrop.resize((320, 200))
    assert list(comp.getdata()) != list(raw_320.getdata())


@pytest.mark.parametrize("dither", ["bayer", "floyd", "atkinson", "none"])
def test_koala_and_hires_conversion_and_asm_generation(dither: str) -> None:
    src = generate_procedural_retro_backdrop("Deep Space Starfield", width=640, height=400)

    # 1. Koala Painter Multicolor (160x200 -> 10,003 bytes with $6000 header)
    koala_res = convert_to_c64_load_screen(
        src,
        LoadScreenConfig(mode="koala", dither=dither, title_text="STAR FIGHTER", commodore_logo="Top-Left"),
    )
    assert koala_res.mode == "koala"
    assert koala_res.width == 160 and koala_res.height == 200
    assert len(koala_res.bitmap) == 8000
    assert len(koala_res.screen_ram) == 1000
    assert len(koala_res.color_ram) == 1000
    assert len(koala_res.binary_data) == 10003
    assert koala_res.binary_data[:2] == b"\x00\x60"
    assert koala_res.preview_image is not None and koala_res.preview_image.size == (320, 200)

    asm_koala = generate_load_screen_asm(koala_res, title="STAR FIGHTER")
    assert "BasicUpstart2(start)" in asm_koala
    assert "lda #$18" in asm_koala
    assert "color_data:" in asm_koala

    # Clash heatmap & CRT scanlines helpers
    heat = render_clash_heatmap(koala_res)
    assert heat.size == (320, 200)
    crt = apply_crt_scanlines(koala_res.preview_image.resize((640, 400)))
    assert crt.size == (640, 400)

    # 2. Hi-Res Standard Bitmap (320x200 -> 9,002 bytes with $2000 header)
    if dither == "bayer":
        hires_res = convert_to_c64_load_screen(src, LoadScreenConfig(mode="hires", dither="bayer", title_text="HI-RES"))
        assert hires_res.mode == "hires"
        assert hires_res.width == 320 and hires_res.height == 200
        assert len(hires_res.bitmap) == 8000
        assert len(hires_res.screen_ram) == 1000
        assert len(hires_res.binary_data) == 9002
        assert hires_res.binary_data[:2] == b"\x00\x20"
        asm_hires = generate_load_screen_asm(hires_res, title="HI-RES")
        assert "lda #$08" in asm_hires
        assert "color_data:" not in asm_hires


def test_export_koala_scene_and_upgraded_koala_tool_render(tmp_path: Path) -> None:
    src = generate_procedural_retro_backdrop("Synthwave Horizon")
    cfg = LoadScreenConfig(mode="koala", dither="bayer", title_text="DODGEBALL '88", bg_color=0)
    res = convert_to_c64_load_screen(src, cfg)

    scene_py, bin_kla, art_png = export_koala_scene_project(
        res,
        tmp_path / "loading",
        stem="dodgeball_loading",
        source_image=src,
        config=cfg,
    )
    assert scene_py.is_file()
    assert bin_kla.is_file() and bin_kla.stat().st_size == 10003
    assert art_png.is_file()

    # Load tools/bitmap/koala_tool.py and re-render the exported scene via blit_image()
    koala_tool_path = Path(__file__).resolve().parent.parent / "tools" / "bitmap" / "koala_tool.py"
    spec = importlib.util.spec_from_file_location("koala_tool", koala_tool_path)
    assert spec and spec.loader
    kt = importlib.util.module_from_spec(spec)
    sys.modules["koala_tool"] = kt
    spec.loader.exec_module(kt)

    bin_kla.unlink()
    preview_out = tmp_path / "koala_preview.png"
    kt.render(scene_py, png=preview_out)
    assert bin_kla.is_file() and bin_kla.stat().st_size == 10003
    assert preview_out.is_file()


def test_agy_retro_arcade_illustrator_prompt_and_discovery(tmp_path: Path) -> None:
    out_png = tmp_path / "retro_arcade_artwork.png"
    prompt = build_retro_illustrator_prompt(
        "High-drama dodgeball near-miss action",
        style_name="1980s Arcade Box Art",
        output_png=out_png,
        leave_title_room=True,
        title_position="Top",
    )
    assert "image-generator" in prompt
    assert "Retro Arcade Illustrator" in prompt
    assert str(out_png) in prompt

    agy = AgyCliConnector(workspace_dir=tmp_path)

    def _fake_run_prompt(*_a, **_kw) -> AgyPromptResult:
        # Simulate image-generator writing a high-res artwork PNG
        Image.new("RGB", (512, 320), (40, 20, 120)).save(out_png)
        return AgyPromptResult(
            success=True,
            response_text=f"SAVED_IMAGE: {out_png}",
            stderr="",
            return_code=0,
            command=["agy"],
            touched_files=[out_png],
        )

    with mock.patch.object(agy, "run_prompt", side_effect=_fake_run_prompt):
        img, saved, msg = generate_ai_load_screen_artwork(
            agy,
            "High-drama dodgeball near-miss action",
            output_dir=tmp_path,
        )
    assert img is not None and img.size == (512, 320)
    assert saved == out_png
    assert "Retro Arcade Illustrator" in msg


def test_load_screen_studio_window_and_ide_integration(tk_root, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("C64U_STUDIO_SETTINGS", str(tmp_path / "settings.json"))
    app = C64StudioApp(root=tk_root, skip_boot=True, start_maximized=False)
    tk_root.update_idletasks()

    assert "btn-load-screen-studio" in app.menu_columns["gamedev"]
    app.action_open_load_screen_studio()
    ls_win = getattr(app, "_load_screen_studio_window", None)
    assert isinstance(ls_win, LoadScreenStudioWindow)
    assert ls_win.win is not None and ls_win.win.winfo_exists()
    assert ls_win._last_result is not None
    assert len(ls_win._last_result.binary_data) == 10003

    # Switch to Hi-Res mode and recompute
    ls_win.var_mode.set("hires")
    res_hr = ls_win.recompute_now()
    assert res_hr is not None and len(res_hr.binary_data) == 9002

    # Send generated viewer ASM directly to the C64U Studio Editor
    ls_win.action_send_asm_to_editor()
    asm_txt = app.asm_text.get("1.0", "end-1c")
    assert "BasicUpstart2(start)" in asm_txt
    assert "bitmap_data:" in asm_txt

    ls_win.win.destroy()
