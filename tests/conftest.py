from datetime import datetime, timezone
from pathlib import Path

import pytest

from jobbot.models import Job

FIXTURES = Path(__file__).parent / "fixtures"
# The fixtures were saved on 2026-11-14; tests use this as "now".
NOW = datetime(2026, 11, 14, 2, 0, tzinfo=timezone.utc)


@pytest.fixture
def now():
    return NOW


@pytest.fixture
def config():
    return {
        "job_titles": ["virtual assistant", "customer support"],
        "exclude": [],
        "sources": {"remoteok": True, "weworkremotely": True},
        "allow_unstated_region": True,
    }


def make_job(**overrides) -> Job:
    data = dict(
        id="test:1",
        title="Virtual Assistant",
        company="Acme",
        location="Anywhere in the World",
        pay=None,
        posted_at=NOW,
        url="https://example.com/job/1",
        source="Test",
        remote=True,
    )
    data.update(overrides)
    return Job(**data)
