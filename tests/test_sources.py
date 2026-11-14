"""Parse saved sample responses. No network calls."""

import json
from datetime import datetime, timezone

from jobbot.matching import is_recent, region_allowed
from jobbot.sources import SOURCES, himalayas, jobicy, jsearch, remoteok, weworkremotely

from .conftest import FIXTURES


def test_every_source_has_the_shared_interface():
    for module in SOURCES.values():
        assert isinstance(module.NAME, str)
        assert callable(module.parse) and callable(module.fetch)


def test_remoteok_parse():
    jobs = remoteok.parse((FIXTURES / "remoteok.json").read_text())
    assert len(jobs) == 8  # the legal notice at the top is skipped
    job = jobs[0]
    assert job.id == "remoteok:1137793"
    assert job.title == "Software Engineer AI Tooling"
    assert job.company == "Supabase"
    assert job.location is None
    assert job.pay is None
    assert job.posted_at == datetime(2026, 11, 13, 0, 0, 15, tzinfo=timezone.utc)
    assert job.url.startswith("https://remoteOK.com/remote-jobs/")
    assert job.source == "Remote OK"
    assert all(j.posted_at.tzinfo is not None for j in jobs)


def test_remoteok_unescapes_html_entities():
    raw = '[{"id": "1", "epoch": "1794528015", "position": "Client Support &amp; Booking", "company": "A &amp; B"}]'
    job = remoteok.parse(raw)[0]
    assert (job.title, job.company) == ("Client Support & Booking", "A & B")


def test_remoteok_pay():
    assert remoteok._pay(0, 0) is None
    assert remoteok._pay(60000, 90000) == "$60,000–$90,000/yr"
    assert remoteok._pay(0, 90000) == "$90,000/yr"
    assert remoteok._pay(21, 21) == "$21"


def test_remoteok_region_rule_on_real_data():
    jobs = {j.location: j for j in remoteok.parse((FIXTURES / "remoteok.json").read_text())}
    assert region_allowed(jobs["Anywhere in the World"])
    assert region_allowed(jobs[None], allow_unstated=True)
    assert not region_allowed(jobs[None], allow_unstated=False)
    for restricted in ("US", "EMEA", "Australia", "New York", "Menlo Park"):
        assert not region_allowed(jobs[restricted]), restricted


def test_weworkremotely_parse():
    jobs = weworkremotely.parse((FIXTURES / "weworkremotely.rss").read_text())
    assert len(jobs) == 9
    job = jobs[0]
    assert job.title == "SEO & Digital Marketing Specialist"
    assert job.company == "Pavago"
    assert job.location == "Anywhere in the World"
    assert job.posted_at == datetime(2026, 11, 13, 21, 41, 29, tzinfo=timezone.utc)
    assert job.url == "https://weworkremotely.com/remote-jobs/pavago-seo-digital-marketing-specialist"
    assert job.id == "weworkremotely:" + job.url
    assert job.source == "We Work Remotely"


def test_weworkremotely_region_rule_on_real_data():
    jobs = weworkremotely.parse((FIXTURES / "weworkremotely.rss").read_text())
    allowed = {j.location for j in jobs if region_allowed(j, allow_unstated=False)}
    assert allowed == {"Anywhere in the World", "Asia Only"}
    dropped = {j.location for j in jobs} - allowed
    assert {"USA Only", "Canada Only", "Europe Only", "Latin America Only"} <= dropped
    assert "California, United States of America" in dropped


def test_24_hour_filter_on_real_data(now):
    jobs = remoteok.parse((FIXTURES / "remoteok.json").read_text())
    recent = [j.id for j in jobs if is_recent(j.posted_at, now)]
    assert recent == []  # newest sample is 26 hours before the test "now"
    wwr = weworkremotely.parse((FIXTURES / "weworkremotely.rss").read_text())
    assert all(is_recent(j.posted_at, now) for j in wwr)


# --- JSearch ----------------------------------------------------------------

def test_jsearch_parse():
    jobs = jsearch.parse((FIXTURES / "jsearch.json").read_text())
    assert len(jobs) == 6
    job = jobs[1]
    assert job.id == "jsearch:5YaT_8f-PbrCI-fGAAAAAA=="
    assert job.title == "EA TO FOUNDER / MARKETING + CREATIVE OPERATIONS"
    assert job.location == "Philippines"
    assert job.pay is None
    assert job.posted_at == datetime(2026, 11, 13, 5, 0, tzinfo=timezone.utc)
    assert job.url == "https://ph.indeed.com/viewjob?jk=e5b2045687a4c26e"
    assert job.source == "Indeed via JSearch"
    assert jobs[4].location == "Philippines (+136 others)"


def test_jsearch_region_rule_on_real_data():
    jobs = jsearch.parse((FIXTURES / "jsearch.json").read_text())
    by_location = {j.location: j for j in jobs}
    assert region_allowed(by_location["Philippines"], allow_unstated=False)
    assert region_allowed(by_location["Philippines (+136 others)"], allow_unstated=False)
    assert not region_allowed(by_location["Canada"])
    assert not region_allowed(by_location["Mozambique"])
    # no location at all: follows the allow_unstated_region switch
    assert region_allowed(by_location[None], allow_unstated=True)
    assert not region_allowed(by_location[None], allow_unstated=False)


def test_jsearch_pay_and_missing_posting_time():
    raw = json.dumps({"status": "OK", "data": [
        {"job_uid": "a", "job_title": "VA \n 0 - 6,000", "job_apply_link": "https://x/a",
         "job_posted_at_datetime_utc": "2026-11-13T18:30:00.000Z", "job_city": "Makati",
         "job_country": "PH", "job_min_salary": 25000, "job_max_salary": 35000,
         "job_salary_currency": "PHP", "job_salary_period": "MONTH"},
        {"job_uid": "b", "job_title": "VA", "job_apply_link": "https://x/b"},
    ]})
    jobs = jsearch.parse(raw)
    assert len(jobs) == 1  # the post with no posting time is skipped
    assert jobs[0].title == "VA 0 - 6,000"  # line breaks in titles are flattened
    assert jobs[0].pay == "PHP 25,000–35,000/mo"
    assert jobs[0].location == "Makati, Philippines"
    assert jobs[0].posted_at == datetime(2026, 11, 13, 18, 30, tzinfo=timezone.utc)


def test_jsearch_error_response_raises():
    import pytest

    with pytest.raises(ValueError):
        jsearch.parse('{"status": "ERROR", "error": {"message": "quota exceeded"}}')


def test_jsearch_needs_api_key(monkeypatch):
    import pytest

    monkeypatch.delenv("JSEARCH_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="JSEARCH_API_KEY"):
        jsearch.fetch({"job_titles": ["virtual assistant"]})


def test_jsearch_interval_fits_the_monthly_quota():
    for titles in (1, 2, 3, 5, 10):
        config = {"job_titles": ["x"] * titles, "jsearch": {"monthly_requests": 200}}
        hours = jsearch.min_interval_hours(config)
        assert (24 * 31 / hours) * titles <= 200
    assert jsearch.min_interval_hours({"job_titles": ["a", "b"]}) == 9


# --- Himalayas --------------------------------------------------------------

def test_himalayas_parse():
    jobs = himalayas.parse((FIXTURES / "himalayas.json").read_text())
    assert len(jobs) == 13
    job = jobs[3]
    assert job.title == "Virtual Assistant (Property Management)"
    assert job.company == "Remote VA"
    assert job.location == "Philippines"
    assert job.posted_at == datetime.fromtimestamp(1794602013, tz=timezone.utc)
    assert job.url.startswith("https://himalayas.app/")  # their terms: use applicationLink
    assert job.id.startswith("himalayas:https://himalayas.app/companies/")
    assert job.source == "Himalayas"
    assert jobs[7].pay == "USD 2,000–3,000/mo"
    assert jobs[5].pay == "USD 560/fortnightly"


def test_himalayas_location_and_region_rule():
    assert himalayas._location([]) == "Worldwide"
    assert himalayas._location(["Japan", "Malaysia", "Philippines"]) == "Philippines, Japan, Malaysia"
    long_list = ["American Samoa", "Australia", "Bangladesh", "Fiji", "Philippines"]
    assert himalayas._location(long_list) == "Philippines, American Samoa, Australia (+2 others)"
    jobs = himalayas.parse((FIXTURES / "himalayas.json").read_text())
    dropped = {j.location for j in jobs if not region_allowed(j, allow_unstated=False)}
    assert dropped == {"Brazil", "United States"}


# --- Jobicy -----------------------------------------------------------------

def test_jobicy_parse():
    jobs = jobicy.parse((FIXTURES / "jobicy.json").read_text())
    assert len(jobs) == 8
    job = jobs[0]
    assert job.id == "jobicy:162073"
    assert job.title == "Outbound Growth Associate"
    assert job.company == "SmithRx"
    assert job.location == "USA"
    assert job.pay == "USD 80,800–114,000/yr"
    assert job.posted_at == datetime(2026, 11, 13, 18, 54, 39, tzinfo=timezone.utc)
    assert job.url == "https://jobicy.com/jobs/162073-outbound-growth-associate"
    assert job.source == "Jobicy"


def test_jobicy_region_rule_on_real_data():
    jobs = jobicy.parse((FIXTURES / "jobicy.json").read_text())
    allowed = {j.location for j in jobs if region_allowed(j, allow_unstated=False)}
    assert allowed == {"Philippines"}
