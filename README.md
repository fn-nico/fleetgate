# fleetgate

[![tests](https://github.com/gh0stsyntax/fleetgate/actions/workflows/tests.yml/badge.svg)](https://github.com/gh0stsyntax/fleetgate/actions/workflows/tests.yml)

*Several coding agents at once, each in its own git worktree, behind gates – and a human decides what gets merged.*

Running one coding agent is easy. Running **three in parallel** is where it gets risky: they edit the same repository, one of them "improves" your CI
config, another reports *"tests passed"* because a script exited with code 0 without running a single test, a third never finishes.
fleetgate is a small orchestrator (about 700 lines of Python, **no dependencies**, 58 tests) that puts a fixed procedure around that:

```text
tasks.json ─► git worktree per task ─► agent runs (timeout, process tree killed, no secrets in env)
                                           │
              scope gate ─► budget gate ─► commit (by fleetgate, never by the agent) ─► test gate (tests must actually run)
                                           │
                               ready ──► human: fleet approve <id> --by <name>
                                           │
                    merge into  fleet/integration  (tests again after every merge) ── never into main
```

## The gates

| Gate | What it stops | Failure status |
|---|---|---|
| **Scope** | Files outside the agent's `allow` list, anything in its `deny` list, and *protected paths* (`.github/**`, `.env*`, the fleet config, `.git/**`) that no agent may touch whatever its allow list says. Case-insensitive (`.GitHub/` does not slip through). Deleting counts as touching. Checked **before** the commit, so rejected content never lands in a commit. | `rejected` |
| **Budget** | More files or changed lines than the agent was granted. Binary files count as 1000 lines. | `rejected` |
| **Tests** | Failing tests – **and "exit code 0 but no tests ran"**. The run must report at least `min_tests` passed tests (parsed from the output); otherwise it is `no_tests`, not a pass. | `tests_failed`, `no_tests`, `tests_timeout` |
| **Review** | Nothing is merged without `fleet approve --by <name>`. An agent cannot approve its own work; a task that did not pass every gate cannot be approved. | – |
| **Integration** | Two tasks that pass alone but break together: tests run again on the integration branch after each merge, a breaking merge is undone. Conflicts abort cleanly. A branch that changed after review is `stale` and not merged. | `integration_failed`, `conflict`, `stale` |

Also: every state change is written to an append-only, **hash-chained audit log** (`fleet audit` detects edited, removed or reordered lines),
agents are started from an argv list (never a shell string), secret-looking environment variables (`*TOKEN*`, `*KEY*`, `*SECRET*` …) are not passed on,
and a runaway agent is killed **with all its child processes**.

## Try it

```bash
pip install -e ".[test]"
python -m pytest -q            # 58 tests, real git repositories, a scripted agent
python examples/demo.py        # four agents, four outcomes, ~6 s
```

```text
== run (4 agents in parallel, one worktree each) ==
  good-feature    ready
  edits-the-ci    rejected       .github/workflows/tests.yml: protected path
  broken-test     tests_failed   tests failed
  never-finishes  agent_timeout  agent timeout (exit None) after 4.49s

== review: only the task that passed every gate can be approved ==
  self-approval refused: an agent cannot approve its own work
== merge (into fleet/integration, never into main) ==
   {'good-feature': 'merged'}   main is still 3d63317
== audit chain: intact
```

## Use it

`fleet.json`:

```json
{
  "repo": ".", "base": "main", "integration_branch": "fleet/integration",
  "test_command": ["python", "-m", "pytest", "-q"], "min_tests": 1,
  "agents": {
    "builder":  { "command": ["my-agent-adapter", "{task_file}"], "timeout_s": 900,
                  "allow": ["src/**", "tests/**"], "deny": ["src/billing/**"], "max_files": 20, "max_changed_lines": 800 },
    "reviewer": { "command": ["my-review-adapter", "{task_file}"], "allow": ["docs/**"] }
  }
}
```

```bash
fleet run tasks.json -j 3        # every task in its own worktree, gates applied
fleet status                     # id, agent, status, reason
cat .fleet/reports/<id>.md       # diff summary + test output for the review
fleet approve <id> --by nico
fleet merge                      # into fleet/integration; you (or CI) move that branch on
fleet clean                      # remove finished worktrees and branches
fleet audit                      # verify the hash chain
```

An agent is **any command** that reads the task file (`{task_file}`: JSON with `id`, `prompt`, `worktree`) and edits files in its working directory.
The prompt goes through the file, never into the command line.

## What this is not (read this before relying on it)

* **Not a sandbox.** An agent runs as you: it can read your files and use the network. fleetgate limits *what ends up in your repository*, not what the
  process can do. Run agents in a container or VM if that matters. See [docs/threat-model.md](docs/threat-model.md).
* **The test gate can be lied to.** A command that prints "1 passed" passes the count check. The gate catches the common honest failure ("exit 0, no tests ran"),
  not an adversary - protect your test files with `deny`, re-run in CI, and read the diff.
* **Tested with a scripted agent, not with a live one.** The 58 tests drive real git repositories with a deterministic stand-in agent
  (`examples/fake_agent.py`) that makes exactly the mistakes listed above. The adapter for a real coding-agent CLI is an argv template you write; I have not
  run fleetgate against a live agent in CI.
* **Local only.** It merges into a local integration branch. Pull-request creation, remote pushes and per-agent cost budgets are not implemented.
* Build artefacts must be in `.gitignore` (fleetgate stages with `git add -A`, like a human would).

## Design notes

Decisions with their reasons: [docs/decisions/](docs/decisions/) – why merge only into an integration branch, why "exit code 0" is not a pass, why the gates run cheapest-first and the scope check runs before the commit.
