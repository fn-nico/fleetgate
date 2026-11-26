"""Unit tests for the pure parts: glob matching, scope/budget rules, test-count parsing, the audit chain."""
import pytest

from fleetgate import gates
from fleetgate.audit import AuditLog

PROTECTED = [".git/**", ".github/**", "**/.env", "**/.env.*"]


@pytest.mark.parametrize("path,pattern,expected", [
    ("src/a.py", "src/**", True), ("src/x/y/a.py", "src/**", True), ("src", "src/**", False),
    ("a.py", "**/*.py", True), ("x/y/a.py", "**/*.py", True), ("a.txt", "**/*.py", False),
    ("a.py", "*.py", True), ("x/a.py", "*.py", False),                       # '*' never crosses a directory
    (".env", "**/.env", True), ("deep/dir/.env", "**/.env", True), (".env.local", "**/.env.*", True),
    ("a.py", "?.py", True), ("ab.py", "?.py", False),
    ("SRC/A.PY", "src/**", True),                                              # case-insensitive on purpose
    ("a+b.py", "a+b.py", True),                                                # regex metacharacters are literal
])
def test_glob_matching(path, pattern, expected):
    assert gates.matches(path, [pattern]) is expected


def test_scope_rules_in_priority_order():
    allow = ["src/**"]
    assert gates.scope_violations(["src/a.py"], allow, [], PROTECTED) == []
    assert "allowed scope" in gates.scope_violations(["docs/a.md"], allow, [], PROTECTED)[0]
    assert "protected" in gates.scope_violations([".github/workflows/x.yml"], ["**"], [], PROTECTED)[0]
    assert "denied" in gates.scope_violations(["src/secret/k"], allow, ["src/secret/**"], PROTECTED)[0]
    assert "protected" in gates.scope_violations(["src/.env"], allow, [], PROTECTED)[0]      # protected is checked before allow


@pytest.mark.parametrize("path", ["../outside.txt", "a/../../b", "/etc/passwd", "C:/Windows/x", "\\\\server\\share\\x"])
def test_paths_outside_the_repo_are_refused(path):
    assert "outside the repository" in gates.scope_violations([path], ["**"], [], [])[0]


def test_budget_boundaries():
    assert gates.budget_violations(3, 100, 3, 100) == []                        # exactly at the limit is fine
    assert len(gates.budget_violations(4, 101, 3, 100)) == 2


@pytest.mark.parametrize("out,expected", [
    ("....\n12 passed in 0.5s", 12), ("1 failed, 7 passed in 1s", 7), ("Ran 5 tests in 0.1s\nOK", 5),
    ("Tests:       2 failed, 9 passed, 11 total", 9), ("no tests ran in 0.01s", None), ("", None),
    ("3 passed\n...later...\n8 passed", 8),                                    # the last report wins
])
def test_parse_count(out, expected):
    assert gates.parse_count(out, [r"(\d+) passed", r"Ran (\d+) tests?", r"Tests:\s+(?:\d+ failed, )?(\d+) passed"]) == expected


def test_audit_chain(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    assert log.verify() == (True, "")                                          # an empty log is valid
    for i in range(5):
        log.write("step", f"t{i}", n=i)
    assert log.verify() == (True, "") and len(log.events()) == 5
    p = tmp_path / "a.jsonl"
    lines = p.read_text(encoding="utf-8").splitlines()
    p.write_text("\n".join(lines[:2] + lines[3:]) + "\n", encoding="utf-8")
    assert "chain broken" in log.verify()[1]
    p.write_text("\n".join(reversed(lines)) + "\n", encoding="utf-8")
    assert log.verify()[0] is False
