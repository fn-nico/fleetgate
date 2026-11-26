"""Command line: fleet run | status | approve | reject | merge | clean | audit."""
from __future__ import annotations

import argparse
import json
import sys

from .config import ConfigError, load_config, load_tasks
from .gitops import GitError
from .orchestrator import Fleet, FleetError

OK_STATES = {"ready", "approved", "merged"}


def _table(rows: list[dict]) -> str:
    if not rows:
        return "(no tasks)"
    w = max(len(r["id"]) for r in rows)
    return "\n".join(f"{r['id']:<{w}}  {r.get('agent', ''):<10} {r['status']:<19} {(r.get('reason') or '')[:90]}" for r in rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fleet", description="Run coding agents in parallel git worktrees behind gates.")
    ap.add_argument("-c", "--config", default="fleet.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run tasks in parallel worktrees, apply the gates")
    r.add_argument("tasks")
    r.add_argument("-j", "--jobs", type=int, default=3)
    s = sub.add_parser("status")
    s.add_argument("--json", action="store_true")
    a = sub.add_parser("approve")
    a.add_argument("task")
    a.add_argument("--by", required=True)
    j = sub.add_parser("reject")
    j.add_argument("task")
    j.add_argument("--reason", default="")
    sub.add_parser("merge", help="merge approved tasks into the integration branch (never into the base branch)")
    sub.add_parser("clean", help="remove worktrees and branches of finished tasks")
    sub.add_parser("audit", help="verify the hash chain of the audit log")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        fleet = Fleet(cfg)
        if args.cmd == "run":
            res = fleet.run(load_tasks(args.tasks, cfg), jobs=args.jobs)
            print(_table([fleet.get(t) for t in res]))
            return 0 if all(v in OK_STATES for v in res.values()) else 1
        if args.cmd == "status":
            rows = fleet.status()
            print(json.dumps(rows, indent=1) if args.json else _table(rows))
        elif args.cmd == "approve":
            fleet.approve(args.task, args.by)
            print(f"{args.task}: approved by {args.by}")
        elif args.cmd == "reject":
            fleet.reject(args.task, args.reason)
            print(f"{args.task}: rejected")
        elif args.cmd == "merge":
            res = fleet.merge()
            print(_table([fleet.get(t) for t in res]) if res else "nothing approved")
            return 0 if all(v == "merged" for v in res.values()) else 1
        elif args.cmd == "clean":
            print("cleaned:", ", ".join(fleet.clean()) or "-")
        elif args.cmd == "audit":
            ok, why = fleet.verify_audit()
            print("audit chain intact" if ok else f"AUDIT CHAIN BROKEN: {why}")
            return 0 if ok else 1
        return 0
    except (ConfigError, FleetError, GitError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
