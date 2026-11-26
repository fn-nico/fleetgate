"""Four scripted 'agents' work in parallel on a throw-away repo. Each one makes a typical agent mistake - or does the job.

    python examples/demo.py

Nothing outside a temporary directory is touched.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fleetgate import Fleet, Task, load_config  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "fake_agent.py")


def sh(repo, *a):
    return subprocess.run(["git", *a], cwd=str(repo), capture_output=True, text=True, encoding="utf-8").stdout.strip()


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "project"
        (repo / "tests").mkdir(parents=True)
        (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (repo / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n", encoding="utf-8")
        (repo / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
        (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
        (repo / ".github" / "workflows").mkdir(parents=True)
        (repo / ".github" / "workflows" / "tests.yml").write_text("name: tests\n", encoding="utf-8")
        sh(repo, "init", "-b", "main")
        sh(repo, "add", "-A")
        sh(repo, "-c", "user.name=demo", "-c", "user.email=demo@localhost", "commit", "-m", "base")

        (repo / "fleet.json").write_text(json.dumps({
            "repo": ".", "base": "main", "test_command": [sys.executable, "-m", "pytest", "-q"],
            "agents": {"builder": {"command": [sys.executable, FAKE, "{task_file}"], "timeout_s": 4, "allow": ["calc.py", "tests/**"], "max_files": 3}}}), encoding="utf-8")
        fleet = Fleet(load_config(repo / "fleet.json"))

        test = lambda body: {"tests/test_new.py": f"def test_new():\n    {body}\n"}                       # noqa: E731
        tasks = [
            Task("good-feature", "builder", "add a test", {"writes": test("assert True")}),
            Task("edits-the-ci", "builder", "'speed up' the pipeline", {"writes": {".github/workflows/tests.yml": "name: tests\non: []\n"}}),
            Task("broken-test", "builder", "add a test", {"writes": test("assert 1 == 2")}),
            Task("never-finishes", "builder", "think harder", {"sleep": 60}),
        ]
        print("== run (4 agents in parallel, one worktree each) ==")
        res = fleet.run(tasks, jobs=4)
        for t in tasks:
            rec = fleet.get(t.id)
            print(f"  {t.id:<15} {rec['status']:<14} {(rec.get('reason') or '')[:78]}")
        assert res == {"good-feature": "ready", "edits-the-ci": "rejected", "broken-test": "tests_failed", "never-finishes": "agent_timeout"}

        print("\n== review: only the task that passed every gate can be approved ==")
        try:
            fleet.approve("good-feature", "builder")
        except Exception as e:                                                                              # noqa: BLE001
            print("  self-approval refused:", e)
        fleet.approve("good-feature", "nico")
        print("  good-feature approved by nico")

        print("\n== merge (into fleet/integration, never into main) ==")
        print("  ", fleet.merge())
        print("   main is still", sh(repo, "rev-parse", "--short", "main"), "| integration has", sh(repo, "rev-list", "--count", "fleet/integration"), "commits")
        ok, why = fleet.verify_audit()
        print("\n== audit chain:", "intact" if ok else f"BROKEN ({why})")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
