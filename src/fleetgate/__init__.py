"""fleetgate: run several coding agents in parallel, each in its own git worktree, behind gates, with a controlled merge."""

from .config import AgentSpec, FleetConfig, Task, load_config, load_tasks
from .orchestrator import Fleet

__all__ = ["AgentSpec", "Fleet", "FleetConfig", "Task", "load_config", "load_tasks"]
__version__ = "0.1.0"
