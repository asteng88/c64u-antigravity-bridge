import io
import json
import tkinter as tk
from PIL import Image, ImageDraw
import pytest

from c64u_bridge.sprite import (
    PLATFORM_SPECS,
    MultiPlatformSpriteFrame,
    PlatformType,
    SpriteAnimationProject,
    get_platform_palette,
)
from c64u_bridge.sprite_import import (
    detect_and_strip_background,
    import_image_to_frames,
    quantize_to_platform,
    slice_sprite_sheet,
    smart_grid_downsample,
)
from c64u_bridge.sprite_animator import (
    generate_ai_animation_frames,
    generate_motion_cycle,
    tween_keyframes,
)
from c64u_bridge.sprite_studio_window import SpriteStudioWindow


# =============================================================================
# 1. C64 Palette & Hardware Byte / Assembly Encoders
# =============================================================================

def test_platform_palettes():
    assert list(PLATFORM_SPECS.keys()) == ["c64"]
    assert [p.value for p in PlatformType] == ["c64"]
    assert len(get_platform_palette(PlatformType.C64)) == 16


def test_c64_overlay_and_metasprite_bytes_and_asm():
    # Overlay mode: 24x21 = 128 bytes (64B Multicolor block + 64B Hires outline block)
    f_ov = MultiPlatformSpriteFrame(platform="c64", mode="overlay", width=24, height=21)
    f_ov.set_pixel(0, 0, 2)  # Multicolor slot 2
    f_ov.set_pixel(4, 0, 4)  # Hires overlay outline pixel
    raw_ov = f_ov.to_c64_bytes()
    assert len(raw_ov) == 128
    assert (raw_ov[0] >> 6) & 0x03 == 2
    assert (raw_ov[64] & (1 << 3)) != 0

    # 2x2 Meta-Sprite (48x42) = 256 bytes (4 x 64B hardware sprites)
    f_meta = MultiPlatformSpriteFrame(platform="c64", mode="multicolor", width=48, height=42)
    f_meta.set_pixel(30, 25, 3)
    raw_meta = f_meta.to_c64_bytes()
    assert len(raw_meta) == 256

    proj = SpriteAnimationProject(name="hero_spr", platform="c64", mode="overlay", width=24, height=21, frames=[f_ov])
    asm = proj.export_code("c64_kickass")
    assert "hero_spr_frame_0_b0:" in asm
    assert "hero_spr_frame_0_b1:" in asm
    assert "sta $d028" in asm

    py_bank = proj.export_code("c64_python_bank")
    assert "GROUPS =" in py_bank

    run_asm = proj.export_code("c64_runnable_prg_asm")
    assert "BasicUpstart2(start)" in run_asm


# =============================================================================
# 2. AI Sprite De-Fading, Sheet Slicer & Perceptual CIELAB Quantization
# =============================================================================

def test_ai_sprite_defading_and_cielab_quantizer():
    # Create a synthetic 96x84 image simulating an AI-generated sprite with:
    # - A solid dark navy background (#080A14)
    # - A faded anti-aliased halo ring around the sprite
    # - A bright red and yellow interior body
    img = Image.new("RGBA", (96, 84), (8, 10, 20, 255))
    draw = ImageDraw.Draw(img)
    # Faded outer halo ring
    draw.rectangle([18, 14, 78, 70], fill=(45, 20, 30, 255))
    # Crisp red main body
    draw.rectangle([22, 18, 74, 66], fill=(220, 20, 20, 255))
    # Yellow cockpit highlight
    draw.rectangle([36, 26, 60, 44], fill=(245, 240, 80, 255))

    cleaned = detect_and_strip_background(img, bg_tolerance=38.0, alpha_cutoff=128, defade_strength=0.75, auto_crop=False)
    px = cleaned.load()
    # Corners must be stripped to full transparency (alpha == 0)
    assert px[0, 0][3] == 0
    assert px[95, 83][3] == 0
    # Center must remain opaque
    assert px[48, 40][3] == 255

    # Downsample and quantize to C64 Multicolor (max 3 opaque colors + transparent)
    grid_rgb = smart_grid_downsample(cleaned, target_w=24, target_h=21, step_x=2, sample_mode="dominant")
    c64_frame = quantize_to_platform(grid_rgb, platform="c64", mode="multicolor")
    used_slots = {v for row in c64_frame.grid for v in row}
    assert 0 in used_slots
    assert all(0 <= v <= 3 for v in used_slots)
    # Verify double-wide pixel alignment on every row
    for y in range(21):
        for x in range(0, 24, 2):
            assert c64_frame.grid[y][x] == c64_frame.grid[y][x + 1]


def test_sprite_sheet_slicer_grid_and_islands():
    # Create a 3-frame horizontal sprite sheet (72x24)
    sheet = Image.new("RGBA", (72, 24), (0, 0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    draw.rectangle([4, 4, 18, 18], fill=(255, 0, 0, 255))
    draw.rectangle([28, 4, 42, 18], fill=(0, 255, 0, 255))
    draw.rectangle([52, 4, 66, 18], fill=(0, 128, 255, 255))

    grid_slices = slice_sprite_sheet(sheet, rows=1, cols=3, auto_detect_islands=False)
    assert len(grid_slices) == 3

    island_slices = slice_sprite_sheet(sheet, auto_detect_islands=True)
    assert len(island_slices) == 3


# =============================================================================
# 3. Smooth Animation Generation (Keyframe Tweening & Motion Presets)
# =============================================================================

def test_keyframe_tweening_and_motion_presets():
    fa = MultiPlatformSpriteFrame(platform="c64", mode="multicolor", width=24, height=21)
    fb = MultiPlatformSpriteFrame(platform="c64", mode="multicolor", width=24, height=21)
    for y in range(6, 14):
        for x in range(2, 10, 2):
            fa.set_pixel(x, y, 2)
        for x in range(12, 20, 2):
            fb.set_pixel(x, y, 2)

    tweens = tween_keyframes(fa, fb, num_inbetweens=3)
    assert len(tweens) == 3
    # Centroid X should progress monotonically from fa toward fb
    def mean_x(f):
        xs = [x for y in range(f.height) for x in range(f.width) if f.grid[y][x] > 0]
        return sum(xs) / len(xs)

    c0 = mean_x(fa)
    c1 = mean_x(tweens[0])
    c2 = mean_x(tweens[1])
    c3 = mean_x(tweens[2])
    c4 = mean_x(fb)
    assert c0 < c1 <= c2 <= c3 < c4

    for preset in ("walk_cycle", "hover_bob", "rotate_bank", "pulse_breathe", "explode_dissolve"):
        seq = generate_motion_cycle(fa, preset=preset, num_frames=4, intensity=1.0)
        assert len(seq) == 4
        assert any(seq[0].grid != seq[i].grid for i in range(1, 4))

    # Test AI fallback generator (works offline without GEMINI_API_KEY)
    ai_frames, note = generate_ai_animation_frames(fa, prompt="smooth walk cycle", num_frames=4)
    assert len(ai_frames) == 4
    assert len(note) > 0


# =============================================================================
# 4. Native Python C64 Sprite Studio Window (Commodore Logo, Tidy-Up, Animate & Export)
# =============================================================================

def test_native_python_sprite_studio_window_full_workflow(tmp_path):
    """Verify native Python C64 SpriteStudioWindow starts with Commodore Logo and runs full workflow."""
    from c64u_bridge.c64_studio import C64StudioApp

    root = getattr(tk, "_default_root", None)
    if root is None:
        root = tk.Tk()
    root.withdraw()

    app = C64StudioApp(root=root, skip_boot=True, start_maximized=False)
    root.update_idletasks()

    # Open native Python Sprite Studio from C64U Studio
    app.action_open_sprite_studio()
    root.update_idletasks()
    studio = app._sprite_studio_window
    assert isinstance(studio, SpriteStudioWindow)
    assert studio.win is not None and studio.win.winfo_exists()
    assert studio.project.platform == "c64"
    assert studio.project.name == "c64_logo"
    assert studio.preset_var.get() == "Commodore Logo"
    assert not hasattr(studio, "platform_combo")

    # 1. Drawing tools, transforms, and Undo/Redo
    studio.action_clear_frame()
    studio.current_frame.draw_rect(2, 2, 10, 10, 2, filled=True)
    studio.push_undo_state()
    studio.action_flip_h()
    studio.action_rotate_90()
    studio.undo()
    assert studio.current_frame.width == 24

    # 2. Import a PNG sprite image with AI de-fade tidy-up into C64 Multicolor
    img = Image.new("RGBA", (24, 21), (0, 0, 0, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse([4, 3, 20, 17], fill=(255, 255, 0, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    imported_count = studio.import_image_bytes(buf.getvalue(), source_label="test_ship.png")
    assert imported_count == 1

    # 3. Generate smooth motion cycle + insert keyframe tweens
    studio.motion_preset_var.set("hover_bob")
    studio.motion_frames_var.set("4")
    studio.action_generate_motion_cycle()
    assert len(studio.project.frames) == 4

    studio.tween_count_var.set("2")
    studio.action_tween_next_frame()
    assert len(studio.project.frames) == 6

    # 4. Export KickAssembler, PNG sheet, Animated GIF & send directly into C64U Studio editor
    code = studio.project.export_code("c64_kickass")
    assert ".align $40" in code
    assert len(studio.project.to_png_sheet_bytes(scale=2)) > 20
    assert len(studio.project.to_animated_gif_bytes(scale=3)) > 20

    studio.action_send_to_studio_editor()
    root.update_idletasks()
    assert "setup_c64_logo_colors:" in app.asm_text.get("1.0", "end-1c")

    # 5. Verify legacy HTML/JS files are deleted
    from pathlib import Path
    pkg_dir = Path(__file__).resolve().parents[1] / "src" / "c64u_bridge"
    assert not (pkg_dir / "web" / "sprite_studio.html").exists()
    assert not (pkg_dir / "sprite_server.py").exists()

    studio.close()


def test_agy_engine_sprite_generation_and_animation_workflow(tmp_path):
    """Verify Sprite Studio uses C64U Studio's AGY engine (not GEMINI_API_KEY) for sprite & animation generation."""
    from types import SimpleNamespace
    from c64u_bridge.c64_studio import C64StudioApp
    from c64u_bridge.sprite_animator import build_agy_sprite_prompt, parse_agy_sprite_response

    # Build a realistic 3-frame JSON sprite sheet response from AGY
    row_ship_0 = ["............"] * 7 + ["....2222....", "...223322...", "..12222221..", "...222222...", "....1..1...."] + ["............"] * 9
    row_ship_1 = ["............"] * 7 + ["....2222....", "...223322...", "..32222223..", "...222222...", "....3..3...."] + ["............"] * 9
    row_ship_2 = ["............"] * 8 + ["....2222....", "...223322...", "..12222221..", "...222222...", "....1..1...."] + ["............"] * 8
    agy_json = json.dumps({
        "name": "starfighter",
        "color_slots": [0, 2, 14, 7],
        "frames": [
            {"name": "ship_0", "rows": row_ship_0},
            {"name": "ship_1", "rows": row_ship_1},
            {"name": "ship_2", "rows": row_ship_2},
        ],
    })
    fenced_resp = f"Here is your C64 multicolor starfighter:\n```json\n{agy_json}\n```\n"

    calls = []

    class _FakeAgy:
        provider = "agy"
        model = "gemini-4-neon-high"
        effort = "high"

        def find_binary(self, provider=None):
            return tmp_path / "agy.exe"

        def run_prompt(self, prompt, **kwargs):
            calls.append((prompt, kwargs))
            return SimpleNamespace(
                success=True,
                response_text=fenced_resp,
                touched_files=[],
                error_message="",
                stderr="",
            )

    base = MultiPlatformSpriteFrame(platform="c64", mode="multicolor", width=24, height=21)
    p_txt = build_agy_sprite_prompt(base, "arcade starfighter", num_frames=3, from_scratch=True)
    assert "12 characters per row" in p_txt
    assert "EXACTLY 21 rows" in p_txt

    # 1. Direct engine test with AGY connector
    frames, note = generate_ai_animation_frames(
        base,
        prompt="arcade starfighter",
        num_frames=3,
        agy=_FakeAgy(),
        from_scratch=True,
    )
    assert len(frames) == 3
    assert "Antigravity (AGY)" in note
    assert "GEMINI_API_KEY" not in note
    assert frames[0].color_slots[:4] == [0, 2, 14, 7]
    assert frames[0].get_pixel(8, 7) == 2
    assert calls[0][1]["raw_prompt"] is True

    # 2. Also verify PNG image file produced by AGY is auto-imported & C64-quantized
    png_path = tmp_path / "agy_sheet.png"
    sheet_im = Image.new("RGBA", (48, 21), (0, 0, 0, 255))
    draw = ImageDraw.Draw(sheet_im)
    draw.rectangle([4, 4, 18, 16], fill=(255, 0, 0, 255))
    draw.rectangle([28, 4, 42, 16], fill=(255, 255, 0, 255))
    sheet_im.save(png_path, format="PNG")
    img_frames, img_name = parse_agy_sprite_response(
        "Saved sprite sheet.",
        base,
        touched_files=[png_path],
        expected_frames=2,
        from_scratch=True,
    )
    assert len(img_frames) == 2
    assert img_name == "agy_sheet"

    # 3. End-to-end Sprite Studio UI integration with C64StudioApp.agy
    root = getattr(tk, "_default_root", None)
    if root is None:
        root = tk.Tk()
    root.withdraw()

    app = C64StudioApp(root=root, skip_boot=True, start_maximized=False)
    app.agy = _FakeAgy()
    if hasattr(app, "agy_model_var"):
        app.agy_model_var.set("gemini-4-neon-high")
    if hasattr(app, "agy_effort_var"):
        app.agy_effort_var.set("high")
    root.update_idletasks()

    app.action_open_sprite_studio()
    root.update_idletasks()
    studio = app._sprite_studio_window
    studio.ai_prompt_var.set("retro arcade starfighter")
    studio.motion_frames_var.set("3")
    studio.action_generate_ai_sprite()
    root.update_idletasks()

    assert len(studio.project.frames) == 3
    assert studio.project.name == "starfighter"
    assert studio.project.frames[0].color_slots[:4] == [0, 2, 14, 7]
    assert "Antigravity (AGY)" in studio.anim_status_lbl.cget("text")
    assert "GEMINI_API_KEY" not in studio.anim_status_lbl.cget("text")
    studio.close()
