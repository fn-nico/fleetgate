# 0001 – Approved work goes into an integration branch, never into the base branch

**Status:** accepted · **Context:** several agents produce branches in parallel; someone has to combine them.

## Decision

`fleet merge` merges approved branches (`--no-ff`) into a dedicated worktree on `fleet/integration`. The base branch (`main`) is never written by fleetgate.
Moving the integration branch onward (fast-forward, pull request, release) is a separate, human step.

## Why

* Two tasks can pass every gate on their own and still break each other. The merge needs its own test run, and a failure needs a place to be undone
  without a trace on `main`. The integration branch is that place: after a breaking merge the worktree is reset to the commit before it.
* "Controlled merge" means a person can see the combined result before it counts. Merging into `main` would make the orchestrator the last line of defence.
* The cost is one extra step. That is the point.

## Consequences

* Conflicts abort the merge and leave the integration tree exactly as it was; the task becomes `conflict`.
* A branch that changed between approval and merge is `stale`: approval applies to a specific commit (`head`), not to a branch name.
* Tests for all three live in `tests/test_fleet.py`.
