"""
User-Friendly Git & GitHub Publishing Engine for C64U Studio.

Designed so Commodore 64 developers never have to wrestle with intimidating Git
CLI syntax or cryptic error messages:
- Auto-detects local ``git`` and optional GitHub CLI (``gh``) sign-in status.
- Translates technical Git errors into calm, plain-English next steps.
- Safely initializes a repository with a C64-tailored ``.gitignore`` (protecting
  ``.env`` secrets like ``C64U_PASSWORD`` and temporary build artifacts).
- Supports both 1-click GitHub repository creation (via ``gh``) and connecting
  to any existing GitHub HTTPS/SSH repository URL.
- Provides a simple Save & Upload (stage -> commit -> push) workflow, smart
  auto-suggested commit messages, safe Pull (``--rebase --autostash``), safe
  Undo Last Unpushed Save (``reset --soft`` — never deletes user edits), file
  diff preview, history listing, and easy experiment-branch switching.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union


# Files that should NEVER be silently auto-staged (protects C64U_PASSWORD & secrets)
SECRET_FILENAMES = frozenset({".env", ".env.local", "id_rsa", "id_ed25519", "credentials.json"})

# Subdirectories inside C64U Studio that belong to the IDE itself (not user C64 programs)
STUDIO_INTERNAL_DIRS = frozenset({
    "src",
    "tests",
    "tools",
    "curated_core_docs",
    "screenshots",
    "icons",
    "antigravity",
    "build",
    "dist",
    ".agents",
    ".github",
    ".git",
    ".venv",
    ".pytest_cache",
    "__pycache__",
})

# Parent container folders inside C64U Studio that hold multiple separate user programs
STUDIO_CONTAINER_DIRS = frozenset({"game_dev", "examples"})


def find_studio_root() -> Optional[Path]:
    """Return the root directory of the C64U Studio installation if running from a source checkout."""
    here = Path(__file__).resolve()
    for parent in (here.parents[2] if len(here.parents) > 2 else here.parent, here.parent):
        if (parent / "src" / "c64u_bridge" / "c64_studio.py").is_file():
            return parent
    return None


def is_studio_repo_root(path: Union[Path, str]) -> bool:
    """Return True if ``path`` is the C64U Studio application's own repository root."""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False
    studio_root = find_studio_root()
    if studio_root is not None and resolved == studio_root:
        return True
    # Also recognize any standalone clone of the C64U Studio repository
    if (resolved / "src" / "c64u_bridge" / "c64_studio.py").is_file() and (resolved / "pyproject.toml").is_file():
        return True
    return False


def is_studio_protected_folder(folder: Union[Path, str]) -> bool:
    """
    Return True if ``folder`` belongs to C64U Studio itself (root, internal IDE directories,
    or the top-level ``game_dev``/``examples`` containers) rather than an individual user C64 program.

    Individual project subfolders such as ``game_dev/my_game`` or any folder outside the
    Studio installation return ``False`` so users can manage dedicated per-program Git repos.
    """
    try:
        target = Path(folder).resolve()
    except OSError:
        return False
    if target.is_file():
        target = target.parent

    if is_studio_repo_root(target):
        return True

    studio_root = find_studio_root()
    if studio_root is not None:
        try:
            rel = target.relative_to(studio_root)
        except ValueError:
            # Outside the Studio install tree — check if it is inside another Studio clone's internals
            for anc in target.parents:
                if is_studio_repo_root(anc):
                    studio_root = anc
                    rel = target.relative_to(anc)
                    break
            else:
                return False

        parts = rel.parts
        if not parts:
            return True
        top = parts[0].lower()
        if top in STUDIO_INTERNAL_DIRS:
            return True
        # Protect the top-level `game_dev/` or `examples/` container itself,
        # while allowing individual game/program folders inside them (e.g. `game_dev/my_game`).
        if top in STUDIO_CONTAINER_DIRS and len(parts) == 1:
            return True

    return False

DEFAULT_C64_GITIGNORE = """# C64U Studio & Python local secrets / build artifacts
.env
.env.local
BUILD_ERRORS.md
__pycache__/
*.py[cod]
.pytest_cache/
.venv/

# Temporary assembler / debugger sidecars
*.sym
*.vs
*.lbl
*.mon
*.o
*.tmp

# OS metadata
.DS_Store
Thumbs.db
"""


@dataclass
class GitEnvironmentStatus:
    """Summary of local Git and GitHub CLI availability & author configuration."""

    git_available: bool = False
    git_version: str = ""
    gh_available: bool = False
    gh_authenticated: bool = False
    gh_username: Optional[str] = None
    user_name: str = ""
    user_email: str = ""

    @property
    def has_identity(self) -> bool:
        return bool(self.user_name.strip() and self.user_email.strip())

    def friendly_summary(self) -> str:
        if not self.git_available:
            return "Git is not installed yet — install Git from git-scm.com to enable GitHub uploads."
        parts = [self.git_version or "Git ready"]
        if self.gh_authenticated and self.gh_username:
            parts.append(f"GitHub: @{self.gh_username}")
        elif self.gh_available:
            parts.append("GitHub CLI installed (not signed in yet)")
        else:
            parts.append("Paste any GitHub repo URL to connect")
        return "  •  ".join(parts)


@dataclass
class GitFileChange:
    """Single modified, added, or deleted file in the working tree."""

    path: str
    status_code: str  # e.g. "M", "A", "D", "??", "R"
    friendly_status: str  # "New file", "Edited", "Deleted", "Renamed"
    staged: bool = False
    is_secret_risk: bool = False


@dataclass
class GitCommitEntry:
    """Human-readable summary of a recent saved commit."""

    short_hash: str
    author: str
    relative_time: str
    message: str


@dataclass
class GitRepoStatus:
    """Complete friendly snapshot of a project folder's Git & GitHub status."""

    folder: Path
    is_repo: bool = False
    root_dir: Optional[Path] = None
    branch: str = "main"
    remote_name: str = "origin"
    remote_url: str = ""
    web_url: Optional[str] = None
    has_upstream: bool = False
    ahead: int = 0
    behind: int = 0
    changes: List[GitFileChange] = field(default_factory=list)
    recent_commits: List[GitCommitEntry] = field(default_factory=list)
    branches: List[str] = field(default_factory=list)
    has_gitignore: bool = False
    has_uncommitted_env: bool = False
    is_studio_protected: bool = False
    ignored_enclosing_studio_repo: bool = False

    @property
    def has_remote(self) -> bool:
        return bool(self.remote_url.strip())

    @property
    def safe_changes(self) -> List[GitFileChange]:
        return [c for c in self.changes if not c.is_secret_risk]

    @property
    def repo_slug(self) -> str:
        if self.web_url and "github.com/" in self.web_url:
            return self.web_url.split("github.com/", 1)[1].strip("/")
        return self.remote_url or (self.root_dir.name if self.root_dir else self.folder.name)

    def friendly_headline(self) -> str:
        if self.is_studio_protected:
            return (
                "Protected: GitHub Sync only manages your C64 programs/games — not C64U Studio itself. "
                "Open a program or click 'Choose Folder...'."
            )
        if not self.is_repo:
            if self.ignored_enclosing_studio_repo:
                return (
                    f"'{self.folder.name}' does not have its own Git repo yet — "
                    "initialize Git here to track ONLY your C64 program (separate from C64U Studio)."
                )
            return "This folder is not connected to GitHub yet. Let's set it up in one click!"
        if not self.has_remote:
            return f"Local Git repo ready on branch '{self.branch}' — connect a GitHub repository to upload."
        n_chg = len(self.safe_changes)
        if n_chg == 0 and self.ahead == 0 and self.behind == 0:
            return f"Everything is saved and synced with GitHub ({self.repo_slug} • {self.branch})."
        bits: List[str] = []
        if n_chg == 1:
            bits.append("1 file ready to save & upload")
        elif n_chg > 1:
            bits.append(f"{n_chg} files ready to save & upload")
        if self.ahead > 0:
            bits.append(f"{self.ahead} local save(s) waiting to upload")
        if self.behind > 0:
            bits.append(f"{self.behind} new update(s) on GitHub to download")
        return " • ".join(bits)


@dataclass
class GitActionResult:
    """Plain-English outcome of any Git or GitHub operation."""

    ok: bool
    title: str
    message: str
    friendly_hint: str = ""
    stdout: str = ""
    stderr: str = ""
    web_url: Optional[str] = None


# ---------------------------------------------------------------------------
# Pure Helpers: URL Normalization, Error Translation, Commit Suggestions
# ---------------------------------------------------------------------------

def sanitize_remote_url(url: str) -> str:
    """Strip any embedded credentials from an HTTPS remote URL before displaying it."""
    u = (url or "").strip()
    return re.sub(r"^(https?://)[^/@\s]+@", r"\1", u, flags=re.IGNORECASE)


def remote_url_to_https_web_url(remote_url: str) -> Optional[str]:
    """Convert a GitHub SSH or HTTPS remote URL into a clickable browser URL."""
    u = sanitize_remote_url(remote_url)
    if not u:
        return None
    m_ssh = re.match(r"^git@github\.com:([^/]+/[^/]+?)(?:\.git)?$", u, flags=re.IGNORECASE)
    if m_ssh:
        return f"https://github.com/{m_ssh.group(1)}"
    m_ssh_proto = re.match(r"^ssh://git@github\.com/([^/]+/[^/]+?)(?:\.git)?$", u, flags=re.IGNORECASE)
    if m_ssh_proto:
        return f"https://github.com/{m_ssh_proto.group(1)}"
    m_https = re.match(r"^https?://(?:www\.)?github\.com/([^/]+/[^/]+?)(?:\.git)?/?$", u, flags=re.IGNORECASE)
    if m_https:
        return f"https://github.com/{m_https.group(1)}"
    return None


def normalize_github_remote_input(raw_input: str, default_owner: Optional[str] = None) -> str:
    """
    Accept a full GitHub HTTPS/SSH URL, a browser URL, or a short ``owner/repo``
    (or ``repo`` when ``default_owner`` is signed in) and return a valid remote URL.
    """
    raw = (raw_input or "").strip()
    if not raw:
        return ""
    # Local directory / bare repo path (useful for local remotes & testing)
    if raw.startswith(("/", "./", "../", "file://")) or re.match(r"^[A-Za-z]:[\\/]", raw):
        return raw
    if raw.startswith(("http://", "https://", "git@", "ssh://")):
        if "github.com" in raw.lower() and not raw.endswith(".git") and not raw.startswith("git@"):
            return raw.rstrip("/") + ".git"
        return raw
    # Short `owner/repo`
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw):
        slug = raw[:-4] if raw.endswith(".git") else raw
        return f"https://github.com/{slug}.git"
    # Bare `repo` when we know the signed-in GitHub username
    if default_owner and re.fullmatch(r"[A-Za-z0-9_.-]+", raw):
        slug = raw[:-4] if raw.endswith(".git") else raw
        return f"https://github.com/{default_owner}/{slug}.git"
    return raw


def translate_git_error(stderr: str, stdout: str = "") -> Tuple[str, str]:
    """
    Convert intimidating raw Git stderr/stdout into a calm ``(title, friendly_hint)`` pair.
    """
    combined = f"{stderr}\n{stdout}".strip()
    low = combined.lower()

    if "author identity unknown" in low or "please tell me who you are" in low:
        return (
            "Your Name & Email Are Needed",
            "Git tags every save with your name and email. Enter them in the Identity fields and try again!",
        )
    if "nothing to commit" in low or "working tree clean" in low:
        return (
            "Everything Is Already Saved",
            "There are no new file edits to commit right now.",
        )
    if "non-fast-forward" in low or "fetch first" in low or "failed to push some refs" in low or "[rejected]" in low:
        return (
            "GitHub Has Newer Updates First",
            "Someone (or another computer) uploaded newer changes to GitHub. Click 'Get Latest Changes (Pull)' first, then click 'Save & Upload' again.",
        )
    if "authentication failed" in low or "could not read username" in low or "permission denied (publickey)" in low or "403" in low or "401" in low:
        return (
            "GitHub Sign-In Needed",
            "GitHub could not verify your login. Click 'Sign In to GitHub' (uses GitHub CLI / browser) or make sure you have push access to this repository.",
        )
    if "repository not found" in low or "does not appear to be a git repository" in low:
        return (
            "Repository Not Found",
            "Double-check the GitHub repository URL or create a brand-new repository from the Setup panel.",
        )
    if "could not resolve host" in low or "unable to access" in low or "failed to connect" in low:
        return (
            "Cannot Reach GitHub",
            "Check your internet connection and try uploading again. Your local save is safe on your computer!",
        )
    if "conflict" in low or "merge conflict" in low:
        return (
            "File Conflict Needs Review",
            "Both your computer and GitHub edited the exact same lines of a file. Open the highlighted file in the editor, keep the lines you want, and upload again.",
        )
    if "not a git repository" in low:
        return (
            "Folder Is Not Set Up for Git Yet",
            "Click 'Start Git & Connect to GitHub' to set up version tracking for this project folder.",
        )
    if "already exists" in low and "remote" in low:
        return (
            "GitHub Link Already Exists",
            "This project is already linked to a GitHub URL. We'll update the existing link cleanly.",
        )

    first_line = next((ln.strip() for ln in combined.splitlines() if ln.strip()), "Git command did not complete.")
    return ("Git Needs Attention", first_line[:220])


def suggest_commit_message(changes: Sequence[GitFileChange]) -> str:
    """Generate a friendly, descriptive commit message from the currently changed files."""
    safe = [c for c in changes if not c.is_secret_risk]
    if not safe:
        return "Save progress"

    added = [Path(c.path).name for c in safe if c.friendly_status == "New file"]
    edited = [Path(c.path).name for c in safe if c.friendly_status == "Edited"]
    deleted = [Path(c.path).name for c in safe if c.friendly_status == "Deleted"]

    if len(safe) == 1:
        c = safe[0]
        fname = Path(c.path).name
        if c.friendly_status == "New file":
            return f"Add {fname}"
        if c.friendly_status == "Deleted":
            return f"Remove {fname}"
        return f"Update {fname}"

    if len(safe) == 2:
        names = [Path(c.path).name for c in safe]
        if len(added) == 2:
            return f"Add {names[0]} and {names[1]}"
        return f"Update {names[0]} and {names[1]}"

    if added and not edited and not deleted:
        return f"Add {len(added)} new files ({added[0]}, ...)"
    if edited and not added and not deleted:
        return f"Update {edited[0]} and {len(edited) - 1} other file(s)"
    return f"Save progress ({len(safe)} files updated)"


def _friendly_status_from_porcelain(xy: str) -> Tuple[str, bool]:
    """Translate 2-char `git status --porcelain` code into plain English + staged bool."""
    if xy == "??":
        return "New file", False
    x, y = xy[0], xy[1]
    staged = x not in (" ", "?")
    code = x if x != " " else y
    if code == "A":
        return "New file", staged
    if code == "D":
        return "Deleted", staged
    if code == "R":
        return "Renamed", staged
    if code == "U" or "U" in xy:
        return "Conflict", staged
    return "Edited", staged


def _is_secret_file(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    return name in SECRET_FILENAMES or name.endswith(".pem") or name.endswith(".key")


# ---------------------------------------------------------------------------
# Subprocess Runner (never blocks waiting for stdin)
# ---------------------------------------------------------------------------

def _run_cmd(
    cmd: Sequence[str],
    *,
    cwd: Optional[Union[Path, str]] = None,
    timeout: int = 45,
) -> Tuple[int, str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GCM_INTERACTIVE", "never")
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", "Operation timed out waiting for network response."
    except Exception as exc:
        return 1, "", str(exc)


# ---------------------------------------------------------------------------
# Main GitHubSyncManager Service
# ---------------------------------------------------------------------------

class GitHubSyncManager:
    """High-level, beginner-friendly Git & GitHub manager for C64U Studio."""

    def __init__(self, git_bin: Optional[str] = None, gh_bin: Optional[str] = None) -> None:
        self.git_bin = git_bin or shutil.which("git") or "git"
        self.gh_bin = gh_bin or shutil.which("gh") or "gh"

    def detect_environment(self, cwd: Optional[Union[Path, str]] = None) -> GitEnvironmentStatus:
        """Check whether Git and GitHub CLI (`gh`) are installed & configured."""
        status = GitEnvironmentStatus()

        rc, out, _ = _run_cmd([self.git_bin, "--version"], cwd=cwd, timeout=8)
        if rc == 0:
            status.git_available = True
            status.git_version = out.strip()
            rc_n, out_n, _ = _run_cmd([self.git_bin, "config", "--get", "user.name"], cwd=cwd, timeout=5)
            if rc_n == 0:
                status.user_name = out_n.strip()
            rc_e, out_e, _ = _run_cmd([self.git_bin, "config", "--get", "user.email"], cwd=cwd, timeout=5)
            if rc_e == 0:
                status.user_email = out_e.strip()

        if shutil.which(self.gh_bin) or Path(self.gh_bin).is_file():
            rc_g, _, _ = _run_cmd([self.gh_bin, "--version"], cwd=cwd, timeout=8)
            if rc_g == 0:
                status.gh_available = True
                rc_a, out_a, err_a = _run_cmd([self.gh_bin, "auth", "status"], cwd=cwd, timeout=10)
                if rc_a == 0:
                    status.gh_authenticated = True
                    m = re.search(r"Logged in to [^\s]+ account\s+([A-Za-z0-9_-]+)", out_a + "\n" + err_a, re.IGNORECASE)
                    if not m:
                        m = re.search(r"Logged in to [^\s]+ as\s+([A-Za-z0-9_-]+)", out_a + "\n" + err_a, re.IGNORECASE)
                    if m:
                        status.gh_username = m.group(1)

        return status

    def _studio_guard(self, folder: Union[Path, str]) -> Optional[GitActionResult]:
        """Refuse Git mutations targeting C64U Studio's own folder or internal source tree."""
        if is_studio_protected_folder(folder):
            return GitActionResult(
                ok=False,
                title="C64U Studio Folder Protected",
                message="GitHub Sync only manages the C64 programs and games you create — never C64U Studio itself.",
                friendly_hint="Open one of your C64 program files or click 'Choose Folder...' to pick a dedicated game/program folder.",
            )
        return None

    def inspect_repo(self, folder: Union[Path, str]) -> GitRepoStatus:
        """
        Inspect ``folder`` and return a friendly ``GitRepoStatus`` snapshot.

        Enforces strict isolation from C64U Studio's own Git repository:
        - Studio root / internal IDE folders are marked ``is_studio_protected=True`` and never exposed.
        - User program folders nested inside the Studio directory (e.g. ``game_dev/my_game``) never
          inherit the enclosing Studio ``.git`` repo; they must use their own per-program ``.git``.
        """
        target = Path(folder).resolve()
        if target.is_file():
            target = target.parent
        rep = GitRepoStatus(folder=target)

        if is_studio_protected_folder(target):
            rep.is_studio_protected = True
            return rep

        rc_top, out_top, _ = _run_cmd([self.git_bin, "rev-parse", "--show-toplevel"], cwd=target, timeout=8)
        if rc_top != 0 or not out_top.strip():
            return rep

        root = Path(out_top.strip()).resolve()
        if is_studio_repo_root(root):
            rep.ignored_enclosing_studio_repo = True
            return rep

        rep.is_repo = True
        rep.root_dir = root
        rep.has_gitignore = (root / ".gitignore").is_file()

        # Current branch (works even before initial commit)
        rc_br, out_br, _ = _run_cmd([self.git_bin, "symbolic-ref", "--short", "HEAD"], cwd=root, timeout=5)
        if rc_br == 0 and out_br.strip():
            rep.branch = out_br.strip()
        else:
            rc_br2, out_br2, _ = _run_cmd([self.git_bin, "rev-parse", "--abbrev-ref", "HEAD"], cwd=root, timeout=5)
            if rc_br2 == 0 and out_br2.strip():
                rep.branch = out_br2.strip()

        # Remote URL (prefer origin, fall back to first remote)
        rc_rem, out_rem, _ = _run_cmd([self.git_bin, "remote"], cwd=root, timeout=5)
        remotes = [r.strip() for r in out_rem.splitlines() if r.strip()] if rc_rem == 0 else []
        if remotes:
            rep.remote_name = "origin" if "origin" in remotes else remotes[0]
            rc_url, out_url, _ = _run_cmd([self.git_bin, "remote", "get-url", rep.remote_name], cwd=root, timeout=5)
            if rc_url == 0 and out_url.strip():
                rep.remote_url = sanitize_remote_url(out_url.strip())
                rep.web_url = remote_url_to_https_web_url(rep.remote_url)

        # Ahead / behind counts relative to upstream tracking branch
        rc_ab, out_ab, _ = _run_cmd(
            [self.git_bin, "rev-list", "--left-right", "--count", "@{u}...HEAD"],
            cwd=root,
            timeout=5,
        )
        if rc_ab == 0 and out_ab.strip():
            parts = out_ab.strip().split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                rep.has_upstream = True
                rep.behind = int(parts[0])
                rep.ahead = int(parts[1])

        # Working tree changes
        rc_st, out_st, _ = _run_cmd([self.git_bin, "status", "--porcelain=v1", "-uall"], cwd=root, timeout=10)
        if rc_st == 0:
            for line in out_st.splitlines():
                if len(line) < 4:
                    continue
                xy = line[:2]
                raw_path = line[3:].strip()
                if " -> " in raw_path:
                    raw_path = raw_path.split(" -> ", 1)[1].strip()
                raw_path = raw_path.strip('"')
                friendly, staged = _friendly_status_from_porcelain(xy)
                is_secret = _is_secret_file(raw_path)
                if is_secret:
                    rep.has_uncommitted_env = True
                rep.changes.append(
                    GitFileChange(
                        path=raw_path,
                        status_code=xy.strip() or "M",
                        friendly_status=friendly,
                        staged=staged,
                        is_secret_risk=is_secret,
                    )
                )

        # Recent commits (up to 20)
        rc_log, out_log, _ = _run_cmd(
            [self.git_bin, "log", "-n", "20", "--pretty=format:%h\t%an\t%cr\t%s"],
            cwd=root,
            timeout=8,
        )
        if rc_log == 0 and out_log.strip():
            for row in out_log.splitlines():
                cols = row.split("\t", 3)
                if len(cols) == 4:
                    rep.recent_commits.append(
                        GitCommitEntry(
                            short_hash=cols[0],
                            author=cols[1],
                            relative_time=cols[2],
                            message=cols[3],
                        )
                    )
            # If repo has commits & a remote but no upstream yet, count commits as ahead
            if not rep.has_upstream and rep.has_remote:
                rep.ahead = len(rep.recent_commits)

        # Local branches
        rc_b, out_b, _ = _run_cmd([self.git_bin, "branch", "--format=%(refname:short)"], cwd=root, timeout=5)
        if rc_b == 0 and out_b.strip():
            rep.branches = [b.strip() for b in out_b.splitlines() if b.strip()]
        elif rep.branch:
            rep.branches = [rep.branch]

        return rep

    def configure_identity(
        self,
        folder: Union[Path, str],
        name: str,
        email: str,
        *,
        scope: str = "local",
    ) -> GitActionResult:
        """Set Git author name & email (local to repo or global)."""
        if scope == "local":
            blocked = self._studio_guard(folder)
            if blocked is not None:
                return blocked
            st = self.inspect_repo(folder)
            if not st.is_repo or st.root_dir is None:
                return GitActionResult(
                    ok=False,
                    title="Initialize Program Git First",
                    message="Start Git in your program folder first before saving a per-project identity.",
                )
            cwd_target: Union[Path, str] = st.root_dir
        else:
            cwd_target = folder
        clean_name = name.strip()
        clean_email = email.strip()
        if not clean_name or not clean_email:
            return GitActionResult(
                ok=False,
                title="Name & Email Required",
                message="Please enter both your name and email address so GitHub can credit your saves.",
            )
        flag = "--global" if scope == "global" else "--local"
        rc1, out1, err1 = _run_cmd([self.git_bin, "config", flag, "user.name", clean_name], cwd=cwd_target)
        rc2, out2, err2 = _run_cmd([self.git_bin, "config", flag, "user.email", clean_email], cwd=cwd_target)
        if rc1 == 0 and rc2 == 0:
            return GitActionResult(
                ok=True,
                title="Author Saved",
                message=f"Git will label your saves as {clean_name} <{clean_email}>.",
            )
        title, hint = translate_git_error(err1 + "\n" + err2, out1 + "\n" + out2)
        return GitActionResult(ok=False, title=title, message=hint, stderr=err1 + err2)

    def ensure_c64_gitignore(self, folder: Union[Path, str]) -> Path:
        """Create a safe C64U Studio ``.gitignore`` if one does not already exist."""
        target = Path(folder).resolve()
        if target.is_file():
            target = target.parent
        if is_studio_protected_folder(target):
            raise PermissionError(
                "Refusing to modify .gitignore inside C64U Studio's own folder; select your C64 program folder instead."
            )
        gi = target / ".gitignore"
        if not gi.exists():
            gi.write_text(DEFAULT_C64_GITIGNORE, encoding="utf-8")
        return gi

    def init_repository(
        self,
        folder: Union[Path, str],
        *,
        create_gitignore: bool = True,
        default_branch: str = "main",
    ) -> GitActionResult:
        """Initialize a new Git repository in ``folder`` on branch ``main``."""
        blocked = self._studio_guard(folder)
        if blocked is not None:
            return blocked
        target = Path(folder).resolve()
        if target.is_file():
            target = target.parent
        target.mkdir(parents=True, exist_ok=True)

        rc, out, err = _run_cmd([self.git_bin, "init", "-b", default_branch], cwd=target)
        if rc != 0:
            # Older Git fallback without `-b`
            rc, out, err = _run_cmd([self.git_bin, "init"], cwd=target)
            if rc == 0:
                _run_cmd([self.git_bin, "symbolic-ref", "HEAD", f"refs/heads/{default_branch}"], cwd=target)

        if rc != 0:
            title, hint = translate_git_error(err, out)
            return GitActionResult(ok=False, title=title, message=hint, stdout=out, stderr=err)

        if create_gitignore:
            self.ensure_c64_gitignore(target)

        return GitActionResult(
            ok=True,
            title="Git Started!",
            message=f"Initialized Git repository in {target.name} (branch '{default_branch}')"
            + (" with a safe C64 .gitignore." if create_gitignore else "."),
            stdout=out,
        )

    def connect_remote(
        self,
        folder: Union[Path, str],
        remote_url: str,
        *,
        remote_name: str = "origin",
        default_owner: Optional[str] = None,
    ) -> GitActionResult:
        """Connect (or update) the GitHub repository URL for this project."""
        blocked = self._studio_guard(folder)
        if blocked is not None:
            return blocked
        url = normalize_github_remote_input(remote_url, default_owner=default_owner)
        if not url:
            return GitActionResult(
                ok=False,
                title="Repository URL Needed",
                message="Please paste a GitHub repository URL (for example: https://github.com/you/my-c64-game).",
            )

        status = self.inspect_repo(folder)
        root = status.root_dir or Path(folder).resolve()
        if not status.is_repo:
            init_res = self.init_repository(root)
            if not init_res.ok:
                return init_res

        rc_check, _, _ = _run_cmd([self.git_bin, "remote", "get-url", remote_name], cwd=root)
        if rc_check == 0:
            rc, out, err = _run_cmd([self.git_bin, "remote", "set-url", remote_name, url], cwd=root)
        else:
            rc, out, err = _run_cmd([self.git_bin, "remote", "add", remote_name, url], cwd=root)

        if rc != 0:
            title, hint = translate_git_error(err, out)
            return GitActionResult(ok=False, title=title, message=hint, stdout=out, stderr=err)

        web = remote_url_to_https_web_url(url)
        return GitActionResult(
            ok=True,
            title="Connected to GitHub!",
            message=f"Linked '{remote_name}' to {sanitize_remote_url(url)}.",
            friendly_hint="You can now click 'Save & Upload to GitHub' whenever you want to back up your code.",
            web_url=web,
        )

    def create_github_repo_via_gh(
        self,
        folder: Union[Path, str],
        repo_name: str,
        *,
        private: bool = False,
        description: str = "Created with C64U Studio for Commodore 64 Ultimate",
    ) -> GitActionResult:
        """Create a brand-new GitHub repository using the signed-in ``gh`` CLI and link ``origin``."""
        blocked = self._studio_guard(folder)
        if blocked is not None:
            return blocked
        clean_name = re.sub(r"[^A-Za-z0-9_.-]+", "-", repo_name.strip()).strip("-")
        if not clean_name:
            return GitActionResult(
                ok=False,
                title="Repository Name Needed",
                message="Give your new GitHub repository a short name like 'my-c64-game'.",
            )

        status = self.inspect_repo(folder)
        root = status.root_dir or Path(folder).resolve()
        if not status.is_repo:
            init_res = self.init_repository(root)
            if not init_res.ok:
                return init_res

        vis_flag = "--private" if private else "--public"
        cmd = [
            self.gh_bin,
            "repo",
            "create",
            clean_name,
            vis_flag,
            "--source",
            str(root),
            "--remote",
            "origin",
        ]
        if description.strip():
            cmd.extend(["--description", description.strip()])

        rc, out, err = _run_cmd(cmd, cwd=root, timeout=60)
        if rc != 0:
            title, hint = translate_git_error(err, out)
            return GitActionResult(ok=False, title=title, message=hint, stdout=out, stderr=err)

        new_status = self.inspect_repo(root)
        web = new_status.web_url or remote_url_to_https_web_url(out.strip())
        vis_word = "Private" if private else "Public"
        return GitActionResult(
            ok=True,
            title="GitHub Repository Created!",
            message=f"Created {vis_word} repository '{clean_name}' on GitHub and linked it to this project.",
            friendly_hint="Click 'Save & Upload to GitHub' to publish your files now.",
            stdout=out,
            web_url=web,
        )

    def save_and_upload(
        self,
        folder: Union[Path, str],
        message: str,
        *,
        files: Optional[Sequence[str]] = None,
        push: bool = True,
        remote_name: Optional[str] = None,
    ) -> GitActionResult:
        """
        Friendly 1-step Save & Upload:
          1. Stages selected files (or all non-secret changed files).
          2. Creates a commit with ``message`` (if there are staged changes).
          3. Pushes to GitHub (automatically setting upstream ``-u`` on first upload).
        """
        blocked = self._studio_guard(folder)
        if blocked is not None:
            return blocked
        status = self.inspect_repo(folder)
        if not status.is_repo or status.root_dir is None:
            return GitActionResult(
                ok=False,
                title="Folder Not Initialized",
                message="Start Git and connect a GitHub repository first before uploading.",
            )
        if is_studio_repo_root(status.root_dir):
            return self._studio_guard(status.root_dir) or GitActionResult(
                ok=False,
                title="C64U Studio Folder Protected",
                message="Refusing to commit or upload C64U Studio's own repository.",
            )
        root = status.root_dir
        rem = remote_name or status.remote_name or "origin"

        # Determine which files to stage (skipping .env / secrets unless explicitly selected)
        if files is not None:
            to_stage = [f for f in files if f.strip()]
        else:
            to_stage = [c.path for c in status.safe_changes]

        if to_stage:
            rc_add, out_add, err_add = _run_cmd([self.git_bin, "add", "--", *to_stage], cwd=root)
            if rc_add != 0:
                title, hint = translate_git_error(err_add, out_add)
                return GitActionResult(ok=False, title=title, message=hint, stdout=out_add, stderr=err_add)

        # Check if anything is staged for commit
        rc_diff, _, _ = _run_cmd([self.git_bin, "diff", "--cached", "--quiet"], cwd=root)
        committed = False
        commit_msg = message.strip() or suggest_commit_message(status.safe_changes)

        if rc_diff != 0:  # Staged changes exist
            rc_cm, out_cm, err_cm = _run_cmd([self.git_bin, "commit", "-m", commit_msg], cwd=root)
            if rc_cm != 0:
                title, hint = translate_git_error(err_cm, out_cm)
                return GitActionResult(ok=False, title=title, message=hint, stdout=out_cm, stderr=err_cm)
            committed = True

        if not push:
            if committed:
                return GitActionResult(
                    ok=True,
                    title="Saved Locally!",
                    message=f'Saved "{commit_msg}" to your local Git history.',
                    friendly_hint="Whenever you're ready, click 'Save & Upload to GitHub' to share it online.",
                    web_url=status.web_url,
                )
            return GitActionResult(
                ok=True,
                title="Already Up to Date",
                message="No new changes needed saving.",
                web_url=status.web_url,
            )

        # Push to GitHub (if remote exists)
        if not status.has_remote:
            return GitActionResult(
                ok=False,
                title="Saved Locally — Connect GitHub to Upload",
                message=(
                    f'Saved "{commit_msg}" locally, but no GitHub repository is linked yet.'
                    if committed
                    else "No GitHub repository is linked yet."
                ),
                friendly_hint="Create a GitHub repo or paste your repo URL in the Setup tab, then click Upload again.",
            )

        if not committed and status.ahead == 0 and not status.recent_commits:
            return GitActionResult(
                ok=True,
                title="Nothing to Upload",
                message="There are no new file changes or local saves to upload yet.",
                web_url=status.web_url,
            )

        push_cmd = (
            [self.git_bin, "push", rem, status.branch]
            if status.has_upstream
            else [self.git_bin, "push", "-u", rem, status.branch]
        )
        rc_p, out_p, err_p = _run_cmd(push_cmd, cwd=root, timeout=60)
        if rc_p != 0:
            title, hint = translate_git_error(err_p, out_p)
            extra = " (Your commit IS safely saved locally!)" if committed else ""
            return GitActionResult(
                ok=False,
                title=title,
                message=f"{hint}{extra}",
                stdout=out_p,
                stderr=err_p,
                web_url=status.web_url,
            )

        return GitActionResult(
            ok=True,
            title="Uploaded to GitHub!",
            message=(
                f'Saved "{commit_msg}" and uploaded to {status.repo_slug} ({status.branch}).'
                if committed
                else f"Uploaded your saved commits to {status.repo_slug} ({status.branch})."
            ),
            friendly_hint="Your code is safely backed up on GitHub.",
            stdout=out_p,
            stderr=err_p,
            web_url=status.web_url,
        )

    def pull_latest(self, folder: Union[Path, str], *, remote_name: Optional[str] = None) -> GitActionResult:
        """Safely download latest changes from GitHub using ``--rebase --autostash``."""
        blocked = self._studio_guard(folder)
        if blocked is not None:
            return blocked
        status = self.inspect_repo(folder)
        if not status.is_repo or status.root_dir is None:
            return GitActionResult(ok=False, title="Not a Git Repository", message="Initialize or open a Git project first.")
        if not status.has_remote:
            return GitActionResult(ok=False, title="No GitHub Repo Connected", message="Connect a GitHub repository URL first.")

        rem = remote_name or status.remote_name or "origin"
        cmd = (
            [self.git_bin, "pull", "--rebase", "--autostash"]
            if status.has_upstream
            else [self.git_bin, "pull", "--rebase", "--autostash", rem, status.branch]
        )
        rc, out, err = _run_cmd(cmd, cwd=status.root_dir, timeout=60)
        if rc != 0:
            title, hint = translate_git_error(err, out)
            return GitActionResult(ok=False, title=title, message=hint, stdout=out, stderr=err)

        already = "already up to date" in (out + err).lower()
        return GitActionResult(
            ok=True,
            title="Already Up to Date!" if already else "Downloaded Latest Changes!",
            message=(
                "Your computer already has the latest code from GitHub."
                if already
                else f"Synced latest changes from {status.repo_slug} ({status.branch})."
            ),
            stdout=out,
            web_url=status.web_url,
        )

    def get_file_diff(self, folder: Union[Path, str], rel_path: str) -> str:
        """Return a clean diff preview (or file preview for untracked new files)."""
        status = self.inspect_repo(folder)
        if not status.is_repo or status.root_dir is None:
            return ""
        root = status.root_dir
        full = root / rel_path

        # Check tracked diff first (both unstaged and staged)
        rc, out, _ = _run_cmd([self.git_bin, "diff", "HEAD", "--", rel_path], cwd=root, timeout=8)
        if rc == 0 and out.strip():
            return out
        rc2, out2, _ = _run_cmd([self.git_bin, "diff", "--", rel_path], cwd=root, timeout=8)
        if rc2 == 0 and out2.strip():
            return out2

        # Untracked new file: show clean `+` preview of first 120 lines
        if full.is_file():
            try:
                raw = full.read_text(encoding="utf-8", errors="replace").splitlines()
                header = f"+++ New file: {rel_path} ({len(raw)} lines)\n"
                preview = "\n".join(f"+ {ln}" for ln in raw[:120])
                if len(raw) > 120:
                    preview += f"\n... ({len(raw) - 120} more lines)"
                return header + preview
            except Exception:
                return f"(Binary or unreadable file: {rel_path})"
        return f"(File removed or no diff available: {rel_path})"

    def create_and_switch_branch(self, folder: Union[Path, str], branch_name: str) -> GitActionResult:
        """Create and switch to a new safe branch (e.g. ``try-new-level``)."""
        blocked = self._studio_guard(folder)
        if blocked is not None:
            return blocked
        clean = re.sub(r"[^A-Za-z0-9._/-]+", "-", branch_name.strip()).strip("-/")
        if not clean:
            return GitActionResult(ok=False, title="Branch Name Needed", message="Enter a short branch name like 'try-new-music'.")
        status = self.inspect_repo(folder)
        if not status.is_repo or status.root_dir is None:
            return GitActionResult(ok=False, title="Not a Git Repository", message="Start Git in this folder first.")
        rc, out, err = _run_cmd([self.git_bin, "checkout", "-b", clean], cwd=status.root_dir)
        if rc != 0:
            title, hint = translate_git_error(err, out)
            return GitActionResult(ok=False, title=title, message=hint, stderr=err)
        return GitActionResult(
            ok=True,
            title=f"Switched to New Branch '{clean}'",
            message=f"You're now working safely on '{clean}' — your '{status.branch}' branch stays untouched.",
        )

    def switch_branch(self, folder: Union[Path, str], branch_name: str) -> GitActionResult:
        """Switch to an existing local branch."""
        blocked = self._studio_guard(folder)
        if blocked is not None:
            return blocked
        status = self.inspect_repo(folder)
        if not status.is_repo or status.root_dir is None:
            return GitActionResult(ok=False, title="Not a Git Repository", message="Start Git in this folder first.")
        rc, out, err = _run_cmd([self.git_bin, "checkout", branch_name.strip()], cwd=status.root_dir)
        if rc != 0:
            title, hint = translate_git_error(err, out)
            return GitActionResult(ok=False, title=title, message=hint, stderr=err)
        return GitActionResult(
            ok=True,
            title=f"Switched to '{branch_name.strip()}'",
            message=f"Active branch is now '{branch_name.strip()}'.",
        )

    def undo_last_unpushed_commit(self, folder: Union[Path, str]) -> GitActionResult:
        """
        Safely undo the last local commit ONLY if it has not been uploaded to GitHub yet.
        Uses ``git reset --soft HEAD~1`` so all file edits remain completely intact!
        """
        blocked = self._studio_guard(folder)
        if blocked is not None:
            return blocked
        status = self.inspect_repo(folder)
        if not status.is_repo or status.root_dir is None:
            return GitActionResult(ok=False, title="Not a Git Repository", message="No local Git history found.")
        if not status.recent_commits:
            return GitActionResult(ok=False, title="No Saves to Undo", message="There are no saved commits yet.")
        if status.has_remote and status.has_upstream and status.ahead <= 0:
            return GitActionResult(
                ok=False,
                title="Already Uploaded to GitHub",
                message="Your last save is already on GitHub, so Undo is disabled to keep your shared history safe.",
            )
        if len(status.recent_commits) == 1:
            return GitActionResult(
                ok=False,
                title="Cannot Undo Very First Save",
                message="Make an edit and save a new commit instead — your first commit anchors the branch.",
            )
        rc, out, err = _run_cmd([self.git_bin, "reset", "--soft", "HEAD~1"], cwd=status.root_dir)
        if rc != 0:
            title, hint = translate_git_error(err, out)
            return GitActionResult(ok=False, title=title, message=hint, stderr=err)
        return GitActionResult(
            ok=True,
            title="Undid Last Local Save",
            message="Your last unpushed commit was undone — all of your file edits are still safely kept in the editor!",
        )
