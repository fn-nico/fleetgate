# Threat model

fleetgate assumes agents are **fast and sometimes wrong**, not hostile. It is built to make the common mistakes visible and cheap to catch.

| Threat | What fleetgate does | What it does not do |
|---|---|---|
| Agent changes files it should not (CI, secrets, config) | Scope gate with protected paths, deny and allow lists; checked before any commit | It cannot stop a process from *reading* files or using the network |
| Agent claims success without verification | Test gate requires a reported test count (ADR 0002) | A forged "N passed" line passes the count check |
| Agent weakens the tests to make them pass | Possible only inside its `allow` scope - deny test configuration, review the diff | No semantic check of the tests themselves |
| Runaway or hanging agent | Timeout kills the whole process tree | No CPU/memory/disk limits |
| Two tasks that conflict or break each other | Integration branch, conflicts abort cleanly, tests after each merge (ADR 0001) | Semantic conflicts that tests do not cover |
| Approval of something that later changed | Approval binds to a commit; changed branch = `stale` | – |
| Agent approves itself | Refused (approver name may not equal the agent's name) | Names are not authentication; run `fleet approve` as a person |
| Secrets leaking to the agent process | Environment variables matching `TOKEN/KEY/SECRET/PASSWORD/CREDENTIAL/AUTH` are not passed | Files, keyrings, other processes' memory |
| Tampering with the record afterwards | Hash-chained audit log (`fleet audit`) | The log lives next to the repo; someone who can rewrite *all* of it can forge it - ship it elsewhere if that matters |
| Prompt injection through task text | The prompt travels in a JSON file, never in a command line or shell | The agent still reads it |

**If you need isolation, run the agent command inside a container or VM** and let fleetgate manage worktrees, gates and review around it.
