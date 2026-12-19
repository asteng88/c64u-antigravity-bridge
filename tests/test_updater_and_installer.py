"""Tests for single-source VERSION, cross-platform GitHub Releases auto-updater, UpdateDialog, and standalone installer."""
from __future__ import annotations

import hashlib
import io
import json
import tarfile
import threading
import tkinter as tk
import zipfile
from pathlib import Path
from unittest import mock

import pytest

import c64u_studio
import install_c64u_studio as installer
from c64u_studio.c64_studio import C64StudioApp
from c64u_studio.modern_ui import UI_MODE_MODERN, UI_MODE_RETRO
from c64u_studio.update_dialog import UpdateDialog
from c64u_studio.updater import (
    GITHUB_REPO,
    CheckStatus,
    ReleaseInfo,
    check_for_updates,
    cleanup_old_executable,
    download_update_asset,
    find_asset_sha256,
    find_platform_asset,
    is_allowed_download_url,
    is_newer_version,
    old_backup_path,
    parse_github_release,
    parse_version,
    replace_executable_in_place,
)
from c64u_studio.version import APP_VERSION, read_version, version_file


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


@pytest.fixture
def isolated_settings(tmp_path: Path, monkeypatch):
    cfg = tmp_path / "studio_settings.json"
    monkeypatch.setenv("C64U_STUDIO_SETTINGS", str(cfg))
    return cfg


def test_version_file_is_single_source_of_truth(tmp_path: Path) -> None:
    vf = version_file()
    assert vf.is_file()
    expected = vf.read_text(encoding="utf-8").strip()
    assert expected == APP_VERSION
    assert c64u_studio.__version__ == APP_VERSION

    custom = tmp_path / "VERSION"
    custom.write_text("1.4.2\n", encoding="utf-8")
    assert read_version(custom) == "1.4.2"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0.2.3", (0, 2, 3)),
        ("v0.2.3", (0, 2, 3)),
        ("V1.10.2", (1, 10, 2)),
        ("v2.0.0-beta.1", (2, 0, 0, 1)),
        ("", (0,)),
    ],
)
def test_parse_version(raw: str, expected: tuple[int, ...]) -> None:
    assert parse_version(raw) == expected


@pytest.mark.parametrize(
    ("current", "candidate", "expected"),
    [
        ("0.2.3", "0.2.4", True),
        ("0.2.3", "v0.3.0", True),
        ("0.2.3", "1.0.0", True),
        ("0.2.3", "0.2.3", False),
        ("0.2.3", "v0.2.3", False),
        ("0.2.3", "0.2.2", False),
    ],
)
def test_is_newer_version(current: str, candidate: str, expected: bool) -> None:
    assert is_newer_version(current, candidate) is expected


def test_https_download_url_policy() -> None:
    assert is_allowed_download_url("https://github.com/asteng88/c64u-studio/releases/download/v0.3.0/C64U-Studio-linux.tar.gz")
    assert not is_allowed_download_url("http://github.com/asteng88/c64u-studio/releases/download/v0.3.0/C64U-Studio.exe")
    assert not is_allowed_download_url("https://")
    assert not is_allowed_download_url("https://bad host/file.zip")


def test_parse_github_release_picks_platform_assets_and_sha256() -> None:
    sha_win = "a" * 64
    sha_lin = "b" * 64
    sha_mac = "c" * 64
    payload = {
        "tag_name": "v0.3.0",
        "name": "C64U Studio v0.3.0",
        "body": "## Highlights\n- Cross-platform auto-updater",
        "html_url": f"https://github.com/{GITHUB_REPO}/releases/tag/v0.3.0",
        "assets": [
            {
                "name": "C64U-Studio-Installer-windows-x64.exe",
                "browser_download_url": "https://github.com/x/y/releases/download/v0.3.0/C64U-Studio-Installer-windows-x64.exe",
                "size": 10_000_000,
            },
            {
                "name": "C64U-Studio-v0.3.0-windows-x64.zip",
                "browser_download_url": "https://github.com/x/y/releases/download/v0.3.0/C64U-Studio-v0.3.0-windows-x64.zip",
                "size": 25_000_000,
                "digest": f"sha256:{sha_win}",
            },
            {
                "name": "C64U-Studio-v0.3.0-linux-x64.tar.gz",
                "browser_download_url": "https://github.com/x/y/releases/download/v0.3.0/C64U-Studio-v0.3.0-linux-x64.tar.gz",
                "size": 22_000_000,
                "digest": f"sha256:{sha_lin}",
            },
            {
                "name": "C64U-Studio-v0.3.0-macos-arm64.zip",
                "browser_download_url": "https://github.com/x/y/releases/download/v0.3.0/C64U-Studio-v0.3.0-macos-arm64.zip",
                "size": 24_000_000,
                "digest": f"sha256:{sha_mac}",
            },
        ],
    }
    raw = json.dumps(payload)

    win_info = parse_github_release(raw, current_version="0.2.3", platform_name="win32")
    assert win_info is not None and win_info.is_newer is True
    assert win_info.asset_name == "C64U-Studio-v0.3.0-windows-x64.zip"
    assert win_info.asset_sha256 == sha_win

    lin_info = parse_github_release(raw, current_version="0.2.3", platform_name="linux")
    assert lin_info is not None and lin_info.asset_name == "C64U-Studio-v0.3.0-linux-x64.tar.gz"
    assert lin_info.asset_sha256 == sha_lin

    mac_info = parse_github_release(raw, current_version="0.2.3", platform_name="darwin")
    assert mac_info is not None and mac_info.asset_name == "C64U-Studio-v0.3.0-macos-arm64.zip"
    assert mac_info.asset_sha256 == sha_mac

    assert find_platform_asset(payload["assets"], platform_name="linux")[0] == "C64U-Studio-v0.3.0-linux-x64.tar.gz"
    assert find_asset_sha256(payload["assets"], "C64U-Studio-v0.3.0-linux-x64.tar.gz") == sha_lin


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, data: bytes, headers: dict[str, str] | None = None) -> None:
        super().__init__(data)
        self.headers = headers or {"Content-Length": str(len(data))}

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def test_check_for_updates_and_verified_download(tmp_path: Path) -> None:
    newer_json = json.dumps({"tag_name": "v0.3.0", "name": "v0.3.0", "body": "New", "assets": []}).encode("utf-8")
    same_json = json.dumps({"tag_name": "v0.2.3", "name": "v0.2.3", "body": "Same", "assets": []}).encode("utf-8")

    with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(newer_json)):
        res = check_for_updates(current_version="0.2.3")
        assert res.status == CheckStatus.UPDATE_AVAILABLE
        assert res.latest_version == "0.3.0"

    with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(same_json)):
        res = check_for_updates(current_version="0.2.3")
        assert res.status == CheckStatus.UP_TO_DATE

    blob = b"ELF" + (b"C64UStudioPayload" * 512)
    good_sha = hashlib.sha256(blob).hexdigest()
    dest = tmp_path / "C64U-Studio"
    url = "https://github.com/asteng88/c64u-studio/releases/download/v0.3.0/C64U-Studio"

    progress: list[tuple[int, int]] = []
    with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(blob)):
        out = download_update_asset(
            url,
            dest,
            expected_size=len(blob),
            expected_sha256=good_sha,
            on_progress=lambda d, t: progress.append((d, t)),
        )
    assert out == dest and dest.read_bytes() == blob
    assert progress and progress[-1] == (len(blob), len(blob))

    # Reject bad SHA-256
    with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(blob)):
        with pytest.raises(RuntimeError, match="SHA-256"):
            download_update_asset(url, tmp_path / "bad_bin", expected_size=len(blob), expected_sha256="0" * 64)
    assert not (tmp_path / "bad_bin").exists()

    # Cancellation
    ev = threading.Event()
    ev.set()
    with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(blob)):
        with pytest.raises(RuntimeError, match="cancelled"):
            download_update_asset(url, tmp_path / "cancel_bin", cancel_event=ev)


def test_replace_executable_single_file_and_tar_bundle(tmp_path: Path) -> None:
    # 1. Single-file replacement + cleanup
    app_dir = tmp_path / "single"
    dl_dir = tmp_path / "dl"
    app_dir.mkdir()
    dl_dir.mkdir()
    cur_bin = app_dir / "C64U-Studio"
    new_bin = dl_dir / "C64U-Studio"
    cur_bin.write_bytes(b"OLD_0.2.3")
    new_bin.write_bytes(b"NEW_0.3.0")

    replaced = replace_executable_in_place(new_bin, current_exe=cur_bin, schedule_cleanup=False)
    assert replaced == cur_bin.resolve()
    assert cur_bin.read_bytes() == b"NEW_0.3.0"
    assert old_backup_path(cur_bin).read_bytes() == b"OLD_0.2.3"
    cleanup_old_executable(cur_bin)
    assert not old_backup_path(cur_bin).exists()

    # 2. Archive (.tar.gz) onedir bundle replacement
    bundle_dir = tmp_path / "bundle" / "C64U-Studio"
    bundle_dir.mkdir(parents=True)
    bundle_bin = bundle_dir / "C64U-Studio"
    bundle_bin.write_bytes(b"OLD_BUNDLE")
    (bundle_dir / "VERSION").write_text("0.2.3\n", encoding="utf-8")

    tar_path = dl_dir / "C64U-Studio-v0.3.0-linux-x64.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        for name, data in (("C64U-Studio/C64U-Studio", b"NEW_BUNDLE"), ("C64U-Studio/VERSION", b"0.3.0\n")):
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            ti.mode = 0o755
            tf.addfile(ti, io.BytesIO(data))

    replaced2 = replace_executable_in_place(tar_path, current_exe=bundle_bin, schedule_cleanup=False)
    assert replaced2 == bundle_bin.resolve()
    assert bundle_bin.read_bytes() == b"NEW_BUNDLE"
    assert (bundle_dir / "VERSION").read_text(encoding="utf-8").strip() == "0.3.0"
    cleanup_old_executable(bundle_dir)
    assert not old_backup_path(bundle_dir).exists()


def test_update_dialog_and_help_menu_integration(tk_root, isolated_settings) -> None:
    app = C64StudioApp(root=tk_root, skip_boot=True, start_maximized=False)
    tk_root.update_idletasks()
    assert "btn-check-updates" in app.menu_columns["help"]

    rel_json = json.dumps({
        "tag_name": "v0.9.0",
        "name": "C64U Studio v0.9.0",
        "body": "## What's New\n- Direct GitHub auto-updater",
        "html_url": f"https://github.com/{GITHUB_REPO}/releases/tag/v0.9.0",
        "assets": [],
    }).encode("utf-8")

    # Modern Mode
    with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(rel_json)):
        app.action_check_for_updates(user_initiated=True)
    upd = getattr(app, "_last_update_dialog", None)
    assert isinstance(upd, UpdateDialog) and upd.dlg is not None
    assert "0.9.0" in upd.dlg.title()
    upd._skip_version()
    assert app.skipped_update_version == "0.9.0"
    saved = json.loads(isolated_settings.read_text(encoding="utf-8"))
    assert saved["skipped_update_version"] == "0.9.0"

    # Retro Mode rendering check
    app.set_ui_mode(UI_MODE_RETRO, persist=False)
    tk_root.update_idletasks()
    rel = ReleaseInfo(
        tag_name="v0.9.1",
        version="0.9.1",
        name="C64U Studio v0.9.1",
        body="Retro style update dialog test",
        html_url=f"https://github.com/{GITHUB_REPO}/releases/tag/v0.9.1",
        asset_name=None,
        asset_url=None,
        asset_size=0,
        asset_sha256=None,
        is_newer=True,
    )
    retro_upd = UpdateDialog(app, rel)
    d = retro_upd.show_tk()
    assert int(d.cget("highlightthickness")) == 6
    d.destroy()
    app.set_ui_mode(UI_MODE_MODERN, persist=False)
    tk_root.update_idletasks()


def test_standalone_installer_platform_planning_and_dry_run(tmp_path: Path) -> None:
    fedora = installer.PlatformInfo(os_name="linux", arch="x64", distro_id="fedora", pkg_manager="dnf")
    fed_cmds = installer.prerequisite_commands(fedora)
    assert fed_cmds and "python3-tkinter" in fed_cmds[0] and "wl-clipboard" in fed_cmds[0]

    ubuntu = installer.PlatformInfo(os_name="linux", arch="x64", distro_id="ubuntu", pkg_manager="apt")
    ub_cmds = installer.prerequisite_commands(ubuntu)
    assert any("python3-tk" in c for c in ub_cmds)

    macos = installer.PlatformInfo(os_name="macos", arch="arm64", distro_id="macos", pkg_manager="brew")
    mac_cmds = installer.prerequisite_commands(macos)
    assert mac_cmds and "brew" in mac_cmds[0] and "openjdk" in mac_cmds[0]

    # Dry-run CLI exits cleanly with zero side effects
    rc = installer.main(["--dry-run", "--yes", "--install-dir", str(tmp_path / "inst")])
    assert rc == 0
    assert not (tmp_path / "inst").exists()

    # Archive extraction flattening test
    zpath = tmp_path / "release.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("C64U-Studio/VERSION", "0.3.0\n")
        zf.writestr("C64U-Studio/C64U-Studio", "BIN")
    out_dir = tmp_path / "extracted"
    installer.extract_archive_flattened(zpath, out_dir)
    assert (out_dir / "VERSION").read_text(encoding="utf-8").strip() == "0.3.0"
    assert (out_dir / "C64U-Studio").read_text(encoding="utf-8") == "BIN"


def test_vendored_modernttk_is_bundled_and_importable(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    import build_exe
    from c64u_studio import modern_ui
    from c64u_studio._vendor import modernttk as vendored_mtk

    assert getattr(vendored_mtk, "__version__", "")
    assert len(vendored_mtk.AVAILABLE_ICONS) >= 700
    assert build_exe.VENDOR_MODERNTTK_ATLAS.is_file()

    # Frozen builds must resolve directly to the bundled vendored copy
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    loaded = modern_ui._import_modernttk()
    assert loaded is vendored_mtk

    # PyInstaller config must include Pillow's Tk bridge hidden imports + vendored ModernTtk
    assert "PIL._tkinter_finder" in build_exe.HIDDEN_IMPORTS
    assert "PIL._imagingtk" in build_exe.HIDDEN_IMPORTS
    assert "c64u_studio._vendor.modernttk" in build_exe.HIDDEN_IMPORTS

    # pyproject.toml must not require an unpublished PyPI modernttk package
    pyproject = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    assert '"modernttk' not in pyproject
    assert "_vendor/modernttk/_icon_atlas.bin" in pyproject


def test_installer_uses_bundled_modernttk_or_github_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plat = installer.PlatformInfo(os_name="linux", arch="x64", distro_id="fedora", pkg_manager="dnf")

    def _run_case(include_vendor: bool) -> list[list[str]]:
        dest = tmp_path / ("with_vendor" if include_vendor else "legacy_no_vendor")
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as zf:
            zf.writestr("c64u-studio-main/pyproject.toml", "[project]\nname='c64u-studio'\nversion='0.2.3'\n")
            zf.writestr("c64u-studio-main/src/c64u_studio/__init__.py", "__version__ = '0.2.3'\n")
            if include_vendor:
                zf.writestr(
                    "c64u-studio-main/src/c64u_studio/_vendor/modernttk/__init__.py",
                    "__version__ = '0.2.0'\n",
                )
        zip_bytes = zip_buf.getvalue()

        def _fake_download(url: str, target: Path, **_kw):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zip_bytes)
            return target

        ran_cmds: list[list[str]] = []

        def _fake_run(cmd, **_kw):
            ran_cmds.append([str(c) for c in cmd])
            return mock.Mock(returncode=0)

        monkeypatch.setattr(installer, "fetch_latest_release", lambda: None)
        monkeypatch.setattr(installer, "download_verified", _fake_download)
        monkeypatch.setattr(installer.subprocess, "run", _fake_run)

        installer.install_c64u_studio(dest, plat, from_source=True)
        return ran_cmds

    cmds_bundled = _run_case(include_vendor=True)
    assert not any("modernttk" in " ".join(c).lower() for c in cmds_bundled)

    cmds_legacy = _run_case(include_vendor=False)
    assert any(installer.MODERNTTK_GITHUB_ZIP_URL in c for c in cmds_legacy)
    assert not any("modernttk>=0.2.0" in " ".join(c) for c in cmds_legacy)


def test_installer_existing_directory_and_overwrite_prompts(tmp_path: Path) -> None:
    target = tmp_path / "existing_app"
    target.mkdir()
    (target / "keep_or_replace.txt").write_text("OLD", encoding="utf-8")
    (target / "sub").mkdir()
    (target / "sub" / "nested.txt").write_text("OLD_NESTED", encoding="utf-8")

    # Build zip with overlapping + new files
    zpath = tmp_path / "pkg.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("C64U-Studio/keep_or_replace.txt", "NEW")
        zf.writestr("C64U-Studio/sub/nested.txt", "NEW_NESTED")
        zf.writestr("C64U-Studio/brand_new.txt", "ADDED")

    # 1. Ask per file: skip first, overwrite second
    asked: list[str] = []
    answers = iter(["skip", "overwrite"])
    ctx1 = installer.InstallContext(
        overwrite_mode="ask",
        ask_overwrite_file=lambda p, _is_dir, _r: (asked.append(p.name) or next(answers)),
    )
    installer.extract_archive_flattened(zpath, target, ctx=ctx1)
    assert asked == ["keep_or_replace.txt", "nested.txt"]
    assert (target / "keep_or_replace.txt").read_text(encoding="utf-8") == "OLD"
    assert (target / "sub" / "nested.txt").read_text(encoding="utf-8") == "NEW_NESTED"
    assert (target / "brand_new.txt").read_text(encoding="utf-8") == "ADDED"

    # 2. prepare_install_directory asks upfront on non-empty dir; "overwrite_all" overwrites without re-asking
    dir_asked: list[Path] = []
    file_asked: list[Path] = []
    ctx2 = installer.InstallContext(
        overwrite_mode="ask",
        ask_existing_dir=lambda d: (dir_asked.append(d) or "overwrite_all"),
        ask_overwrite_file=lambda p, _d, _r: (file_asked.append(p) or "overwrite"),
    )
    installer.prepare_install_directory(target, ctx2)
    installer.extract_archive_flattened(zpath, target, ctx=ctx2)
    assert dir_asked == [target]
    assert file_asked == []
    assert (target / "keep_or_replace.txt").read_text(encoding="utf-8") == "NEW"

    # 3. Cancel raises InstallCancelled cleanly
    ctx_cancel = installer.InstallContext(
        overwrite_mode="ask",
        ask_existing_dir=lambda _d: "cancel",
    )
    with pytest.raises(installer.InstallCancelled):
        installer.prepare_install_directory(target, ctx_cancel)

    # 4. File vs directory collisions handled without FileExistsError / IsADirectoryError
    coll = tmp_path / "collisions"
    coll.mkdir()
    (coll / "dir_was_file").write_text("BLOCKER", encoding="utf-8")
    (coll / "file_was_dir").mkdir()
    (coll / "file_was_dir" / "inner.txt").write_text("X", encoding="utf-8")
    ctx_coll = installer.InstallContext(overwrite_mode="overwrite_all")
    assert installer.ensure_directory(coll / "dir_was_file" / "child", ctx_coll) is True
    assert (coll / "dir_was_file" / "child").is_dir()
    assert installer.safe_write_bytes(coll / "file_was_dir", b"NOW_A_FILE", ctx=ctx_coll) is True
    assert (coll / "file_was_dir").read_bytes() == b"NOW_A_FILE"

    # 5. Tarball whose top-level directory entry has no trailing slash and matches executable name
    tpath = tmp_path / "linux_bundle.tar.gz"
    with tarfile.open(tpath, "w:gz") as tf:
        top_dir_info = tarfile.TarInfo(name="C64U-Studio")
        top_dir_info.type = tarfile.DIRTYPE
        tf.addfile(top_dir_info)
        exe_data = b"ELF_BINARY"
        exe_info = tarfile.TarInfo(name="C64U-Studio/C64U-Studio")
        exe_info.size = len(exe_data)
        exe_info.mode = 0o755
        tf.addfile(exe_info, io.BytesIO(exe_data))
    tar_out = tmp_path / "tar_flat"
    tar_asked: list[Path] = []
    ctx_tar = installer.InstallContext(
        overwrite_mode="ask",
        ask_overwrite_file=lambda p, _d, _r: (tar_asked.append(p) or "cancel"),
    )
    installer.extract_archive_flattened(tpath, tar_out, ctx=ctx_tar)
    assert tar_asked == []
    assert (tar_out / "C64U-Studio").is_file()
    assert (tar_out / "C64U-Studio").read_bytes() == b"ELF_BINARY"


def test_installer_gui_initializes_and_warns_on_existing_dir(tmp_path: Path) -> None:
    if not installer.can_launch_gui():
        pytest.skip("GUI display unavailable")

    plat = installer.PlatformInfo(os_name="linux", arch="x64", distro_id="fedora", pkg_manager="dnf")
    new_dir = tmp_path / "fresh_install"
    gui = installer.InstallerGUI(plat, new_dir)
    try:
        gui.root.update()
        # Verify Install & Close buttons are actually visible inside the window bounds (never pushed off-screen!)
        root_h = gui.root.winfo_height()
        root_y = gui.root.winfo_rooty()
        for btn in (gui.btn_install, gui.btn_close):
            assert btn.winfo_height() >= 20
            btn_bottom = (btn.winfo_rooty() - root_y) + btn.winfo_height()
            assert 0 < btn_bottom <= root_h, f"{btn.cget('text')} clipped: bottom={btn_bottom}, root_h={root_h}"

        assert "new folder" in gui.var_dir_hint.get().lower()

        existing = tmp_path / "already_here"
        existing.mkdir()
        (existing / "VERSION").write_text("0.2.3\n", encoding="utf-8")
        gui.var_dir.set(str(existing))
        gui.root.update_idletasks()
        hint = gui.var_dir_hint.get().lower()
        assert "already exists" in hint and "asked" in hint
        assert gui._header_icon_photo is not None
        assert gui.var_desktop_shortcut.get() is True
    finally:
        gui.root.destroy()


def test_installer_desktop_shortcut_respects_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inst_dir = tmp_path / "app"
    inst_dir.mkdir()
    (inst_dir / "C64U-Studio").write_bytes(b"ELF")
    desk_dir = tmp_path / "Desktop"
    plat = installer.PlatformInfo(os_name="linux", arch="x64", distro_id="fedora", pkg_manager="dnf")
    monkeypatch.setattr(installer, "_user_desktop_dir", lambda _p: desk_dir)
    monkeypatch.setattr(installer.shutil, "which", lambda _cmd: None)

    ctx = installer.InstallContext(overwrite_mode="overwrite_all")
    installer.create_os_shortcuts(inst_dir, plat, create_menu=False, create_desktop=True, ctx=ctx)
    desk_file = desk_dir / "C64U-Studio.desktop"
    assert desk_file.is_file()
    assert "Name=C64U Studio" in desk_file.read_text(encoding="utf-8")

    desk_file.unlink()
    installer.create_os_shortcuts(inst_dir, plat, create_menu=False, create_desktop=False, ctx=ctx)
    assert not desk_file.exists()


def test_high_res_icons_and_bounded_linux_make_jobs() -> None:
    import build_exe
    import setup_studio

    assert build_exe.STUDIO_ICO.is_file() and build_exe.STUDIO_ICO.name == "C64U Studio.ico"
    assert build_exe.SETUP_ICO.is_file() and build_exe.SETUP_ICO.name == "C64U_Studio_Setup.ico"
    assert build_exe.STUDIO_ICNS.is_file() and build_exe.STUDIO_ICNS.name == "C64U Studio.icns"
    assert build_exe.SETUP_ICNS.is_file() and build_exe.SETUP_ICNS.name == "C64U_Studio_Setup.icns"
    assert (build_exe.ASSETS_DIR / "setup_icon.png").is_file()
    assert (build_exe.ASSETS_DIR / "setup_icon_48.png").is_file()
    assert (build_exe.ASSETS_DIR / "app_icon_master.png").is_file()

    assert 1 <= installer._safe_make_jobs() <= 4
    assert 1 <= setup_studio._safe_make_jobs() <= 4


def test_installer_registration_detection_and_full_uninstall_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    desk_dir = fake_home / "Desktop"
    monkeypatch.setattr(installer.Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    monkeypatch.setattr(installer, "_user_desktop_dir", lambda _p: desk_dir)
    monkeypatch.setattr(installer.shutil, "which", lambda _cmd: None)

    plat = installer.PlatformInfo(os_name="linux", arch="x64", distro_id="fedora", pkg_manager="dnf")
    inst_dir = tmp_path / "custom_c64u"
    inst_dir.mkdir()
    (inst_dir / "C64U-Studio").write_bytes(b"ELF_STUDIO")
    (inst_dir / "VERSION").write_text("0.3.1\n", encoding="utf-8")

    font_dir = fake_home / ".local" / "share" / "fonts" / "c64u-studio"
    font_dir.mkdir(parents=True)
    (font_dir / "PetMe64.ttf").write_bytes(b"TTF")
    settings_path = fake_home / ".config" / "c64u-studio" / "studio_settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text('{"c64u_host": "172.16.2.64"}\n', encoding="utf-8")

    ctx = installer.InstallContext(overwrite_mode="overwrite_all", assume_yes=True)
    uninst_path = installer.install_uninstaller_copy(inst_dir, plat, ctx=ctx)
    assert uninst_path is not None and uninst_path.is_file()

    shortcuts = installer.create_os_shortcuts(
        inst_dir,
        plat,
        create_menu=True,
        create_desktop=True,
        uninstaller_path=uninst_path,
        ctx=ctx,
    )
    assert any(p.name == "c64u-studio.desktop" for p in shortcuts)
    assert any(p.name == "c64u-studio-uninstall.desktop" for p in shortcuts)
    assert any(p.name == "C64U-Studio.desktop" for p in shortcuts)
    assert "Actions=Uninstall;" in (fake_home / ".local" / "share" / "applications" / "c64u-studio.desktop").read_text(
        encoding="utf-8"
    )

    mf = installer.register_installation(inst_dir, plat, uninstaller_path=uninst_path, shortcuts=shortcuts, ctx=ctx)
    assert mf is not None and mf.is_file()
    assert (inst_dir / installer.INSTALL_MANIFEST_FILENAME).is_file()

    detected = installer.detect_existing_installation(plat)
    assert detected is not None
    assert detected.install_dir.resolve() == inst_dir.resolve()
    assert detected.version == "0.3.1"
    assert detected.source == "manifest"

    assert not installer._is_safe_uninstall_dir(fake_home)
    with pytest.raises(RuntimeError, match="Refusing to delete protected"):
        installer.uninstall_c64u_studio(fake_home, plat, ctx=ctx)

    assert installer.uninstall_c64u_studio(inst_dir, plat, info=detected, purge_settings=False, ctx=ctx) is True
    assert not inst_dir.exists()
    assert not mf.exists()
    assert not font_dir.exists()
    assert not (fake_home / ".local" / "share" / "applications" / "c64u-studio.desktop").exists()
    assert not (fake_home / ".local" / "share" / "applications" / "c64u-studio-uninstall.desktop").exists()
    assert not (desk_dir / "C64U-Studio.desktop").exists()
    assert settings_path.is_file()
    assert installer.detect_existing_installation(plat) is None


def test_installer_windows_registry_detection_and_gui_update_vs_uninstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not installer.can_launch_gui():
        pytest.skip("GUI display unavailable")

    plat_win = installer.PlatformInfo(os_name="windows", arch="x64", distro_id="windows", pkg_manager="winget")
    inst_dir = tmp_path / "C64U-Studio"
    inst_dir.mkdir()
    (inst_dir / "C64U-Studio.exe").write_bytes(b"MZ")
    (inst_dir / "VERSION").write_text("0.3.0\n", encoding="utf-8")

    monkeypatch.setattr(
        installer,
        "_read_windows_uninstall_registry",
        lambda: {"DisplayName": "C64U Studio", "DisplayVersion": "0.3.0", "InstallLocation": str(inst_dir)},
    )
    monkeypatch.setattr(installer, "user_install_manifest_path", lambda _p: tmp_path / "manifest.json")

    detected = installer.detect_existing_installation(plat_win)
    assert detected is not None
    assert detected.source == "registry"
    assert detected.version == "0.3.0"
    assert detected.install_dir.resolve() == inst_dir.resolve()

    gui = installer.InstallerGUI(plat_win, inst_dir, existing_install=detected)
    try:
        gui.root.update()
        assert gui.var_action.get() == "update"
        assert "update" in gui.btn_install.cget("text").lower()
        assert str(gui.btn_uninstall.cget("state")) == "normal"
        assert gui.existing_card.winfo_ismapped()

        gui.var_action.set("uninstall")
        gui._sync_action_ui()
        gui.root.update()
        assert "uninstall" in gui.btn_install.cget("text").lower()
        assert gui.cb_purge_settings.winfo_ismapped()

        root_h = gui.root.winfo_height()
        root_y = gui.root.winfo_rooty()
        for btn in (gui.btn_install, gui.btn_uninstall, gui.btn_close):
            btn_bottom = (btn.winfo_rooty() - root_y) + btn.winfo_height()
            assert 0 < btn_bottom <= root_h
    finally:
        gui.root.destroy()


def test_studio_completion_popup_on_save_build_and_ai_finish(
    tk_root, isolated_settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from c64u_studio.agy_cli import AgyPromptResult

    app = C64StudioApp(root=tk_root, skip_boot=True, start_maximized=False)
    tk_root.update_idletasks()

    dlg = app.show_completion_popup("Build Complete", "demo.prg built (128 bytes).", detail="demo.prg", force_show=True)
    assert dlg is not None and dlg.winfo_exists()
    ok_btn = getattr(dlg, "_ok_button", None)
    assert ok_btn is not None and ok_btn.cget("text") == "OK"
    ok_btn.invoke()
    tk_root.update_idletasks()
    assert not dlg.winfo_exists()

    app.set_ui_mode(UI_MODE_RETRO, persist=False)
    dlg_retro = app.show_completion_popup("Save Complete", 'Saved "demo.bas".', force_show=True)
    assert dlg_retro is not None and dlg_retro.winfo_exists()
    dlg_retro._ok_button.invoke()
    tk_root.update_idletasks()
    assert not dlg_retro.winfo_exists()
    app.set_ui_mode(UI_MODE_MODERN, persist=False)

    bas_file = tmp_path / "hello.bas"
    bas_file.write_text('10 PRINT "HI"\n', encoding="utf-8")
    app.load_project_file(bas_file)
    app.py_text.insert("end", '20 GOTO 10\n')
    app._last_completion_popup = None
    assert app.action_save_file() is True
    assert app._last_completion_popup is not None
    assert app._last_completion_popup[0] == "Save Complete"
    assert "hello.bas" in app._last_completion_popup[1]

    app._last_completion_popup = None
    app.action_build(_skip_save_prompt=True)
    assert app._last_completion_popup is not None
    assert app._last_completion_popup[0] == "Build Complete"
    assert "hello.prg" in app._last_completion_popup[1]

    monkeypatch.setattr(
        app.agy,
        "run_prompt",
        lambda *_a, **_kw: AgyPromptResult(
            success=True,
            response_text="All done!",
            stderr="",
            return_code=0,
            command=["agy"],
            code_blocks=[],
            touched_files=[],
        ),
    )
    app._last_completion_popup = None
    app.action_send_agy_prompt(prompt_override="Explain line 10")
    assert app._last_completion_popup is not None
    assert app._last_completion_popup[0] == "AI Finished"
