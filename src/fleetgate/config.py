"""Configuration and task files (plain JSON, validated strictly - a typo must fail loudly, not run with defaults)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

TASK_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,40}$")
DEFAULT_COUNT_PATTERNS = [r"(\d+) passed", r"Ran (\d+) tests?", r"Tests:\s+(?:\d+ failed, )?(\d+) passed"]


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class AgentSpec:
    name: str
    command: list[str]                       # argv template, never a shell string; {task_file} {worktree} {task_id} are substituted
    timeout_s: int = 600
    allow: list[str] = field(default_factory=lambda: ["**"])
    deny: list[str] = field(default_factory=list)
    max_files: int = 25
    max_changed_lines: int = 1000


@dataclass(frozen=True)
class Task:
    id: str
    agent: str
    prompt: str
    extra: dict = field(default_factory=dict)   # passed through to the agent in the task file (e.g. scripted actions for tests)


@dataclass(frozen=True)
class FleetConfig:
    repo: Path
    base: str
    integration_branch: str
    test_command: list[str]
    min_tests: int
    test_count_patterns: list[str]
    test_timeout_s: int
    workdir: Path
    agents: dict[str, AgentSpec]
    protected: list[str]                     # never touchable by any agent, whatever its allow list says


def _need(d: dict, key: str, typ):
    if key not in d or not isinstance(d[key], typ):
        raise ConfigError(f"'{key}' missing or not {typ.__name__}")
    return d[key]


def _argv(v, what: str) -> list[str]:
    if not isinstance(v, list) or not v or not all(isinstance(x, str) and x for x in v):
        raise ConfigError(f"{what} must be a non-empty list of strings (argv, not a shell string)")
    return v


def load_config(path: str | Path) -> FleetConfig:
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read {p}: {e}") from e
    unknown = set(raw) - {"repo", "base", "integration_branch", "test_command", "min_tests", "test_count_patterns", "test_timeout_s", "workdir", "agents", "protected"}
    if unknown:
        raise ConfigError(f"unknown keys: {sorted(unknown)}")
    repo = (p.parent / _need(raw, "repo", str)).resolve()
    agents = {}
    for name, a in _need(raw, "agents", dict).items():
        if not TASK_ID.match(name):
            raise ConfigError(f"agent name '{name}' not allowed")
        bad = set(a) - {"command", "timeout_s", "allow", "deny", "max_files", "max_changed_lines"}
        if bad:
            raise ConfigError(f"agent '{name}': unknown keys {sorted(bad)}")
        agents[name] = AgentSpec(name=name, command=_argv(a.get("command"), f"agent '{name}' command"), timeout_s=int(a.get("timeout_s", 600)),
                                 allow=list(a.get("allow", ["**"])), deny=list(a.get("deny", [])),
                                 max_files=int(a.get("max_files", 25)), max_changed_lines=int(a.get("max_changed_lines", 1000)))
    if not agents:
        raise ConfigError("at least one agent is required")
    patterns = list(raw.get("test_count_patterns", DEFAULT_COUNT_PATTERNS))
    for pat in patterns:
        try:
            re.compile(pat)
        except re.error as e:
            raise ConfigError(f"bad test_count_pattern {pat!r}: {e}") from e
    min_tests = int(raw.get("min_tests", 1))
    if min_tests < 1:
        raise ConfigError("min_tests must be >= 1: a gate that accepts 'zero tests ran' is not a gate")
    return FleetConfig(repo=repo, base=str(raw.get("base", "main")), integration_branch=str(raw.get("integration_branch", "fleet/integration")),
                       test_command=_argv(raw.get("test_command"), "test_command"), min_tests=min_tests, test_count_patterns=patterns,
                       test_timeout_s=int(raw.get("test_timeout_s", 300)), workdir=(repo / str(raw.get("workdir", ".fleet"))).resolve(),
                       agents=agents, protected=list(raw.get("protected", [".git/**", ".github/**", ".fleet/**", "**/.env", "**/.env.*", "fleet.json"])))


def load_tasks(path: str | Path, cfg: FleetConfig) -> list[Task]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read tasks {path}: {e}") from e
    if not isinstance(raw, list) or not raw:
        raise ConfigError("tasks file must be a non-empty list")
    seen, tasks = set(), []
    for t in raw:
        tid = t.get("id", "")
        if not isinstance(tid, str) or not TASK_ID.match(tid) or ".." in tid:
            raise ConfigError(f"task id {tid!r} not allowed (lowercase letters, digits, . _ - ; max 41 chars)")
        if tid in seen:
            raise ConfigError(f"duplicate task id {tid!r}")
        seen.add(tid)
        if t.get("agent") not in cfg.agents:
            raise ConfigError(f"task {tid!r}: unknown agent {t.get('agent')!r}")
        tasks.append(Task(id=tid, agent=t["agent"], prompt=str(t.get("prompt", "")), extra={k: v for k, v in t.items() if k not in ("id", "agent", "prompt")}))
    return tasks
