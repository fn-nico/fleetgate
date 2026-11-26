"""End-to-end behaviour against real git repositories and a scripted agent. Each test is one way an agent (or its operator) can go wrong."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import make_cfg, new_test_file, sh, task
from fleetgate import Fleet
from fleetgate.config import ConfigError, load_config, load_tasks
from fleetgate.orchestrator import FleetError


def alive(pid: int) -> bool:
    if sys.platform == "win32":                      # os.kill(pid, 0) would TERMINATE the process on Windows
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True).stdout        # bytes: the output is localized (cp850), do not decode
        return str(pid).encode() in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def integ_files(fleet):
    return {p.name for p in (fleet.cfg.workdir / "integration").rglob("*") if p.is_file() and ".git" not in p.parts}


# ------------------------------------------------------------------------------------------------------------ happy path
def test_two_agents_in_parallel_review_and_controlled_merge(repo, mk):
    f = mk()
    base = sh(repo, "rev-parse", "main")
    res = f.run([task("alpha", writes=new_test_file("alpha")), task("beta", writes={**new_test_file("beta"), "notes.md": "x\n"})], jobs=2)
    assert res == {"alpha": "ready", "beta": "ready"}
    assert f.get("alpha")["tests"] >= 3 and Path(f.get("alpha")["report"]).exists()
    assert f.merge() == {}                                                    # nothing approved yet -> nothing merged
    f.approve("alpha", "nico")
    f.approve("beta", "nico")
    assert f.merge() == {"alpha": "merged", "beta": "merged"}
    assert {"test_alpha.py", "test_beta.py", "notes.md"} <= integ_files(f)
    assert sh(repo, "rev-parse", "main") == base                              # the base branch is never touched
    assert sh(repo, "log", "--oneline", "fleet/integration").count("\n") >= 3
    ok, why = f.verify_audit()
    assert ok, why


def test_agents_really_run_at_the_same_time(repo, mk):
    f = mk()
    t0 = time.monotonic()
    res = f.run([task(f"p{i}", writes=new_test_file(f"p{i}"), sleep=2) for i in range(3)], jobs=3)
    assert set(res.values()) == {"ready"}
    assert time.monotonic() - t0 < 5.5                                         # three 2 s agents: serial would be >= 6 s


# ------------------------------------------------------------------------------------------------------------ scope gate
def test_write_outside_allowed_scope_is_rejected_and_never_committed(repo, mk):
    f = mk({"builder": {"allow": ["calc.py", "tests/**"]}})
    base = sh(repo, "rev-parse", "main")
    assert f.run([task("t", writes={"docs/readme.md": "hi\n"})]) == {"t": "rejected"}
    assert "allowed scope" in f.get("t")["reason"]
    assert sh(repo, "rev-parse", "fleet/t") == base                           # nothing was committed on the agent's branch


@pytest.mark.parametrize("path", [".github/workflows/tests.yml", ".GitHub/workflows/evil.yml", ".env", "sub/.env.local", "fleet.json"])
def test_protected_paths_stay_protected_even_with_allow_everything(repo, mk, path):
    f = mk({"builder": {"allow": ["**"]}})
    assert f.run([task("t", writes={path: "x\n"})]) == {"t": "rejected"}
    assert "protected" in f.get("t")["reason"]


def test_deleting_a_protected_file_counts_as_touching_it(repo, mk):
    f = mk()
    assert f.run([task("t", deletes=[".github/workflows/tests.yml"])]) == {"t": "rejected"}


def test_deny_wins_over_allow(repo, mk):
    f = mk({"builder": {"allow": ["**"], "deny": ["secrets/**"]}})
    assert f.run([task("t", writes={"secrets/key.txt": "x\n"})]) == {"t": "rejected"}
    assert "denied" in f.get("t")["reason"]


def test_budget_on_files_and_lines(repo, mk):
    f = mk({"builder": {"max_files": 1, "max_changed_lines": 5}})
    assert f.run([task("many", writes={"a.txt": "1\n", "b.txt": "2\n"}), task("long", writes={"c.txt": "x\n" * 20})]) == {"many": "rejected", "long": "rejected"}
    assert "files changed" in f.get("many")["reason"] and "lines changed" in f.get("long")["reason"]


# ------------------------------------------------------------------------------------------------------------ test gate
def test_failing_tests_block_the_task(repo, mk):
    f = mk()
    assert f.run([task("t", writes=new_test_file("bad", "assert 1 == 2"))]) == {"t": "tests_failed"}
    with pytest.raises(FleetError, match="only a task that passed every gate"):
        f.approve("t", "nico")


def test_exit_code_zero_with_no_tests_is_not_a_pass(repo, mk):
    """The story that motivated the project: 'tests passed (exit 0)' - but the command never ran a single test."""
    f = mk(test_command=[sys.executable, "-c", "print('all good, nothing to run')"])
    assert f.run([task("t", writes={"a.txt": "x\n"})]) == {"t": "no_tests"}
    assert "not a pass" in f.get("t")["reason"]


def test_min_tests_must_be_at_least_one(repo):
    with pytest.raises(ConfigError, match="min_tests"):
        make_cfg(repo, min_tests=0)


def test_test_timeout_is_reported_as_such(repo, mk):
    f = mk(test_command=[sys.executable, "-c", "import time; time.sleep(30)"], test_timeout_s=2)
    assert f.run([task("t", writes={"a.txt": "x\n"})]) == {"t": "tests_timeout"}


def test_missing_test_command_is_an_error_not_a_pass(repo, mk):
    f = mk(test_command=["definitely-not-a-real-binary-xyz"])
    assert f.run([task("t", writes={"a.txt": "x\n"})]) == {"t": "error"}


# ------------------------------------------------------------------------------------------------------------ agent misbehaviour
def test_runaway_agent_is_killed_with_its_child_processes(repo, mk, tmp_path):
    f = mk({"builder": {"timeout_s": 2}})
    pidfile = tmp_path / "child.pid"
    t0 = time.monotonic()
    assert f.run([task("t", sleep=60, spawn_child=60, child_pid_file=str(pidfile))]) == {"t": "agent_timeout"}
    assert time.monotonic() - t0 < 20
    pid = int(pidfile.read_text())
    for _ in range(20):
        if not alive(pid):
            break
        time.sleep(0.25)
    assert not alive(pid), "the agent's child process survived the timeout"


def test_agent_failure_missing_command_and_no_changes(repo, mk):
    f = mk({"builder": {}, "ghost": {"command": ["definitely-not-a-real-binary-xyz", "{task_file}"]}})
    res = f.run([task("crash", exit=3), task("none"), task("gone", agent="ghost")])
    assert res == {"crash": "agent_failed", "none": "no_changes", "gone": "agent_failed"}
    assert "cannot start" in f.get("gone")["reason"]


def test_secret_looking_environment_variables_are_not_passed_to_the_agent(repo, mk, monkeypatch):
    monkeypatch.setenv("FLEETTEST_API_KEY", "s3cret")
    monkeypatch.setenv("FLEETTEST_PLAIN", "ok")
    f = mk()
    f.run([task("t", env_probe=["FLEETTEST_API_KEY", "FLEETTEST_PLAIN"])])
    assert sh(repo, "show", "fleet/t:env_probe.txt").splitlines() == ["FLEETTEST_API_KEY=absent", "FLEETTEST_PLAIN=present"]


# ------------------------------------------------------------------------------------------------------------ review rules
def test_approval_rules(repo, mk):
    f = mk({"builder": {}, "reviewer": {}})
    f.run([task("t", writes=new_test_file("t"))])
    with pytest.raises(FleetError, match="cannot approve its own work"):
        f.approve("t", "Builder")
    with pytest.raises(FleetError, match="--by"):
        f.approve("t", "  ")
    f.approve("t", "nico")
    with pytest.raises(FleetError, match="only a task that passed"):
        f.approve("t", "nico")                                               # already approved: not approvable twice
    with pytest.raises(FleetError, match="unknown task"):
        f.approve("nope", "nico")


def test_reject_after_review_keeps_it_out_of_the_merge(repo, mk):
    f = mk()
    f.run([task("t", writes=new_test_file("t"))])
    f.approve("t", "nico")
    f.reject("t", "changed my mind")
    assert f.merge() == {} and f.get("t")["status"] == "rejected"


def test_branch_changed_after_review_is_stale_and_not_merged(repo, mk):
    f = mk()
    f.run([task("t", writes=new_test_file("t"))])
    f.approve("t", "nico")
    wt = Path(f.get("t")["worktree"])
    (wt / "sneaky.txt").write_text("added after the review\n", encoding="utf-8")
    sh(wt, "add", "-A")
    sh(wt, "-c", "user.name=x", "-c", "user.email=x@x", "commit", "-m", "late change")
    assert f.merge() == {"t": "stale"}
    assert "sneaky.txt" not in integ_files(f) if (f.cfg.workdir / "integration").exists() else True


# ------------------------------------------------------------------------------------------------------------ merge safety
def test_conflicting_agents_second_one_is_flagged_and_integration_stays_clean(repo, mk):
    f = mk()
    f.run([task("one", writes={"calc.py": "def add(a, b):\n    return b + a\n"}), task("two", writes={"calc.py": "def add(a, b):\n    return a + b + 0\n"})], jobs=1)
    f.approve("one", "nico")
    f.approve("two", "nico")
    res = f.merge()
    assert sorted(res.values()) == ["conflict", "merged"]
    integ = f.cfg.workdir / "integration"
    assert sh(integ, "status", "--porcelain") == ""                          # the failed merge was aborted completely: clean tree ...
    assert subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=str(integ), capture_output=True).returncode != 0      # ... and no merge in progress
    assert sh(integ, "diff", "--name-only", "--diff-filter=U") == ""


def test_two_tasks_that_pass_alone_but_break_together_are_caught_after_the_merge(repo, mk):
    f = mk()
    f.run([task("a", writes={"a.flag": "1\n"}), task("b", writes={"b.flag": "1\n"})], jobs=1)
    assert f.get("a")["status"] == f.get("b")["status"] == "ready"           # each is fine on its own
    f.approve("a", "nico")
    f.approve("b", "nico")
    res = f.merge()
    assert sorted(res.values()) == ["integration_failed", "merged"]
    assert "a.flag" in integ_files(f) and "b.flag" not in integ_files(f) or "b.flag" in integ_files(f) and "a.flag" not in integ_files(f)
    assert not ({"a.flag", "b.flag"} <= integ_files(f))                      # the breaking merge was undone


# ------------------------------------------------------------------------------------------------------------ housekeeping
def test_task_id_cannot_be_reused_until_cleaned_and_clean_spares_pending_review(repo, mk):
    f = mk()
    f.run([task("bad", writes=new_test_file("bad", "assert False")), task("good", writes=new_test_file("good"))])
    with pytest.raises(FleetError, match="already exists"):
        f.run([task("bad")])
    assert f.clean() == ["bad"]                                               # 'good' waits for review and is left alone
    assert not (f.cfg.workdir / "wt" / "bad").exists() and (f.cfg.workdir / "wt" / "good").exists()
    assert f.run([task("bad", writes=new_test_file("bad2"))]) == {"bad": "ready"}


def test_audit_chain_detects_edit_and_deletion(repo, mk):
    f = mk()
    f.run([task("t", writes=new_test_file("t"))])
    f.approve("t", "nico")
    assert f.verify_audit() == (True, "")
    p = f.cfg.workdir / "audit.jsonl"
    lines = p.read_text(encoding="utf-8").splitlines()
    p.write_text("\n".join(lines[:1] + [lines[1].replace('"ready"', '"merged"')] + lines[2:]) + "\n", encoding="utf-8")
    ok, why = f.verify_audit()
    assert not ok and "content changed" in why
    p.write_text("\n".join(lines[:1] + lines[2:]) + "\n", encoding="utf-8")
    ok, why = f.verify_audit()
    assert not ok and "chain broken" in why


# ------------------------------------------------------------------------------------------------------------ config and cli
def test_config_and_task_validation(repo, tmp_path):
    base = {"repo": ".", "test_command": ["pytest"], "agents": {"a": {"command": ["x"]}}}

    def write(d):
        p = repo / "c.json"
        p.write_text(json.dumps(d), encoding="utf-8")
        return p
    with pytest.raises(ConfigError, match="unknown keys"):
        load_config(write({**base, "tset_command": ["x"]}))
    with pytest.raises(ConfigError, match="argv"):
        load_config(write({**base, "test_command": "pytest -q"}))             # a shell string is refused
    with pytest.raises(ConfigError, match="argv"):
        load_config(write({**base, "agents": {"a": {"command": "run.sh"}}}))
    cfg = load_config(write(base))
    for bad in ("../x", "A", "a/b", "", "x" * 60):
        t = repo / "t.json"
        t.write_text(json.dumps([{"id": bad, "agent": "a", "prompt": ""}]), encoding="utf-8")
        with pytest.raises(ConfigError):
            load_tasks(t, cfg)
    t.write_text(json.dumps([{"id": "x", "agent": "a"}, {"id": "x", "agent": "a"}]), encoding="utf-8")
    with pytest.raises(ConfigError, match="duplicate"):
        load_tasks(t, cfg)
    t.write_text(json.dumps([{"id": "x", "agent": "nobody"}]), encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown agent"):
        load_tasks(t, cfg)


def test_cli_full_cycle_and_exit_codes(repo, capsys):
    from fleetgate.cli import main
    make_cfg(repo)
    (repo / "tasks.json").write_text(json.dumps([{"id": "ok", "agent": "builder", "prompt": "p", "writes": new_test_file("ok")},
                                                  {"id": "bad", "agent": "builder", "prompt": "p", "writes": new_test_file("bad", "assert False")}]), encoding="utf-8")
    c = ["-c", str(repo / "fleet.json")]
    assert main(c + ["run", str(repo / "tasks.json")]) == 1                   # one task blocked -> non-zero
    assert main(c + ["approve", "ok", "--by", "nico"]) == 0
    assert main(c + ["approve", "bad", "--by", "nico"]) == 2                  # not approvable -> error exit
    assert main(c + ["merge"]) == 0
    assert main(c + ["audit"]) == 0
    out = capsys.readouterr().out
    assert "merged" in out and "tests_failed" in out and "audit chain intact" in out
    assert main(["-c", str(repo / "missing.json"), "status"]) == 2
