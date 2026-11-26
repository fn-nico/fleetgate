# 0003 – Cheapest gate first, and the scope check runs before the commit

**Status:** accepted

## Decision

Order per task: agent → stage → **scope** → **budget** → commit → **tests**. fleetgate (not the agent) stages and commits, and only after scope and budget passed.

## Why

* Scope and budget are a glob match and a counter: microseconds. Tests can take minutes. A task that edited `.github/workflows` is rejected without ever paying for a test run.
* If the commit came first, a rejected change would already be a commit on the agent's branch - one `git merge` away from landing. With the check first, rejected content exists only as
  uncommitted files in a throw-away worktree (`tests/test_fleet.py::test_write_outside_allowed_scope_is_rejected_and_never_committed` asserts the branch head is still the base commit).
* Agents never commit, push or run git for fleetgate; that removes a whole class of "the agent rewrote history" problems.

## Details that mattered

* Renames are split into delete + add (`--no-renames`) so both sides are checked; deleting a protected file counts as touching it.
* Path matching is case-insensitive: `.GitHub/workflows/x.yml` must not slip past `.github/**` on Windows or macOS.
* Protected paths are checked before the agent's `allow` list, so an over-broad `allow: ["**"]` cannot open them.
* Absolute paths, `..` segments and drive letters are refused outright.
