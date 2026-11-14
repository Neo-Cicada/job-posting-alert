from datetime import timedelta

import pytest

from jobbot.matching import is_recent, job_matches, region_allowed, title_matches

from .conftest import make_job


# --- 24-hour filter ---------------------------------------------------------

@pytest.mark.parametrize(
    "age, expected",
    [
        (timedelta(0), True),
        (timedelta(hours=1), True),
        (timedelta(hours=23, minutes=59), True),
        (timedelta(hours=24), True),  # exactly 24 hours is still in
        (timedelta(hours=24, seconds=1), False),
        (timedelta(days=3), False),
        (timedelta(minutes=-5), True),  # small clock difference
        (timedelta(hours=-2), False),  # clearly in the future: bad data
    ],
)
def test_is_recent(now, age, expected):
    assert is_recent(now - age, now) is expected


# --- title matching ---------------------------------------------------------

TITLES = ["virtual assistant", "customer support"]


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Virtual Assistant", True),
        ("EXECUTIVE VIRTUAL ASSISTANT (Part Time)", True),
        ("Virtual Assistants needed", True),
        ("Customer   Support Specialist", True),  # extra spaces
        ("Customer Success Manager", False),
        ("Assistant, Virtual Events", False),
        ("Software Engineer", False),
        ("", False),
    ],
)
def test_title_contains_a_job_title(title, expected):
    assert title_matches(title, TITLES, []) is expected


def test_title_exclude_words():
    assert not title_matches("Senior Customer Support Lead", TITLES, ["senior"])
    assert not title_matches("Customer Support (SENIOR)", TITLES, ["Senior"])
    assert title_matches("Customer Support Agent", TITLES, ["senior"])


def test_exclude_matches_whole_words_only():
    # "intern" must not block "International"
    assert title_matches("International Customer Support", TITLES, ["intern"])
    assert not title_matches("Customer Support Intern", TITLES, ["intern"])


def test_no_job_titles_matches_nothing():
    assert not title_matches("Virtual Assistant", [], [])


# --- region rule ------------------------------------------------------------

@pytest.mark.parametrize(
    "location",
    [
        "Philippines",
        "Manila, Philippines",
        "Anywhere in the World",
        "Anywhere",
        "Worldwide",
        "Asia Only",
        "APAC",
        "Asia-Pacific",
        "USA, Philippines, India",
    ],
)
def test_region_allowed(location):
    assert region_allowed(make_job(location=location))


@pytest.mark.parametrize(
    "location",
    [
        "USA Only",
        "US",
        "Anywhere in the US",
        "Europe Only",
        "EMEA",
        "Latin America Only",
        "North America Only",
        "Canada Only",
        "Australia",
        "New York",
        "California, United States of America",
    ],
)
def test_region_restricted_elsewhere_is_dropped(location):
    assert not region_allowed(make_job(location=location))


def test_onsite_job_in_the_philippines_is_allowed():
    assert region_allowed(make_job(location="Cebu City", remote=False))


def test_onsite_job_elsewhere_is_dropped():
    assert not region_allowed(make_job(location="Singapore, Asia", remote=False))


def test_ph_only_source_is_always_allowed():
    assert region_allowed(make_job(location=None, remote=False, always_allowed=True))


@pytest.mark.parametrize("location", [None, "", "Remote", " remote "])
def test_unstated_region_follows_the_config_switch(location):
    job = make_job(location=location)
    assert region_allowed(job, allow_unstated=True)
    assert not region_allowed(job, allow_unstated=False)


# --- all three together -----------------------------------------------------

def test_job_matches_needs_all_three(now, config):
    assert job_matches(make_job(), config, now)
    assert not job_matches(make_job(posted_at=now - timedelta(hours=30)), config, now)
    assert not job_matches(make_job(title="Software Engineer"), config, now)
    assert not job_matches(make_job(location="USA Only"), config, now)
