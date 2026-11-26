import json
import subprocess
import sys
from pathlib import Path

import pytest

from fleetgate import Fleet, Task, load_config

FAKE = str(Path(__file__).resolve().parents[1] / "examples" / "fake_agent.py")


def sh(repo, *a):
    r = subprocess.run(["git", *a], cwd=str(repo), capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, (a, r.stderr)
    return r.stdout.strip()


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "project"
    (r / "tests").mkdir(parents=True)
    (r / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (r / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n", encoding="utf-8")
    (r / "tests" / "test_flags.py").write_text("from pathlib import Path\n\n\ndef test_not_both_flags():\n    assert not (Path('a.flag').exists() and Path('b.flag').exists())\n", encoding="utf-8")
    (r / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
    (r / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")   # fleetgate relies on .gitignore for build artefacts, like any git workflow
    (r / ".github" / "workflows").mkdir(parents=True)
    (r / ".github" / "workflows" / "tests.yml").write_text("name: tests\n", encoding="utf-8")
    sh(r, "init", "-b", "main")
    sh(r, "add", "-A")
    sh(r, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "base")
    return r


def make_cfg(repo, agents=None, **over):
    agents = agents or {"builder": {}}
    cfg = {"repo": ".", "base": "main", "test_command": [sys.executable, "-m", "pytest", "-q"], "test_timeout_s": 120,
           "agents": {n: {"command": [sys.executable, FAKE, "{task_file}"], "timeout_s": 60, **a} for n, a in agents.items()}, **over}
    p = repo / "fleet.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return load_config(p)


@pytest.fixture()
def mk(repo):
    def _mk(agents=None, **over):
        return Fleet(make_cfg(repo, agents, **over))
    return _mk


def task(tid, agent="builder", **extra):
    return Task(id=tid, agent=agent, prompt=f"do {tid}", extra=extra)


def new_test_file(name, body="assert True"):
    return {f"tests/test_{name}.py": f"def test_{name}():\n    {body}\n"}
