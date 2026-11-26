# Security policy

fleetgate is a small reference project, not a hardened product. It is **not a sandbox** (see `docs/threat-model.md`).

If you find a way for an agent to get a change past the scope gate, to approve its own work, or to make the audit chain verify after tampering,
please open an issue with a minimal reproduction (a test in the style of `tests/test_fleet.py` is ideal). There is no bounty and no SLA.
