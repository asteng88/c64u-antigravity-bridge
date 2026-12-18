"""
Tests for the user-friendly Git & GitHub Upload Assistant in C64U Studio.

Uses real temporary Git repositories (including a local bare remote) to verify
end-to-end init, C64 .gitignore, .env secret protection, commit, push, pull,
diff preview, safe undo, branching, plain-English error translation, and UI
integration inside C64StudioApp.
"""

from __future__ import annotations

import subprocess
import tkinter as tk
from pathlib import Path

import pytest

from c64u_bridge.c64_studio import C64StudioApp
from c64u_bridge.github_sync import (
    GitFileChange,
    GitHubSyncManager,
    find_studio_root,
    is_studio_protected_folder,
    is_studio_repo_root,
    normalize_github_remote_input,
    remote_url_to_https_web_url,
    sanitize_remote_url,
    suggest_commit_message,
    translate_git_error,
)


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
def isolated_settings(tmp_path, monkeypatch):
    cfg = tmp_path / "studio_settings.json"
    monkeypatch.setenv("C64U_STUDIO_SETTINGS", str(cfg))
    return cfg


def test_url_normalization_sanitization_and_web_url():
    assert normalize_github_remote_input("asteng88/my-c64-game") == "https://github.com/asteng88/my-c64-game.git"
    assert normalize_github_remote_input("my-c64-game", default_owner="asteng88") == "https://github.com/asteng88/my-c64-game.git"
    assert normalize_github_remote_input("https://github.com/asteng88/demo") == "https://github.com/asteng88/demo.git"
    assert sanitize_remote_url("https://secret_token@github.com/asteng88/demo.git") == "https://github.com/asteng88/demo.git"
    assert remote_url_to_https_web_url("git@github.com:asteng88/demo.git") == "https://github.com/asteng88/demo"
    assert remote_url_to_https_web_url("https://github.com/asteng88/demo.git") == "https://github.com/asteng88/demo"


def test_friendly_error_translation_and_commit_suggestions():
    t1, h1 = translate_git_error("fatal: Author identity unknown\n*** Please tell me who you are.")
    assert "Name & Email" in t1
    assert "name and email" in h1.lower()

    t2, h2 = translate_git_error("error: failed to push some refs\nhint: Updates were rejected because of non-fast-forward")
    assert "Newer Updates" in t2
    assert "Pull" in h2

    t3, h3 = translate_git_error("remote: Repository not found.")
    assert "Not Found" in t3

    t4, h4 = translate_git_error("fatal: Authentication failed for 'https://github.com/u/r.git'")
    assert "Sign-In" in t4

    # Commit message suggestions ignore secret .env files
    msg = suggest_commit_message([
        GitFileChange(path=".env", status_code="??", friendly_status="New file", is_secret_risk=True),
        GitFileChange(path="src/hero.asm", status_code="M", friendly_status="Edited"),
    ])
    assert msg == "Update hero.asm"


def test_full_friendly_git_lifecycle_push_pull_branch_diff_and_safe_undo(tmp_path: Path):
    mgr = GitHubSyncManager()
    remote_bare = tmp_path / "remote_github.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote_bare)], check=True, capture_output=True)

    proj = tmp_path / "my_c64_game"
    proj.mkdir()
    (proj / "main.asm").write_text("* = $0810\nstart:\n    inc $d020\n    jmp start\n", encoding="utf-8")
    (proj / ".env").write_text("C64U_PASSWORD=super_secret_pw\n", encoding="utf-8")

    # 1. Inspect before init
    st0 = mgr.inspect_repo(proj)
    assert st0.is_repo is False
    assert "not connected to GitHub yet" in st0.friendly_headline()

    # 2. Initialize with safe C64 .gitignore & configure identity
    init_res = mgr.init_repository(proj, create_gitignore=True)
    assert init_res.ok is True
    assert (proj / ".gitignore").is_file()
    assert ".env" in (proj / ".gitignore").read_text(encoding="utf-8")

    id_res = mgr.configure_identity(proj, "Retro Dev", "retro@c64.local", scope="local")
    assert id_res.ok is True

    # 3. Connect to bare local remote & verify .env is ignored/never uploaded
    conn_res = mgr.connect_remote(proj, str(remote_bare))
    assert conn_res.ok is True

    st1 = mgr.inspect_repo(proj)
    assert st1.is_repo is True
    assert st1.has_remote is True
    assert all(c.path != ".env" for c in st1.changes)
    assert any(c.path == "main.asm" for c in st1.changes)

    # 4. Save & Upload to remote
    up1 = mgr.save_and_upload(proj, "Initial C64 game upload", push=True)
    assert up1.ok is True
    assert "Uploaded" in up1.title

    st2 = mgr.inspect_repo(proj)
    assert st2.changes == []
    assert st2.ahead == 0
    assert len(st2.recent_commits) == 1
    assert st2.recent_commits[0].message == "Initial C64 game upload"

    # 5. Edit file, check diff preview, save locally, then safely Undo keeping edits!
    (proj / "main.asm").write_text("* = $0810\nstart:\n    inc $d020\n    inc $d021\n    jmp start\n", encoding="utf-8")
    diff_txt = mgr.get_file_diff(proj, "main.asm")
    assert "+    inc $d021" in diff_txt

    local_save = mgr.save_and_upload(proj, "Local draft save", push=False)
    assert local_save.ok is True
    assert mgr.inspect_repo(proj).ahead == 1

    undo_res = mgr.undo_last_unpushed_commit(proj)
    assert undo_res.ok is True
    assert "inc $d021" in (proj / "main.asm").read_text(encoding="utf-8")  # Edits preserved!
    assert len(mgr.inspect_repo(proj).recent_commits) == 1

    # 6. Upload edited commit, then verify undo is safely blocked after push
    up2 = mgr.save_and_upload(proj, "Animate background too", push=True)
    assert up2.ok is True
    blocked_undo = mgr.undo_last_unpushed_commit(proj)
    assert blocked_undo.ok is False
    assert "Already Uploaded" in blocked_undo.title

    # 7. Simulate another computer pushing to the same remote, then Pull cleanly
    other = tmp_path / "other_pc"
    subprocess.run(["git", "clone", str(remote_bare), str(other)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Teammate"], cwd=other, check=True)
    subprocess.run(["git", "config", "user.email", "team@c64.local"], cwd=other, check=True)
    (other / "intro.bas").write_text('10 PRINT "HI"\n', encoding="utf-8")
    subprocess.run(["git", "add", "intro.bas"], cwd=other, check=True)
    subprocess.run(["git", "commit", "-m", "Add BASIC intro"], cwd=other, check=True)
    subprocess.run(["git", "push"], cwd=other, check=True, capture_output=True)

    pull_res = mgr.pull_latest(proj)
    assert pull_res.ok is True
    assert (proj / "intro.bas").is_file()

    # 8. Safe experiment branch create & switch back
    br_res = mgr.create_and_switch_branch(proj, "try-new-sid")
    assert br_res.ok is True
    assert mgr.inspect_repo(proj).branch == "try-new-sid"
    back_res = mgr.switch_branch(proj, "main")
    assert back_res.ok is True
    assert mgr.inspect_repo(proj).branch == "main"


def test_studio_github_sync_window_end_to_end(tk_root, isolated_settings, tmp_path: Path):
    remote_bare = tmp_path / "studio_remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote_bare)], check=True, capture_output=True)

    proj = tmp_path / "space_pilot"
    proj.mkdir()
    src_file = proj / "pilot.bas"
    src_file.write_text('@loop:\nPRINT "{CLR}PILOT"\nGOTO @loop\n', encoding="utf-8")

    app = C64StudioApp(root=tk_root, skip_boot=True, start_maximized=False)
    tk_root.update_idletasks()
    app.load_project_file(src_file)

    win = app.action_open_github_sync(folder=proj)
    tk_root.update_idletasks()
    gh_ui = app._github_sync_win
    assert gh_ui is not None
    # Uninitialized folder automatically opens on the friendly Setup tab
    assert gh_ui.active_tab == "setup"

    # Connect remote + set identity via UI controls
    gh_ui.author_name_var.set("C64 Pilot")
    gh_ui.author_email_var.set("pilot@c64u.local")
    gh_ui.remote_url_var.set(str(remote_bare))
    conn = gh_ui.action_connect_remote()
    assert conn.ok is True
    assert gh_ui.active_tab == "upload"  # Auto-switched to Save & Upload!
    assert "pilot.bas" in gh_ui._file_vars

    # Save & Upload via UI action
    gh_ui.commit_msg_var.set("First BASIC game upload from C64U Studio")
    res = gh_ui.action_save_and_upload(push=True, synchronous=True)
    assert res is not None and res.ok is True
    tk_root.update_idletasks()

    assert gh_ui.history_listbox.size() == 1
    assert "First BASIC game upload" in gh_ui.history_listbox.get(0)

    # Confirm the bare remote actually received the commit!
    log = subprocess.run(
        ["git", "--git-dir", str(remote_bare), "log", "--oneline", "-n", "1"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "First BASIC game upload from C64U Studio" in log.stdout
    win.destroy()


def test_github_sync_protects_studio_repo_and_isolates_user_programs(tmp_path: Path):
    """GitHub Sync must ONLY manage user C64 programs — never C64U Studio itself."""
    mgr = GitHubSyncManager()
    studio_root = find_studio_root()
    assert studio_root is not None
    assert is_studio_repo_root(studio_root) is True
    assert is_studio_protected_folder(studio_root) is True
    assert is_studio_protected_folder(studio_root / "src" / "c64u_bridge") is True
    assert is_studio_protected_folder(studio_root / "tests") is True
    assert is_studio_protected_folder(studio_root / "game_dev") is True

    # 1. Inspecting Studio root or internal folders NEVER exposes Studio's .git repo
    st_root = mgr.inspect_repo(studio_root)
    assert st_root.is_studio_protected is True
    assert st_root.is_repo is False
    assert st_root.root_dir is None
    assert st_root.changes == []
    assert "Protected" in st_root.friendly_headline()

    # 2. All mutating actions refuse Studio folders cleanly
    assert mgr.init_repository(studio_root).ok is False
    assert mgr.connect_remote(studio_root, "https://github.com/example/other.git").ok is False
    assert mgr.save_and_upload(studio_root, "should never commit studio", push=False).ok is False
    assert mgr.pull_latest(studio_root).ok is False
    assert mgr.create_and_switch_branch(studio_root, "oops-branch").ok is False
    assert mgr.undo_last_unpushed_commit(studio_root).ok is False
    with pytest.raises(PermissionError):
        mgr.ensure_c64_gitignore(studio_root)

    # 3. Simulated Studio checkout with a user game inside game_dev/my_shooter/:
    #    - Enclosing Studio .git MUST be ignored
    #    - User game MUST be allowed to init its own independent .git and push only its files
    fake_studio = tmp_path / "fake_c64u_studio"
    (fake_studio / "src" / "c64u_bridge").mkdir(parents=True)
    (fake_studio / "src" / "c64u_bridge" / "c64_studio.py").write_text("# studio\n", encoding="utf-8")
    (fake_studio / "pyproject.toml").write_text('[project]\nname = "c64u-bridge"\n', encoding="utf-8")
    subprocess.run(["git", "init", "-b", "main"], cwd=fake_studio, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Studio Dev"], cwd=fake_studio, check=True)
    subprocess.run(["git", "config", "user.email", "studio@local"], cwd=fake_studio, check=True)
    subprocess.run(["git", "add", "."], cwd=fake_studio, check=True)
    subprocess.run(["git", "commit", "-m", "Studio commit"], cwd=fake_studio, check=True, capture_output=True)

    user_game = fake_studio / "game_dev" / "my_shooter"
    user_game.mkdir(parents=True)
    (user_game / "shooter.asm").write_text("* = $0810\n    rts\n", encoding="utf-8")

    assert is_studio_repo_root(fake_studio) is True
    assert is_studio_protected_folder(fake_studio) is True
    assert is_studio_protected_folder(fake_studio / "game_dev") is True
    assert is_studio_protected_folder(user_game) is False

    # Before init: enclosing Studio .git is ignored, NOT inherited!
    st_game0 = mgr.inspect_repo(user_game)
    assert st_game0.is_studio_protected is False
    assert st_game0.is_repo is False
    assert st_game0.ignored_enclosing_studio_repo is True
    assert st_game0.root_dir is None

    # Init & commit inside user_game creates a dedicated repo tracking ONLY shooter.asm!
    assert mgr.init_repository(user_game, create_gitignore=True).ok is True
    assert mgr.configure_identity(user_game, "Game Dev", "dev@c64.local", scope="local").ok is True
    st_game1 = mgr.inspect_repo(user_game)
    assert st_game1.is_repo is True
    assert st_game1.root_dir == user_game.resolve()
    assert any(c.path == "shooter.asm" for c in st_game1.changes)
    assert all("c64_studio.py" not in c.path for c in st_game1.changes)

    save_res = mgr.save_and_upload(user_game, "Initial shooter game", push=False)
    assert save_res.ok is True
    assert mgr.inspect_repo(user_game).recent_commits[0].message == "Initial shooter game"
    # Verify Studio's own commit log is completely untouched!
    studio_log = subprocess.run(
        ["git", "log", "--oneline", "-n", "1"],
        cwd=fake_studio,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Studio commit" in studio_log.stdout


def test_github_sync_window_never_opens_studio_repo_when_no_file_loaded(tk_root, isolated_settings):
    """Opening GitHub Sync with no user program loaded protects C64U Studio instead of showing Studio git."""
    app = C64StudioApp(root=tk_root, skip_boot=True, start_maximized=False)
    tk_root.update_idletasks()

    win = app.action_open_github_sync()
    tk_root.update_idletasks()
    gh_ui = app._github_sync_win
    assert gh_ui is not None
    assert gh_ui.repo_status.is_studio_protected is True
    assert gh_ui.repo_status.is_repo is False
    assert gh_ui.repo_status.changes == []
    assert "Protected" in gh_ui.headline_lbl.cget("text")
    assert gh_ui.action_init_repo().ok is False
    win.destroy()
