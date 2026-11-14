"""Job sources.

Each source is a module with:
    NAME   human-readable name shown in messages, e.g. "Remote OK"
    parse(raw_text) -> list[Job]     pure function, used by the tests
    fetch(config)   -> list[Job]     does the network request and calls parse
Optional:
    min_interval_hours(config) -> int   fetch at most this often (for APIs with a quota)

To add a source, write a module like the existing ones and register it in
SOURCES below. The key is the name used under `sources:` in config.yml.
"""

from __future__ import annotations

import requests

from . import himalayas, indeed, jobicy, jsearch, linkedin, remoteok, weworkremotely

SOURCES = {
    "remoteok": remoteok,
    "weworkremotely": weworkremotely,
    "jsearch": jsearch,
    "himalayas": himalayas,
    "jobicy": jobicy,
    "indeed": indeed,
    "linkedin": linkedin,
}

USER_AGENT = "job-alert-bot/1.0 (personal hourly job alert script)"
TIMEOUT = 30


def http_get(
    url: str, params: dict | None = None, headers: dict | None = None, timeout: int = TIMEOUT
) -> str:
    response = requests.get(
        url, params=params, headers={"User-Agent": USER_AGENT, **(headers or {})}, timeout=timeout
    )
    response.raise_for_status()
    return response.text
