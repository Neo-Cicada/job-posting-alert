"""seen.json: subscribers, sent job IDs, the held-back queue and per-source
failure counts."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from .models import Job

SEEN_TTL = timedelta(days=7)


class State:
    def __init__(self, data: dict | None = None):
        data = data or {}
        self.initialized: bool = bool(data.get("initialized", False))
        self.seen: dict[str, str] = dict(data.get("seen", {}))  # job id -> ISO time marked
        self.pending: list[Job] = [Job.from_dict(j) for j in data.get("pending", [])]
        self.failures: dict[str, int] = dict(data.get("failures", {}))
        self.last_fetch: dict[str, str] = dict(data.get("last_fetch", {}))  # source -> ISO time
        # Telegram chat id -> ISO time joined. Chat ids only; no names are stored.
        self.subscribers: dict[str, str] = dict(data.get("subscribers", {}))

    @classmethod
    def load(cls, path: Path) -> "State":
        if not path.exists() or not path.read_text(encoding="utf-8").strip():
            return cls()
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def save(self, path: Path) -> None:
        data = {
            "initialized": self.initialized,
            "subscribers": dict(sorted(self.subscribers.items())),
            "failures": dict(sorted(self.failures.items())),
            "last_fetch": dict(sorted(self.last_fetch.items())),
            "pending": [j.to_dict() for j in self.pending],
            "seen": dict(sorted(self.seen.items())),
        }
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def is_subscribed(self, chat_id: str) -> bool:
        return str(chat_id) in self.subscribers

    def subscribe(self, chat_id: str, now: datetime) -> None:
        self.subscribers.setdefault(str(chat_id), now.isoformat())

    def unsubscribe(self, chat_id: str) -> None:
        self.subscribers.pop(str(chat_id), None)

    def is_known(self, job_id: str) -> bool:
        return job_id in self.seen or any(j.id == job_id for j in self.pending)

    def mark_seen(self, job_id: str, now: datetime) -> None:
        self.seen[job_id] = now.isoformat()

    def prune(self, now: datetime) -> None:
        """Drop seen entries older than 7 days."""
        cutoff = now - SEEN_TTL
        self.seen = {
            job_id: ts for job_id, ts in self.seen.items() if datetime.fromisoformat(ts) >= cutoff
        }

    def hours_since_fetch(self, source: str, now: datetime) -> float | None:
        if source not in self.last_fetch:
            return None
        return (now - datetime.fromisoformat(self.last_fetch[source])).total_seconds() / 3600

    def record_failure(self, source: str) -> int:
        self.failures[source] = self.failures.get(source, 0) + 1
        return self.failures[source]

    def record_success(self, source: str) -> None:
        self.failures.pop(source, None)
