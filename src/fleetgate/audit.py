"""Append-only, hash-chained audit log: every state change of every task is one JSON line carrying the hash of the previous line."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _last_hash(self) -> str:
        if not self.path.exists():
            return "0" * 64
        last = ""
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                last = line
        return json.loads(last)["hash"] if last else "0" * 64

    def write(self, event: str, task: str = "", **data) -> dict:
        with self._lock:
            rec = {"ts": round(time.time(), 3), "event": event, "task": task, "data": data, "prev": self._last_hash()}
            rec["hash"] = hashlib.sha256(json.dumps(rec, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            with self.path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            return rec

    def verify(self) -> tuple[bool, str]:
        """(True, '') when the chain is intact, else (False, reason with line number)."""
        prev = "0" * 64
        if not self.path.exists():
            return True, ""
        for n, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                return False, f"line {n}: not valid JSON"
            claimed = rec.pop("hash", "")
            if rec.get("prev") != prev:
                return False, f"line {n}: chain broken (a line was removed, reordered or inserted)"
            if hashlib.sha256(json.dumps(rec, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest() != claimed:
                return False, f"line {n}: content changed"
            prev = claimed
        return True, ""

    def events(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x.strip()]
