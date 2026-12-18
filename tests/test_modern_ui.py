"""
Tests for the ModernTtk UI rewrite, Modern Mode default, Settings modal,
and live Modern <-> Retro mode switching in C64U Studio.
"""

from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path

import pytest

from c64u_studio.c64_studio import C64StudioApp
from c64u_studio.modern_ui import (
    HAS_MODERNTTK,
    StudioBadge,
    StudioButton,
    StudioCheckbox,
    StudioCombobox,
    StudioEntry,
    StudioMenuButton,
    StudioScrollbar,
    StudioSearchBar,
    StudioSegmentedButton,
    StudioSettingsModal,
    StudioSwitch,
    UI_MODE_MODERN,
    UI_MODE_RETRO,
    mtk,
)


@pytest.fixture(scope="module")
def modern_root():
    existing = getattr(tk, "_default_root", None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.withdraw()
                return existing
        except tk.TclError:
            pass
    r = tk.Tk()
    r.withdraw()
    return r


@pytest.fixture
def isolated_settings(tmp_path, monkeypatch):
    cfg = tmp_path / "studio_settings.json"
    monkeypatch.setenv("C64U_STUDIO_SETTINGS", str(cfg))
    return cfg


@pytest.mark.skipif(not HAS_MODERNTTK, reason="ModernTtk must be installed")
def test_modern_mode_is_default_and_uses_modernttk_components(modern_root, isolated_settings):
    root = modern_root
    app = C64StudioApp(root=root, skip_boot=True, start_maximized=False)
    root.update_idletasks()

    # Default UI mode is Modern View
    assert app.ui_mode == UI_MODE_MODERN
    assert app.is_modern_ui() is True
    assert app.border_canvas is None

    # Modern Floating Menu Bar (File, Build, C64U, Games, Help) + Command Palette + Collapsible Sidebar
    assert set(app._modern_menus.keys()) == {"file", "build", "device", "gamedev", "help"}
    for hdr_id, expected_label in (
        ("menu-btn-file", "File"),
        ("menu-btn-build", "Build"),
        ("menu-btn-device", "C64U"),
        ("menu-btn-gamedev", "Games"),
        ("menu-btn-help", "Help"),
    ):
        assert isinstance(app.col_headers[hdr_id], StudioMenuButton)
        assert app.col_headers[hdr_id].cget("text") == expected_label
        assert isinstance(app.col_headers[hdr_id].cget("menu"), mtk.Menu)

    assert isinstance(app._modern_sidebar, mtk.Sidebar)
    assert app._modern_sidebar.get() == "tab-asm"
    app._modern_sidebar.select("tab-hw", notify=True)
    assert app._active_tab == "tab-hw"
    app.switch_tab("tab-asm")
    assert app._modern_sidebar.get() == "tab-asm"

    assert isinstance(app._modern_command_palette, mtk.CommandPalette)
    assert len(app._modern_command_palette._commands) >= 40
    assert isinstance(app._modern_editor_menu, mtk.Menu)

    # Notebook content stack (top pill tab bar hidden in Modern Mode; sidebar handles workspace nav)
    assert isinstance(app._modern_notebook, mtk.Notebook)
    assert app._modern_notebook._tab_bar.winfo_manager() == ""
    assert len(app.tab_buttons) == 6

    # Pill SegmentedButton Switchers (Language + AI Execution Mode defaulting to 'auto')
    assert isinstance(app._modern_lang_seg, StudioSegmentedButton)
    assert app._modern_lang_seg._pill is True
    assert isinstance(app._modern_agy_mode_seg, StudioSegmentedButton)
    assert app._modern_agy_mode_seg.get() == "auto"
    assert app.agy_mode_var.get() == "auto"

    # Animated Switches & Checkboxes
    assert isinstance(app._modern_asm_switch, StudioSwitch)
    assert isinstance(app._modern_labels_switch, StudioSwitch)
    assert isinstance(app.agy_chk_watch, StudioSwitch)
    assert isinstance(app.agy_chk_ctx, StudioCheckbox)
    assert isinstance(app.agy_chk_cont, StudioCheckbox)
    assert isinstance(app.agy_chk_apply, StudioCheckbox)

    # Modern Comboboxes, SearchBars, Entries, Pill Buttons, Cards, Badges, Scrollbars, StatusBar
    assert isinstance(app.agy_provider_menu, StudioCombobox)
    assert isinstance(app.agy_model_menu, StudioCombobox)
    assert isinstance(app.agy_effort_menu, StudioCombobox)
    assert isinstance(app.py_find_entry, StudioSearchBar)
    assert isinstance(app.find_entry, StudioSearchBar)
    assert isinstance(app.sym_filter_entry, StudioSearchBar)
    assert isinstance(app.agy_prompt_entry, StudioEntry)
    assert isinstance(app.inp_addr_entry, StudioEntry)
    assert isinstance(app.btn_quick_run, StudioButton)
    assert isinstance(app.btn_build_format, StudioButton)
    assert isinstance(app.btn_settings, StudioButton)
    assert isinstance(app.hw_card_actions, mtk.Card)
    assert isinstance(app.agy_top_bar, mtk.Card)
    assert isinstance(app.mode_badge_lbl, StudioBadge)
    assert isinstance(app.py_scroll, StudioScrollbar)
    assert isinstance(app._modern_status_bar, mtk.StatusBar)


@pytest.mark.skipif(not HAS_MODERNTTK, reason="ModernTtk must be installed")
def test_settings_modal_switches_between_modern_and_retro_preserving_buffers(modern_root, isolated_settings, tmp_path):
    root = modern_root
    app = C64StudioApp(root=root, skip_boot=True, start_maximized=False)
    root.update_idletasks()

    # Load a file, edit unsaved text, and write a log entry before switching
    sample_asm = tmp_path / "demo.asm"
    sample_asm.write_text("start:\n  lda #$01\n  sta $d020\n  rts\n", encoding="utf-8")
    app.load_project_file(sample_asm)
    app.asm_text.insert(tk.END, "// unsaved modern edit\n")
    app._on_asm_changed()
    app._write_log("KEEP THIS LOG LINE")
    app.switch_tab("tab-asm")

    # Open Settings modal and switch to Retro Mode
    app.action_open_settings()
    root.update_idletasks()
    modal = app._last_settings_modal
    assert isinstance(modal, StudioSettingsModal)
    assert modal.dlg is not None and modal.dlg.winfo_exists()
    assert isinstance(modal.mode_switcher, StudioSegmentedButton)
    assert isinstance(modal.dark_light_switch, StudioSwitch)
    assert isinstance(modal.chk_auto_apply, StudioCheckbox)

    modal.mode_switcher.set("Retro", notify=True)
    modal.apply_btn.invoke()
    root.update_idletasks()

    # Now in classic Retro Mode with authentic VIC-II border canvas + preserved state!
    assert app.ui_mode == UI_MODE_RETRO
    assert app.is_modern_ui() is False
    assert app.border_canvas is not None
    assert app.deck_canvas is not None
    assert "// unsaved modern edit" in app.asm_text.get("1.0", "end-1c")
    assert "KEEP THIS LOG LINE" in app.log_text.get("1.0", "end-1c")

    # Persisted to studio_settings.json
    saved = json.loads(isolated_settings.read_text(encoding="utf-8"))
    assert saved["ui_mode"] == UI_MODE_RETRO

    # Switch Modern theme & switch back to Modern Mode live via Settings
    app.action_open_settings()
    root.update_idletasks()
    modal2 = app._last_settings_modal
    assert modal2 is not None
    modal2.theme_combo.set("dracula", notify=True)
    modal2.mode_switcher.set("Modern", notify=True)
    modal2.apply_btn.invoke()
    root.update_idletasks()

    assert app.ui_mode == UI_MODE_MODERN
    assert app.is_modern_ui() is True
    assert app.modern_theme == "dracula"
    assert "// unsaved modern edit" in app.asm_text.get("1.0", "end-1c")
    assert "KEEP THIS LOG LINE" in app.log_text.get("1.0", "end-1c")

    saved2 = json.loads(isolated_settings.read_text(encoding="utf-8"))
    assert saved2["ui_mode"] == UI_MODE_MODERN
    assert saved2["modern_theme"] == "dracula"

    # Switching to light theme updates editor background cleanly
    app.set_modern_theme("fluent_light", persist=False)
    assert app._modern_palette is not None
    assert app._modern_palette["is_dark"] is False


@pytest.mark.skipif(not HAS_MODERNTTK, reason="ModernTtk must be installed")
def test_ai_streaming_causes_zero_layout_width_jitter_or_tab_flicker(modern_root, isolated_settings, tmp_path):
    """Ensure rapid AI code streaming never jitters badge/button widths, recreates file tabs, or jumps labels."""
    from c64u_studio.agy_cli import ExtractedCodeBlock

    root = modern_root
    app = C64StudioApp(root=root, skip_boot=True, start_maximized=False)
    root.update_idletasks()

    sample = tmp_path / "dodgeball.asm"
    base_lines = [f"lbl_{i}:\n  lda #$0{i % 10}\n  sta $d020" for i in range(60)]
    base_code = "\n".join(base_lines) + "\n"
    sample.write_text(base_code, encoding="utf-8")
    app.load_project_file(sample)
    app.switch_tab("tab-asm")
    root.update_idletasks()

    # Record initial widget widths & file-tab button identity
    init_cursor_w = int(app.asm_cursor_lbl["width"])
    init_busy_w = int(app._modern_busy_badge["width"])
    init_live_w = int(app.agy_live_lbl["width"])
    init_send_w = int(app.btn_agy_send["width"])
    tab_id = app.active_file_tab_id
    assert tab_id is not None

    # Simulate streaming chunks + timer ticks (174s -> 181s)
    streamed = base_code
    app._preview_streaming_code_block(ExtractedCodeBlock(language_tag="asm", studio_mode="asm", code=streamed), tab_id)
    tab_btn_obj = app.file_tab_buttons[tab_id]

    for sec in range(174, 182):
        streamed += f"lbl_stream_{sec}:\n  inx\n  bne lbl_stream_{sec}\n"
        app._preview_streaming_code_block(ExtractedCodeBlock(language_tag="asm", studio_mode="asm", code=streamed), tab_id)
        app._busy_phase = f"AGY STREAMING CODE... [{sec}S]"
        app._draw_bottom_deck()
        app.btn_agy_send.configure(text=f"... STREAMING ({sec}s)")
        app._set_agy_live_banner(True, f"▶ AGY STREAMING CODE... [{sec}s] — Live-editing ASM editor")
        root.update_idletasks()

        assert int(app.asm_cursor_lbl["width"]) == init_cursor_w
        assert int(app._modern_busy_badge["width"]) == init_busy_w
        assert int(app.agy_live_lbl["width"]) == init_live_w
        assert int(app.btn_agy_send["width"]) == init_send_w
        # Same file tab button instance reused — never destroyed/recreated on every chunk
        assert app.file_tab_buttons[tab_id] is tab_btn_obj

    # All streamed labels were appended cleanly into the 6502 label sidebar
    assert app.label_listbox.size() == 60 + 8


@pytest.mark.skipif(not HAS_MODERNTTK, reason="ModernTtk must be installed")
def test_ai_effort_strictly_matches_model_effort_tier(modern_root, isolated_settings):
    """Cannot have High in Model and Medium in Effort; effort auto-syncs and switches sibling variants."""
    from c64u_studio.agy_cli import infer_effort_from_model

    assert infer_effort_from_model("gemini-4-neon-high") == "high"
    assert infer_effort_from_model("gemini-4-neon-medium") == "medium"
    assert infer_effort_from_model("", "Default CLI Model") is None
    assert infer_effort_from_model("sonnet", "Claude Sonnet (Latest)") is None

    # Pre-seed a mismatched studio_settings.json (High model + Medium effort) -> startup auto-corrects!
    isolated_settings.write_text(
        json.dumps({"agy_model": "gemini-4-neon-high", "agy_effort": "medium"}),
        encoding="utf-8",
    )
    app = C64StudioApp(root=modern_root, skip_boot=True, start_maximized=False)
    modern_root.update_idletasks()
    assert app.agy_model_var.get() == "gemini-4-neon-high"
    assert app.agy_effort_var.get() == "high"

    # Changing effort to 'medium' switches sibling model from gemini-4-neon-high -> gemini-4-neon-medium!
    app.agy_effort_var.set("medium")
    modern_root.update_idletasks()
    assert app.agy_model_var.get() == "gemini-4-neon-medium"
    assert app.agy_effort_var.get() == "medium"

    # Picking a High-only model locks effort to 'high' (rejects 'medium')
    app.agy_model_var.set("claude-opus-5-5-high")
    modern_root.update_idletasks()
    assert app.agy_effort_var.get() == "high"
    assert app.agy_effort_menu.cget("state") == "disabled"
    app.agy_effort_var.set("low")
    modern_root.update_idletasks()
    assert app.agy_effort_var.get() == "high"

    # Picking Default CLI Model unlocks all effort levels
    app.agy_model_var.set("")
    modern_root.update_idletasks()
    assert app.agy_effort_menu.cget("state") == "readonly"
    app.agy_effort_var.set("xhigh")
    modern_root.update_idletasks()
    assert app.agy_effort_var.get() == "xhigh"


@pytest.mark.skipif(not HAS_MODERNTTK, reason="ModernTtk must be installed")
def test_popups_follow_selected_style_while_splash_stays_retro(modern_root, isolated_settings, tmp_path):
    """All popup modals follow Modern or Retro C64 style; Startup Splash always remains Retro."""
    from c64u_studio.agy_cli import AgyStatus
    from c64u_studio.c64_studio import (
        THEMES,
        AgySetupModal,
        BuildOutputModal,
        CompileErrorFixModal,
        CopyrightCautionModal,
        EditorTabState,
        GameAssetGenModal,
        NewFileModal,
        OpenFileModal,
        UnsavedChangesModal,
    )
    from c64u_studio.modern_ui import PromptInputModal, StudioRadioButton, mtk

    app = C64StudioApp(root=modern_root, skip_boot=True, start_maximized=False)
    modern_root.update_idletasks()

    # --- 1. Splash screen displays the 8x high-res app icon (2s hold) and shrinks into top-left ---
    assert app.is_modern_ui()
    retro_t = THEMES[app.current_theme]
    app._show_splash_screen()
    modern_root.update_idletasks()
    assert app._splash_win is not None and app._splash_win.winfo_exists()
    assert app._splash_icon_lbl is not None and app._splash_icon_lbl.winfo_exists()
    assert app._splash_start_size == app._app_icon_normal_size * 8
    assert app._splash_hold_ms == 2000
    app._close_splash_screen()
    assert str(app.c64_logo_lbl.cget("image")) == str(app._app_icon_badge_img)

    def _verify_all_popups(expect_modern: bool) -> None:
        expected_bg = mtk.ThemeManager.instance().palette.bg.lower() if expect_modern else str(retro_t["paper"]).lower()
        expected_border = 0 if expect_modern else 6
        btn_cls = StudioButton if expect_modern else tk.Button

        # CopyrightCautionModal
        m_copy = CopyrightCautionModal("DEMO.D64")
        d = m_copy.show_tk(app, lambda _ok: None)
        assert int(d.cget("highlightthickness")) == expected_border
        assert d.cget("bg").lower() == expected_bg
        assert isinstance(m_copy.proceed_btn, btn_cls)
        d.destroy()

        # NewFileModal
        m_new = NewFileModal()
        d = m_new.show_tk(app, lambda _choice: None)
        assert int(d.cget("highlightthickness")) == expected_border
        assert isinstance(m_new.btn_asm, btn_cls)
        d.destroy()

        # CompileErrorFixModal
        m_err = CompileErrorFixModal("6502 ASM COMPILE", "Error at line 1", "asm")
        d = m_err.show_tk(app)
        assert int(d.cget("highlightthickness")) == expected_border
        assert isinstance(m_err.autofix_btn, btn_cls)
        d.destroy()

        # GameAssetGenModal
        m_gen = GameAssetGenModal()
        d = m_gen.show_tk(app)
        assert int(d.cget("highlightthickness")) == expected_border
        assert isinstance(m_gen.generate_btn, btn_cls)
        d.destroy()

        # BuildOutputModal
        m_bld = BuildOutputModal("prg")
        d = m_bld.show_tk(app)
        assert int(d.cget("highlightthickness")) == expected_border
        assert isinstance(m_bld.build_now_btn, btn_cls)
        d.destroy()

        # UnsavedChangesModal
        dirty = [EditorTabState(tab_id="t1", title_hint="hero.asm", needs_disk_save=True)]
        m_uns = UnsavedChangesModal(dirty, mode="compile")
        d = m_uns.show_tk(app, lambda _c: None)
        assert int(d.cget("highlightthickness")) == expected_border
        assert isinstance(m_uns.save_btn, btn_cls)
        d.destroy()

        # OpenFileModal
        m_open = OpenFileModal(initial_path=tmp_path)
        d = m_open.show_tk(app, lambda _p: None)
        assert int(d.cget("highlightthickness")) == expected_border
        assert isinstance(m_open.load_btn, btn_cls)
        d.destroy()

        # AgySetupModal
        st = AgyStatus(installed=True, version="1.6.0", provider="agy", status_message="OK")
        m_agy = AgySetupModal(app.agy, status=st, provider="agy", all_statuses={"agy": st})
        d = m_agy.show_tk(app)
        assert int(d.cget("highlightthickness")) == expected_border
        assert isinstance(m_agy.install_btn, btn_cls)
        assert isinstance(m_agy.provider_buttons["agy"], StudioRadioButton if expect_modern else tk.Radiobutton)
        d.destroy()

        # StudioSettingsModal
        app.action_open_settings()
        m_set = app._last_settings_modal
        assert m_set is not None and m_set.dlg is not None
        assert int(m_set.dlg.cget("highlightthickness")) == expected_border
        assert isinstance(m_set.apply_btn, btn_cls)
        m_set.dlg.update_idletasks()
        assert 360 <= m_set.dlg.winfo_reqheight() <= 600
        pref_w, pref_h = getattr(m_set.dlg, "_preferred_size", (0, 0))
        assert 600 <= pref_w <= 960
        assert 380 <= pref_h <= 620
        m_set.dlg.destroy()

        # PromptInputModal (New Game Project)
        app.action_new_game()
        m_prm = app._last_prompt_modal
        assert isinstance(m_prm, PromptInputModal) and m_prm.dlg is not None
        assert int(m_prm.dlg.cget("highlightthickness")) == expected_border
        assert isinstance(m_prm.ok_btn, btn_cls)
        m_prm.dlg.destroy()

        # Presets & Help inline modals
        app.action_open_presets()
        assert int(app._last_presets_dlg.cget("highlightthickness")) == expected_border
        app._last_presets_dlg.destroy()

        app.action_show_help()
        assert int(app._last_help_dlg.cget("highlightthickness")) == expected_border
        app._last_help_dlg.destroy()

        # UserManualWindow (Help -> User Manual)
        assert "btn-user-manual" in app.menu_columns["help"]
        d_man = app.action_show_user_manual()
        man_win = app._user_manual_win
        assert man_win is not None and d_man is not None
        assert int(d_man.cget("highlightthickness")) == expected_border
        assert isinstance(man_win.close_btn, btn_cls)
        assert man_win.toc_list is not None and man_win.toc_list.size() >= 14
        assert man_win.loaded_image_count == 12
        d_man.destroy()

    # --- 2. Verify every popup in Modern Mode ---
    _verify_all_popups(expect_modern=True)

    # --- 3. Switch to Retro C64 Mode and verify every popup follows Retro style ---
    app.set_ui_mode(UI_MODE_RETRO, persist=False)
    modern_root.update_idletasks()
    assert not app.is_modern_ui()
    _verify_all_popups(expect_modern=False)

    # Restore Modern Mode for any subsequent tests
    app.set_ui_mode(UI_MODE_MODERN, persist=False)
    modern_root.update_idletasks()


@pytest.mark.skipif(not HAS_MODERNTTK, reason="ModernTtk must be installed")
def test_settings_modal_c64u_ip_port_password_and_persistence(modern_root, isolated_settings, monkeypatch):
    """Settings modal configures C64U IP, port, and password (Modern & Retro), tests live, and persists."""
    from unittest.mock import patch
    from c64u_studio.client import C64UClient, FirmwareStatus

    monkeypatch.delenv("C64U_HOST", raising=False)
    monkeypatch.delenv("C64U_PORT", raising=False)
    monkeypatch.delenv("C64U_PASSWORD", raising=False)

    app = C64StudioApp(root=modern_root, skip_boot=True, start_maximized=False)
    modern_root.update_idletasks()

    # 1. Open Settings in Modern Mode and set IP, port, and password
    app.action_open_settings()
    modal = app._last_settings_modal
    assert modal is not None and modal.dlg is not None
    assert modal.c64u_host_var is not None
    assert modal.c64u_port_var is not None
    assert modal.c64u_password_var is not None

    modal.c64u_host_var.set("http://192.168.1.64/")
    modal.c64u_port_var.set("8080")
    modal.c64u_password_var.set("c64secret")
    modern_root.update_idletasks()

    # Test Connection probes the newly entered host/port/password before Apply
    captured_probe = {}

    def _fake_get_info(self_client):
        captured_probe["host"] = self_client.host
        captured_probe["port"] = self_client.port
        captured_probe["password"] = self_client.password
        return {"product": "Ultimate-64", "firmware_version": "1.2.1"}

    with patch.object(C64UClient, "get_info", _fake_get_info):
        modal.c64u_test_btn.invoke()
        modern_root.update_idletasks()

    assert captured_probe == {"host": "192.168.1.64", "port": 8080, "password": "c64secret"}
    assert "Ultimate-64" in modal.c64u_test_status_lbl.cget("text")
    assert "1.2.1" in modal.c64u_test_status_lbl.cget("text")

    # Apply & Save updates live client, headers, bridge status check (even when _in_mainloop=True), and studio_settings.json
    app._in_mainloop = True
    try:
        with patch.object(app, "check_bridge_status") as mock_check_bridge:
            modal.apply_btn.invoke()
            modern_root.update_idletasks()
            mock_check_bridge.assert_called_once_with(notify_user=True)
    finally:
        app._in_mainloop = False

    assert app.client.host == "192.168.1.64"
    assert app.client.port == 8080
    assert app.client.password == "c64secret"
    assert app.client.base_url == "http://192.168.1.64:8080/v1"
    assert app.client._headers() == {"X-Password": "c64secret"}

    saved = json.loads(isolated_settings.read_text(encoding="utf-8"))
    assert saved["c64u_host"] == "192.168.1.64"
    assert saved["c64u_port"] == 8080
    assert saved["c64u_password"] == "c64secret"

    # 2. Fresh Studio instance restores saved C64U IP, port, and password automatically
    monkeypatch.delenv("C64U_HOST", raising=False)
    monkeypatch.delenv("C64U_PORT", raising=False)
    monkeypatch.delenv("C64U_PASSWORD", raising=False)

    app2 = C64StudioApp(root=modern_root, skip_boot=True, start_maximized=False)
    modern_root.update_idletasks()
    assert app2.client.host == "192.168.1.64"
    assert app2.client.port == 8080
    assert app2.client.password == "c64secret"

    # 3. Switch to Retro Mode, open Retro Settings, change IP & clear password
    app2.set_ui_mode(UI_MODE_RETRO, persist=False)
    modern_root.update_idletasks()
    app2.action_open_settings()
    retro_modal = app2._last_settings_modal
    assert retro_modal is not None and retro_modal.dlg is not None
    assert int(retro_modal.dlg.cget("highlightthickness")) == 6
    assert retro_modal.c64u_host_var.get() == "192.168.1.64"
    assert retro_modal.c64u_password_var.get() == "c64secret"

    retro_modal.c64u_host_var.set("10.0.0.64")
    retro_modal.c64u_port_var.set("80")
    retro_modal.c64u_password_var.set("")
    retro_modal.apply_btn.invoke()
    modern_root.update_idletasks()

    assert app2.client.host == "10.0.0.64"
    assert app2.client.port == 80
    assert app2.client.password is None
    assert app2.client._headers() == {}

    # Restore Modern Mode for any subsequent tests
    app2.set_ui_mode(UI_MODE_MODERN, persist=False)
    modern_root.update_idletasks()




