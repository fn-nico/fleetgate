# 0002 – Exit code 0 is not a pass: tests must report that they ran

**Status:** accepted · **Context:** an agent reported "tests passed (exit code 0)". The test file had been started directly with `python` instead of `pytest`,
so it ran **zero** tests and exited cleanly. Only a real pytest run showed a bug (two lines from different places had been merged).

## Decision

The test gate needs two things: a zero exit code **and** a reported count of passed tests of at least `min_tests` (default 1, and `0` is rejected as configuration).
The count is parsed from the output with configurable patterns (pytest, unittest and jest-style defaults). Zero exit with fewer reported tests is its own status, `no_tests`,
and blocks the task like a failure.

## Why

* An exit code only says that a process ended without error; it says nothing about whether it did the work. The most common agent mistake is not a wrong answer but an unverified one.
* A separate status (instead of folding it into "failed") makes the cause visible in the review: "the command ran, nothing was tested."

## Known limits

* A command that prints "1 passed" without running tests satisfies the check. This gate catches honest mistakes, not deception. Deny agents write access to test configuration,
  re-run tests in CI, and read the diff.
* A project whose test runner prints no count must supply its own `test_count_patterns`; otherwise every run is `no_tests`. That fails closed on purpose.
