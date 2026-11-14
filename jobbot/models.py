from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone


@dataclass
class Job:
    """One job post, in the shape every source must return."""

    id: str  # unique across sources, e.g. "remoteok:1137793"
    title: str
    company: str | None
    location: str | None  # location or allowed region, as the source states it
    pay: str | None
    posted_at: datetime  # timezone-aware, UTC
    url: str
    source: str  # human-readable source name, e.g. "Remote OK"
    remote: bool = True
    always_allowed: bool = False  # True for sources that only list PH-friendly jobs

    def to_dict(self) -> dict:
        data = asdict(self)
        data["posted_at"] = self.posted_at.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Job":
        data = dict(data)
        data["posted_at"] = datetime.fromisoformat(data["posted_at"]).astimezone(timezone.utc)
        return cls(**data)
