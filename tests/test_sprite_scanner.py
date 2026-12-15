"""Tests for Game Sprite Auto-Finder and Round-Trip Code Re-Inserter."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path

from c64u_bridge.sprite import MultiPlatformSpriteFrame, SpriteAnimationProject
from c64u_bridge.sprite_scanner import (
    reinsert_sprite_group,
    scan_asm_sprites,
    scan_c_sprites,
    scan_game_sprites,
    scan_python_sprites,
)


def _make_demo_asm_with_animation() -> str:
    """Build a realistic C64 KickAssembler game file containing a 3-frame animation + code."""
    f0 = MultiPlatformSpriteFrame(platform="c64", mode="multicolor", width=24, height=21, name="hero_0", color_slots=[0, 2, 1, 7])
    f1 = f0.clone("hero_1")
    f2 = f0.clone("hero_2")
    f0.set_pixel(0, 0, 2)
    f1.set_pixel(4, 5, 3)
    f2.set_pixel(8, 10, 1)

    proj = SpriteAnimationProject(name="hero", platform="c64", mode="multicolor", frames=[f0, f1, f2])
    body = proj.export_code("c64_kickass")
    return (
        "BasicUpstart2(start)\n"
        "* = $0810\n"
        "start:\n"
        "    jsr setup_hero_colors\n"
        "    jmp *\n\n"
        + body
        + "\n// Trailing game logic must stay intact\n"
        "irq_handler:\n"
        "    inc $d020\n"
        "    rti\n"
    )


def test_scan_and_reinsert_asm_animation_preserves_surrounding_code():
    src = _make_demo_asm_with_animation()
    groups = scan_asm_sprites(src)
    assert len(groups) == 1
    grp = groups[0]
    assert grp.name == "hero"
    assert grp.frame_count == 3
    assert grp.mode == "multicolor"
    assert grp.frames[0].get_pixel(0, 0) == 2
    assert grp.frames[1].get_pixel(4, 5) == 3
    assert grp.frames[2].get_pixel(8, 10) == 1

    # Adjust pixel on frame 1 and append a 4th animation frame
    edited = [f.clone() for f in grp.frames]
    edited[1].set_pixel(0, 0, 1)
    f3 = edited[2].clone("hero_frame_3")
    f3.set_pixel(12, 12, 3)
    edited.append(f3)

    updated = reinsert_sprite_group(src, grp, edited)
    assert "BasicUpstart2(start)" in updated
    assert "irq_handler:" in updated

    # Re-scanning the updated ASM must recover all 4 frames with exact edited pixels!
    groups_after = scan_asm_sprites(updated)
    assert len(groups_after) == 1
    g2 = groups_after[0]
    assert g2.frame_count == 4
    assert g2.frames[1].get_pixel(0, 0) == 1
    assert g2.frames[3].get_pixel(12, 12) == 3


def test_scan_and_reinsert_real_tornado_sprite_bank_copy(tmp_path):
    """Test auto-finding and round-trip re-inserting on a real C64U Studio game (`tornado`)."""
    repo_root = Path(__file__).resolve().parents[1]
    tornado_dir = repo_root / "game_dev" / "tornado"
    assert (tornado_dir / "sprites" / "sprites.asm").is_file()

    groups = scan_game_sprites(project_dir=tornado_dir)
    names_and_counts = [(g.name, g.frame_count, g.mode) for g in groups]
    assert ("HELI", 16, "multicolor") in names_and_counts
    assert ("TORNADO", 4, "multicolor") in names_and_counts
    assert ("EXPLOSION", 6, "multicolor") in names_and_counts
    assert ("SHADOW", 8, "hires") in names_and_counts
    # Verify non-sprite tilemaps/charsets were NOT falsely picked up
    assert all(g.name not in ("iso_chr", "char_col", "map_tiles") for g in groups)

    # Copy Tornado sprites.asm to tmp_path and test editing + adding a frame to TORNADO
    orig_asm = (tornado_dir / "sprites" / "sprites.asm").read_text(encoding="utf-8")
    tmp_asm = tmp_path / "sprites.asm"
    tmp_asm.write_text(orig_asm, encoding="utf-8")

    bank_groups = scan_asm_sprites(orig_asm, source_kind="file", file_path=tmp_asm)
    tornado_grp = next(g for g in bank_groups if g.name == "TORNADO")
    assert tornado_grp.frame_count == 4

    edited_frames = [f.clone() for f in tornado_grp.frames]
    edited_frames[0].set_pixel(0, 0, 3)  # Top-left bright white highlight
    extra = edited_frames[-1].clone("TORNADO extra")
    extra.set_pixel(2, 1, 2)
    edited_frames.append(extra)  # 4 -> 5 frames!

    updated_asm = reinsert_sprite_group(orig_asm, tornado_grp, edited_frames)
    assert ".const SPR_COUNT = 46" in updated_asm
    assert ".const SPR_TORNADO = 24  // 5 frames" in updated_asm
    assert ".const SPR_CRATE = 29  // 2 frames" in updated_asm

    # Re-scan updated bank and confirm TORNADO now has 5 frames and CRATE shifted cleanly
    rescan = scan_asm_sprites(updated_asm, source_kind="file", file_path=tmp_asm)
    t_after = next(g for g in rescan if g.name == "TORNADO")
    c_after = next(g for g in rescan if g.name == "CRATE")
    assert t_after.frame_count == 5
    assert t_after.frames[0].get_pixel(0, 0) == 3
    assert t_after.frames[4].get_pixel(2, 1) == 2
    assert c_after.bank_start_index == 29
    assert c_after.frame_count == 2


def test_scan_and_reinsert_c_array_and_python_ascii_sprites():
    # 1. C / Oscar64 2-frame animation array
    c_src = (
        "align(64) const unsigned char ship_anim[2][64] = {\n"
        "    {" + ", ".join(["0x00"] * 64) + "},\n"
        "    {" + ", ".join(["0xff"] + ["0x00"] * 63) + "}\n"
        "};\n"
        "int main(void) { return 0; }\n"
    )
    c_groups = scan_c_sprites(c_src)
    assert len(c_groups) == 1
    cg = c_groups[0]
    assert cg.name == "ship_anim"
    assert cg.frame_count == 2
    edited_c = [f.clone() for f in cg.frames]
    edited_c[0].set_pixel(0, 0, 1)
    updated_c = reinsert_sprite_group(c_src, cg, edited_c)
    assert "int main(void)" in updated_c
    c_after = scan_c_sprites(updated_c)[0]
    assert c_after.frames[0].get_pixel(0, 0) == 1

    # 2. Python ASCII sprite list (21 rows x 12 multicolor cells)
    py_rows = ['    "............",'] * 21
    py_src = 'MC0, MC1 = 0, 1\nSHIP = [\n' + "\n".join(py_rows) + '\n]\n'
    py_groups = scan_python_sprites(py_src)
    assert len(py_groups) == 1
    pg = py_groups[0]
    assert pg.name == "SHIP"
    assert pg.mode == "multicolor"
    edited_py = [pg.frames[0].clone()]
    edited_py[0].set_pixel(0, 0, 1)  # K
    edited_py[0].set_pixel(2, 0, 2)  # F
    edited_py[0].set_pixel(4, 0, 3)  # G
    updated_py = reinsert_sprite_group(py_src, pg, edited_py)
    assert '"KFG........."' in updated_py


def test_studio_auto_find_load_adjust_and_reinsert_roundtrip(tmp_path):
    """End-to-end UI flow: Studio editor -> Find Game Sprites -> Load -> Edit -> Re-Insert into Code."""
    from c64u_bridge.c64_studio import C64StudioApp
    from c64u_bridge.sprite_studio_window import SpriteStudioWindow

    root = getattr(tk, "_default_root", None)
    if root is None:
        root = tk.Tk()
    root.withdraw()

    app = C64StudioApp(root=root, skip_boot=True, start_maximized=False)
    root.update_idletasks()

    # Load a multi-frame ASM game into Studio's active editor
    src = _make_demo_asm_with_animation()
    app.file_mode = "asm"
    app.asm_focus_mode = True
    app._set_asm_text(src)

    # Launch Find Game Sprites -> opens on 'game' tab and auto-discovers 'hero' (3 frames)
    app.action_find_game_sprites()
    root.update_idletasks()

    studio = app._sprite_studio_window
    assert isinstance(studio, SpriteStudioWindow)
    assert studio.active_right_tab == "game"
    assert len(studio.discovered_groups) == 1
    assert studio.discovered_groups[0].name == "hero"
    assert studio.discovered_groups[0].frame_count == 3

    # Load the 3-frame animation into Sprite Studio editor
    studio.load_discovered_group(studio.discovered_groups[0])
    root.update_idletasks()
    assert len(studio.project.frames) == 3
    assert studio.onion_skin_var.get() is True  # Auto-enabled for multi-frame animations
    assert studio.active_source_group is not None

    # Edit Frame 0 & Frame 1, then click Re-Insert into Code
    studio.project.frames[0].set_pixel(2, 0, 3)
    studio.project.frames[1].set_pixel(0, 0, 2)
    ok, msg = studio.action_reinsert_into_code()
    root.update_idletasks()
    assert ok, msg

    # Verify Studio's live ASM editor buffer received the exact edited sprites!
    updated_editor_code = app.asm_text.get("1.0", "end-1c")
    assert "BasicUpstart2(start)" in updated_editor_code
    assert "irq_handler:" in updated_editor_code
    rescan = scan_asm_sprites(updated_editor_code)
    assert rescan[0].frames[0].get_pixel(2, 0) == 3
    assert rescan[0].frames[1].get_pixel(0, 0) == 2

    # Edit a SECOND time and re-insert again to verify refreshed offsets work repeatedly
    studio.project.frames[2].set_pixel(0, 0, 1)
    ok2, msg2 = studio.action_reinsert_into_code()
    assert ok2, msg2
    rescan2 = scan_asm_sprites(app.asm_text.get("1.0", "end-1c"))
    assert rescan2[0].frames[2].get_pixel(0, 0) == 1

    studio.close()


def test_scan_and_reinsert_decompiled_dodgeball_88_asm():
    """Verify decompiled address-tagged `.byte ... // $XXXX` sprite discovery & mid-line token re-insertion."""
    repo_root = Path(__file__).resolve().parents[1]
    dodgeball_asm = repo_root / "game_dev" / "dodgeball_88" / "dodgeball_88.asm"
    if not dodgeball_asm.is_file():
        pytest.skip("dodgeball_88.asm not present")

    orig_text = dodgeball_asm.read_text(encoding="utf-8")
    groups = scan_asm_sprites(orig_text, source_kind="editor_buffer", file_path=dodgeball_asm)
    assert len(groups) >= 4
    assert all(g.format_kind == "asm_addr_dump" for g in groups)

    # All 47 real hardware sprites ($3000..$3BBF, ptrs $C0..$EE) found; zero charset/text false positives
    all_addrs = [sp.base_address for g in groups for sp in g.frame_spans]
    assert len(all_addrs) == 47
    assert all_addrs[0] == 0x3000
    assert all_addrs[-1] == 0x3B80
    assert all(0x3000 <= a <= 0x3B80 for a in all_addrs)

    # Authentic VIC-II multicolor hints extracted from multi-space decompiled setup code
    g0 = groups[0]
    assert g0.mode == "multicolor"
    assert g0.bg_color == 0
    assert g0.mc1 == 1
    assert g0.mc2 == 0
    assert g0.frame_spans[0].color not in (0, 1)

    # Edit frame 0 (starts mid-line at offset +8 of `// $2FF8`) and frame 1, then re-insert in memory
    edited = [f.clone() for f in g0.frames]
    edited[0].set_pixel(0, 0, 2)
    edited[0].set_pixel(2, 0, 1)
    edited[1].set_pixel(6, 4, 3)

    updated_text = reinsert_sprite_group(orig_text, g0, edited)
    # Exact character & line preservation — no address drift possible!
    assert len(updated_text) == len(orig_text)
    assert updated_text.count("\n") == orig_text.count("\n")
    assert "// $2FF8" in updated_text
    assert "// $3038" in updated_text

    # Re-scan confirms exact pixel edits persisted without disturbing any other sprite
    groups2 = scan_asm_sprites(updated_text, source_kind="editor_buffer", file_path=dodgeball_asm)
    assert sum(g.frame_count for g in groups2) == 47
    assert groups2[0].frames[0].get_pixel(0, 0) == 2
    assert groups2[0].frames[0].get_pixel(2, 0) == 1
    assert groups2[0].frames[1].get_pixel(6, 4) == 3


def test_studio_find_sprites_in_decompiled_dodgeball_editor():
    """End-to-end Studio flow with dodgeball_88.asm open in the editor."""
    from c64u_bridge.c64_studio import C64StudioApp

    repo_root = Path(__file__).resolve().parents[1]
    dodgeball_asm = repo_root / "game_dev" / "dodgeball_88" / "dodgeball_88.asm"
    if not dodgeball_asm.is_file():
        pytest.skip("dodgeball_88.asm not present")

    root = getattr(tk, "_default_root", None)
    if root is None:
        root = tk.Tk()
    root.withdraw()

    app = C64StudioApp(root=root, skip_boot=True, start_maximized=False)
    root.update_idletasks()

    orig_text = dodgeball_asm.read_text(encoding="utf-8")
    app.file_mode = "asm"
    app.asm_focus_mode = True
    app.loaded_file = None  # Keep unsaved in-memory buffer so test never touches disk file
    app._set_asm_text(orig_text)

    app.action_find_game_sprites()
    root.update_idletasks()

    studio = app._sprite_studio_window
    assert studio is not None
    assert len(studio.discovered_groups) >= 4
    assert sum(g.frame_count for g in studio.discovered_groups) == 47

    # Load first animation group, edit pixel, re-insert into live Studio editor
    studio.load_discovered_group(studio.discovered_groups[0])
    root.update_idletasks()
    assert studio.active_source_group is not None
    studio.project.frames[0].set_pixel(0, 0, 3)

    ok, msg = studio.action_reinsert_into_code()
    root.update_idletasks()
    assert ok, msg
    assert studio.active_source_group is not None

    new_buf = app.asm_text.get("1.0", "end-1c")
    assert len(new_buf) == len(orig_text)
    rescan = scan_asm_sprites(new_buf)
    assert rescan[0].frames[0].get_pixel(0, 0) == 3

    studio.close()
