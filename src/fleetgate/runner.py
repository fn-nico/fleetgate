"""Run an external command with a hard timeout that kills the whole process tree, output going to a log file.

Not a sandbox: the child runs as you. What this module does guarantee is that a runaway agent cannot outlive its time limit and that obvious
secret-looking environment variables are not handed to it."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

SECRET_NAME = re.compile(r"(TOKEN|SECRET|KEY|PASSWORD|PASSWD|CREDENTIAL|AUTH)", re.I)


@dataclass
class RunResult:
    status: str            # ok | failed | timeout | missing
    code: int | None
    seconds: float
    tail: str              # last ~2000 characters of combined output


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not SECRET_NAME.search(k)}
    env.update(extra or {})
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run(argv: list[str], cwd: Path, timeout: int, env: dict[str, str], log: Path) -> RunResult:
    log.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" else {"start_new_session": True}
    with log.open("wb") as out:
        try:
            proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **flags)
        except (FileNotFoundError, NotADirectoryError, PermissionError) as e:
            out.write(f"cannot start {argv[0]!r}: {e}\n".encode())
            return RunResult("missing", None, 0.0, f"cannot start {argv[0]!r}: {e}")
        try:
            code = proc.wait(timeout=timeout)
            status = "ok" if code == 0 else "failed"
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.wait()
            code, status = None, "timeout"
    data = log.read_bytes()
    return RunResult(status, code, round(time.monotonic() - start, 2), data[-2000:].decode("utf-8", "replace"))
