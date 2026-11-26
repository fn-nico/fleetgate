"""The task state machine.

    pending -> running -> ready --approve--> approved --merge--> merged
                  |          |                   |-> conflict | stale | integration_failed
                  |          '--reject--> rejected
                  '-> agent_failed | agent_timeout | no_changes | rejected (scope/budget) | tests_failed | no_tests | tests_timeout | error

Agents never touch the base branch and never commit: fleetgate stages and commits what an agent left in its worktree, only after the scope
and budget gates, and merges approved work into an *integration* branch only. A human (or CI) moves that branch to main."""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import gates, gitops, runner
from .audit import AuditLog
from .config import FleetConfig, Task

TERMINAL = {"merged", "rejected", "agent_failed", "agent_timeout", "no_changes", "tests_failed", "no_tests", "tests_timeout", "conflict", "stale",
            "integration_failed", "error"}


class FleetError(RuntimeError):
    pass


class Fleet:
    def __init__(self, cfg: FleetConfig):
        self.cfg = cfg
        cfg.workdir.mkdir(parents=True, exist_ok=True)
        self.audit = AuditLog(cfg.workdir / "audit.jsonl")
        self._state_path = cfg.workdir / "state.json"
        self._lock = threading.Lock()          # state file
        self._git_lock = threading.Lock()      # worktree add/remove and commits share .git metadata
        gitops.ensure_excluded(cfg.repo, f"/{cfg.workdir.name}/")

    # ---- state ---------------------------------------------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            return json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"tasks": {}}

    def _set(self, tid: str, **kw) -> dict:
        with self._lock:
            st = self._load()
            rec = st["tasks"].setdefault(tid, {"id": tid})
            rec.update(kw)
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._state_path)
            return dict(rec)

    def get(self, tid: str) -> dict:
        rec = self._load()["tasks"].get(tid)
        if not rec:
            raise FleetError(f"unknown task {tid!r}")
        return rec

    def status(self) -> list[dict]:
        return list(self._load()["tasks"].values())

    # ---- run -----------------------------------------------------------------------------------------------------------
    def run(self, tasks: list[Task], jobs: int = 3) -> dict[str, str]:
        base_sha = gitops.rev(self.cfg.repo, self.cfg.base)
        for t in tasks:
            old = self._load()["tasks"].get(t.id)
            if old and not old.get("cleaned"):
                raise FleetError(f"task {t.id!r} already exists with status {old.get('status')!r}; run `clean` first")
        for t in tasks:
            self._set(t.id, id=t.id, agent=t.agent, prompt=t.prompt, status="pending", base_sha=base_sha, cleaned=False)
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
            list(ex.map(lambda t: self._run_one(t, base_sha), tasks))
        return {t.id: self.get(t.id)["status"] for t in tasks}

    def _finish(self, tid: str, status: str, reason: str = "", **kw) -> None:
        self._set(tid, status=status, reason=reason, finished=time.time(), **kw)
        self.audit.write(status, tid, reason=reason, **{k: v for k, v in kw.items() if k in ("files", "tests", "head")})

    def _run_one(self, t: Task, base_sha: str) -> None:
        try:
            self._run_one_inner(t, base_sha)
        except Exception as e:                                          # noqa: BLE001 - one broken task must never take the others down
            self._finish(t.id, "error", f"{type(e).__name__}: {str(e)[:300]}")

    def _run_one_inner(self, t: Task, base_sha: str) -> None:
        cfg, spec = self.cfg, self.cfg.agents[t.agent]
        branch, wt = f"fleet/{t.id}", cfg.workdir / "wt" / t.id
        if gitops.branch_exists(cfg.repo, branch):
            return self._finish(t.id, "error", f"branch {branch} already exists (left over from an earlier run?)")
        with self._git_lock:
            gitops.worktree_add(cfg.repo, wt, branch, base_sha)
        self._set(t.id, status="running", branch=branch, worktree=str(wt), started=time.time())
        self.audit.write("start", t.id, agent=t.agent, base=base_sha[:12])

        task_file = cfg.workdir / "tasks" / f"{t.id}.json"
        task_file.parent.mkdir(parents=True, exist_ok=True)
        task_file.write_text(json.dumps({"id": t.id, "agent": t.agent, "prompt": t.prompt, "worktree": str(wt), **t.extra}, ensure_ascii=False, indent=1), encoding="utf-8")
        argv = [a.replace("{task_file}", str(task_file)).replace("{worktree}", str(wt)).replace("{task_id}", t.id) for a in spec.command]
        env = runner.clean_env({"FLEET_TASK_FILE": str(task_file), "FLEET_WORKTREE": str(wt), "FLEET_TASK_ID": t.id})
        res = runner.run(argv, wt, spec.timeout_s, env, cfg.workdir / "logs" / f"{t.id}.agent.log")
        if res.status != "ok":
            return self._finish(t.id, "agent_timeout" if res.status == "timeout" else "agent_failed", f"agent {res.status} (exit {res.code}) after {res.seconds}s: {res.tail[-200:]!r}")

        with self._git_lock:
            files = gitops.stage_all(wt)
            lines = gitops.numstat(wt) if files else 0
        if not files:
            return self._finish(t.id, "no_changes", "the agent finished without changing anything")
        problems = gates.scope_violations(files, spec.allow, spec.deny, cfg.protected) + gates.budget_violations(len(files), lines, spec.max_files, spec.max_changed_lines)
        if problems:
            return self._finish(t.id, "rejected", "; ".join(problems[:6]), files=files)

        with self._git_lock:
            head = gitops.commit_all(wt, f"fleet: {t.id} ({t.agent})")
        tr = gates.run_tests(cfg.test_command, wt, cfg.test_timeout_s, cfg.min_tests, cfg.test_count_patterns, runner.clean_env(), cfg.workdir / "logs" / f"{t.id}.tests.log")
        report = self._report(t, files, lines, head, tr)
        status = {"passed": "ready", "failed": "tests_failed", "no_tests": "no_tests", "timeout": "tests_timeout"}.get(tr.status, "error")
        reason = {"ready": "", "tests_failed": "tests failed", "no_tests": f"command exited {tr.code} but only {tr.count} test(s) were reported (need >= {cfg.min_tests}) - not a pass",
                  "tests_timeout": "tests timed out"}.get(status, f"test command could not run: {tr.tail[-150:]!r}")
        self._finish(t.id, status, reason, files=files, head=head, tests=tr.count, report=str(report))

    def _report(self, t: Task, files: list[str], lines: int, head: str, tr: gates.TestResult) -> Path:
        p = self.cfg.workdir / "reports" / f"{t.id}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {t.id} ({t.agent})\n\n**Task:** {t.prompt}\n\n**Commit:** `{head[:12]}` on `fleet/{t.id}`  \n**Files ({len(files)}), {lines} changed lines:**\n"
                     + "".join(f"- `{f}`\n" for f in files) + f"\n**Tests:** {tr.status}, {tr.count} reported\n\n```\n{tr.tail[-1500:]}\n```\n\n"
                     f"Review: `git diff {self.get(t.id)['base_sha'][:12]}..fleet/{t.id}`, then `fleet approve {t.id} --by <you>`.\n", encoding="utf-8")
        return p

    # ---- review --------------------------------------------------------------------------------------------------------
    def approve(self, tid: str, by: str) -> None:
        rec = self.get(tid)
        by = (by or "").strip()
        if rec["status"] != "ready":
            raise FleetError(f"{tid!r} is {rec['status']!r}; only a task that passed every gate (status 'ready') can be approved")
        if not by:
            raise FleetError("approve needs --by <name>")
        if by.lower() == rec["agent"].lower():
            raise FleetError("an agent cannot approve its own work")
        self._set(tid, status="approved", approved_by=by, approved_at=time.time())
        self.audit.write("approved", tid, by=by, head=rec.get("head", ""))

    def reject(self, tid: str, reason: str) -> None:
        rec = self.get(tid)
        if rec["status"] not in ("ready", "approved"):
            raise FleetError(f"{tid!r} is {rec['status']!r}; nothing to reject")
        self._finish(tid, "rejected", reason or "rejected in review")

    # ---- merge ---------------------------------------------------------------------------------------------------------
    def merge(self) -> dict[str, str]:
        cfg = self.cfg
        approved = sorted((r for r in self.status() if r["status"] == "approved"), key=lambda r: r.get("approved_at", 0))
        if not approved:
            return {}
        integ = cfg.workdir / "integration"
        with self._git_lock:
            if not integ.exists():
                if gitops.branch_exists(cfg.repo, cfg.integration_branch):
                    gitops.worktree_add(cfg.repo, integ, cfg.integration_branch, "", new_branch=False)
                else:
                    gitops.worktree_add(cfg.repo, integ, cfg.integration_branch, gitops.rev(cfg.repo, cfg.base))
        out = {}
        for rec in approved:
            tid = rec["id"]
            if gitops.rev(cfg.repo, rec["branch"]) != rec.get("head"):
                self._finish(tid, "stale", "the branch changed after review - review it again")
            else:
                before = gitops.rev(integ, "HEAD")
                if not gitops.merge_no_ff(integ, rec["branch"], f"fleet: merge {tid}"):
                    self._finish(tid, "conflict", f"conflicts with what is already in {cfg.integration_branch}; nothing was merged")
                else:
                    tr = gates.run_tests(cfg.test_command, integ, cfg.test_timeout_s, cfg.min_tests, cfg.test_count_patterns, runner.clean_env(),
                                         cfg.workdir / "logs" / f"{tid}.integration.log")
                    if tr.status != "passed":
                        gitops.reset_hard(integ, before)
                        self._finish(tid, "integration_failed", f"tests on the integration branch: {tr.status} ({tr.count} reported); merge undone")
                    else:
                        self._finish(tid, "merged", "", merge_sha=gitops.rev(integ, "HEAD"))
            out[tid] = self.get(tid)["status"]
        return out

    # ---- housekeeping --------------------------------------------------------------------------------------------------
    def clean(self) -> list[str]:
        """Remove worktrees and branches of finished tasks. Tasks that are still waiting for review ('ready', 'approved') are never touched."""
        cleaned = []
        for rec in self.status():
            if rec["status"] in TERMINAL and not rec.get("cleaned"):
                with self._git_lock:
                    if rec.get("worktree"):
                        gitops.worktree_remove(self.cfg.repo, Path(rec["worktree"]))
                    if rec.get("branch") and rec["status"] != "merged":      # merged branches stay: the integration branch references their commits
                        gitops.delete_branch(self.cfg.repo, rec["branch"])
                self._set(rec["id"], cleaned=True)
                cleaned.append(rec["id"])
        return cleaned

    def verify_audit(self) -> tuple[bool, str]:
        return self.audit.verify()
