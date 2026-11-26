"""The gates a task must pass, cheapest first: scope (which files), budget (how much), tests (does it work - and did tests actually run)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import runner


def _glob_re(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$", re.I)            # case-insensitive on purpose: '.GitHub/' must not slip past '.github/**' on Windows/macOS


def matches(path: str, patterns: list[str]) -> bool:
    return any(_glob_re(p).match(path) for p in patterns)


def scope_violations(files: list[str], allow: list[str], deny: list[str], protected: list[str]) -> list[str]:
    """Why each touched path is not allowed. Empty list = in scope. Deleting a file counts as touching it."""
    bad = []
    for f in files:
        parts = f.replace("\\", "/").split("/")
        if f.startswith(("/", "\\")) or ".." in parts or ":" in parts[0]:
            bad.append(f"{f}: outside the repository")
        elif matches(f, protected):
            bad.append(f"{f}: protected path")
        elif matches(f, deny):
            bad.append(f"{f}: denied for this agent")
        elif not matches(f, allow):
            bad.append(f"{f}: outside the agent's allowed scope")
    return bad


def budget_violations(n_files: int, n_lines: int, max_files: int, max_lines: int) -> list[str]:
    bad = []
    if n_files > max_files:
        bad.append(f"{n_files} files changed, budget is {max_files}")
    if n_lines > max_lines:
        bad.append(f"{n_lines} lines changed, budget is {max_lines}")
    return bad


@dataclass
class TestResult:
    status: str            # passed | failed | no_tests | timeout | error
    count: int | None
    code: int | None
    tail: str


def parse_count(output: str, patterns: list[str]) -> int | None:
    for pat in patterns:
        found = re.findall(pat, output)
        if found:
            last = found[-1]
            return int(last if isinstance(last, str) else last[0])
    return None


def run_tests(cmd: list[str], cwd: Path, timeout: int, min_tests: int, patterns: list[str], env: dict[str, str], log: Path) -> TestResult:
    """Exit code 0 is NOT enough. A run that exits 0 but reports fewer than `min_tests` passed tests is `no_tests` and blocks the task -
    the classic failure of an agent saying 'tests passed' because a script exited cleanly without running a single test."""
    r = runner.run(cmd, cwd, timeout, env, log)
    full = log.read_text(encoding="utf-8", errors="replace") if log.exists() else r.tail
    count = parse_count(full, patterns)
    if r.status == "timeout":
        return TestResult("timeout", count, None, r.tail)
    if r.status == "missing":
        return TestResult("error", None, None, r.tail)
    if r.status == "failed":
        return TestResult("failed", count, r.code, r.tail)
    if count is None or count < min_tests:
        return TestResult("no_tests", count, r.code, r.tail)
    return TestResult("passed", count, r.code, r.tail)
