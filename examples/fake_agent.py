"""A scripted stand-in for a coding agent, used by the tests and the demo. It does exactly what its task file says - nothing smart.

Task keys (all optional): writes {path: text}, deletes [path], sleep seconds, spawn_child seconds + child_pid_file, env_probe [NAME], exit code.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

task = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))

for rel, content in task.get("writes", {}).items():
    p = Path(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
for rel in task.get("deletes", []):
    Path(rel).unlink()
if task.get("env_probe"):
    Path("env_probe.txt").write_text("".join(f"{n}={'present' if n in os.environ else 'absent'}\n" for n in task["env_probe"]), encoding="utf-8")
if task.get("spawn_child"):
    child = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({task['spawn_child']})"])
    Path(task["child_pid_file"]).write_text(str(child.pid), encoding="utf-8")
if task.get("sleep"):
    time.sleep(task["sleep"])
sys.exit(task.get("exit", 0))
