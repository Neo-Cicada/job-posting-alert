from __future__ import annotations

from dataclasses import asdict, dataclass, field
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
    # Extra details for the message. Each is shown only if the source has it.
    job_type: str | None = None  # "Full-time", "Contract", ...
    work_setup: str | None = None  # "Remote", "Hybrid" or "On-site"
    level: str | None = None  # "Entry level", "Senior", ...
    tags: list[str] = field(default_factory=list)  # skills or tags, at most 5
    summary: str | None = None  # the start of the description, about 2 lines

    def to_dict(self) -> dict:
        data = asdict(self)
        data["posted_at"] = self.posted_at.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Job":
        data = dict(data)
        data["posted_at"] = datetime.fromisoformat(data["posted_at"]).astimezone(timezone.utc)
        return cls(**data)
