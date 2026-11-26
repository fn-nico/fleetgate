"""Thin wrapper around the git CLI. argv lists only (no shell), so nothing a task or an agent writes can become a command."""
from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


def git(repo: str | Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-c", "core.quotepath=off", "-c", "core.autocrlf=false", *args], cwd=str(repo), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed ({r.returncode}): {(r.stderr or r.stdout).strip()[:400]}")
    return r


def rev(repo, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").stdout.strip()


def branch_exists(repo, name: str) -> bool:
    return git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}", check=False).returncode == 0


def ensure_excluded(repo, pattern: str) -> None:
    """Keep the orchestrator's own directory out of `git status` without touching the tracked .gitignore."""
    common = Path(git(repo, "rev-parse", "--git-common-dir").stdout.strip())
    common = common if common.is_absolute() else Path(repo) / common
    ex = common / "info" / "exclude"
    ex.parent.mkdir(parents=True, exist_ok=True)
    current = ex.read_text(encoding="utf-8") if ex.exists() else ""
    if pattern not in current.splitlines():
        ex.write_text(current + ("" if current.endswith("\n") or not current else "\n") + pattern + "\n", encoding="utf-8")


def worktree_add(repo, path: Path, branch: str, start: str, new_branch: bool = True) -> None:
    if new_branch:
        git(repo, "worktree", "add", "-b", branch, str(path), start)
    else:
        git(repo, "worktree", "add", str(path), branch)


def worktree_remove(repo, path: Path) -> None:
    git(repo, "worktree", "remove", "--force", str(path), check=False)


def delete_branch(repo, branch: str) -> None:
    git(repo, "branch", "-D", branch, check=False)


def stage_all(wt) -> list[str]:
    """Stage everything the agent left in its worktree and return the staged paths (renames split into delete + add, so both sides are checked)."""
    git(wt, "add", "-A")
    out = git(wt, "diff", "--cached", "--name-only", "-z", "--no-renames").stdout
    return [p for p in out.split("\0") if p]


def numstat(wt) -> int:
    """Total changed lines (added + removed) in the staged diff; binary files count as 1000 so they can never sneak under a line budget."""
    total = 0
    for line in git(wt, "diff", "--cached", "--numstat", "--no-renames").stdout.splitlines():
        a, d, *_ = line.split("\t")
        total += 1000 if a == "-" else int(a) + int(d)
    return total


def commit_all(wt, message: str) -> str:
    git(wt, "-c", "user.name=fleetgate", "-c", "user.email=fleetgate@localhost", "commit", "--no-verify", "-m", message)
    return rev(wt, "HEAD")


def merge_no_ff(wt, branch: str, message: str) -> bool:
    """True = merged; False = conflict (the merge is aborted, the integration worktree is left exactly as before)."""
    r = git(wt, "-c", "user.name=fleetgate", "-c", "user.email=fleetgate@localhost", "merge", "--no-ff", "--no-verify", "-m", message, branch, check=False)
    if r.returncode == 0:
        return True
    git(wt, "merge", "--abort", check=False)
    return False


def reset_hard(wt, ref: str) -> None:
    git(wt, "reset", "--hard", ref)


def diff_stat(repo, base: str, head: str) -> str:
    return git(repo, "diff", "--stat", f"{base}..{head}").stdout.strip()
