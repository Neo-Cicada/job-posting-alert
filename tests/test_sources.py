"""Parse saved sample responses. No network calls."""

import json
from datetime import datetime, timezone

from jobbot.matching import is_recent, region_allowed
from jobbot.sources import (
    SOURCES, himalayas, indeed, jobicy, jsearch, linkedin, remoteok, weworkremotely,
)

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
    assert jobs[0].id == "jsearch:DyI0VJgibDCJY_iYAAAAAA=="
    assert job.id == "indeed:e5b2045687a4c26e"  # same id as the Indeed source gives it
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
    monkeypatch.delenv("OPENWEBNINJA_API_KEY", raising=False)
    for source in (jsearch, indeed, linkedin):
        with pytest.raises(RuntimeError, match="OPENWEBNINJA_API_KEY"):
            source.fetch({"job_titles": ["virtual assistant"]})


def test_either_key_name_works(monkeypatch):
    monkeypatch.delenv("OPENWEBNINJA_API_KEY", raising=False)
    monkeypatch.setenv("JSEARCH_API_KEY", "old-name")
    assert jsearch.api_key() == "old-name"
    monkeypatch.setenv("OPENWEBNINJA_API_KEY", "new-name")
    assert jsearch.api_key() == "new-name"


def test_jsearch_gives_indeed_and_linkedin_posts_their_own_ids():
    def job_id(link):
        return jsearch._job_id({"job_apply_link": link}, "uid")

    assert job_id("https://ph.indeed.com/viewjob?jk=e5b2045687a4c26e") == "indeed:e5b2045687a4c26e"
    assert job_id("http://ph.indeed.com/job/virtual-assistant-c184acbcda095b92") == "indeed:c184acbcda095b92"
    assert (
        job_id("https://ph.linkedin.com/jobs/view/executive-assistant-at-taskus-4464244687?x=1")
        == "linkedin:4464244687"
    )
    assert job_id("https://www.linkedin.com/jobs/view/4464244687") == "linkedin:4464244687"
    assert job_id("https://jobgether.com/offer/6af6bcd1081ddfee") == "jsearch:uid"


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


# --- Indeed -----------------------------------------------------------------

def test_indeed_parse():
    jobs = indeed.parse((FIXTURES / "indeed.json").read_text())
    assert len(jobs) == 8
    job = jobs[3]
    assert job.id == "indeed:13469a08439c2a82"
    assert job.title == "Virtual Assistant - Account Representative for Ecommerce"
    assert job.company == "The Virtual Navigators"
    assert job.location == "Philippines"
    assert job.pay == "PHP 20,000 - PHP 30,000 a month"
    assert job.posted_at == datetime(2026, 11, 14, 3, 25, 37, tzinfo=timezone.utc)
    assert job.url.startswith("https://ph.indeed.com/job/")  # the API gives http://
    assert job.source == "Indeed"
    assert jobs[1].pay is None


def test_indeed_adds_the_country_so_city_only_locations_pass(now):
    jobs = indeed.parse((FIXTURES / "indeed.json").read_text())
    assert [j.location for j in jobs[:3]] == [
        "Work from Home, Philippines",
        "Clark Freeport Zone, Philippines",
        "Cebu City, Philippines",
    ]
    assert all(region_allowed(j, allow_unstated=False) for j in jobs)
    other = indeed.parse(json.dumps({"data": [
        {"job_uid": "a" * 16, "job_title": "VA", "job_apply_link": "https://x/a",
         "job_posted_at_timestamp": 1794601152, "job_location": "Austin, TX", "job_country": "US"},
    ]}))[0]
    assert other.location == "Austin, TX, US"
    assert not region_allowed(other)


def test_indeed_error_response_raises():
    import pytest

    with pytest.raises(ValueError):
        indeed.parse('{"status": "ERROR", "error": {"message": "quota exceeded"}}')


# --- LinkedIn ---------------------------------------------------------------

def test_linkedin_parse():
    jobs = linkedin.parse((FIXTURES / "linkedin.json").read_text())
    assert len(jobs) == 10
    job = jobs[4]
    assert job.id == "linkedin:4489302047"
    assert job.title == "Real Estate Virtual Assistant"
    assert job.company == "ClearDesk"
    assert job.location == "Philippines"
    assert job.pay is None
    assert job.url == (
        "https://ph.linkedin.com/jobs/view/real-estate-virtual-assistant-at-cleardesk-4489302047"
    )
    assert job.source == "LinkedIn"
    assert jobs[8].pay == "₱1,000,000.00/yr - ₱1,300,000.00/yr"
    assert all(region_allowed(j, allow_unstated=False) for j in jobs)


def test_linkedin_posting_time_comes_from_the_label_when_the_fetch_time_is_known():
    raw = (FIXTURES / "linkedin.json").read_text()
    fetched = datetime(2026, 11, 14, 17, 45, tzinfo=timezone.utc)  # when the sample was saved
    # Without the fetch time only the date is known, so a post from "18 hours
    # ago" looks 41 hours old and would fail the 24-hour rule.
    by_date = linkedin.parse(raw)
    assert by_date[4].posted_at == datetime(2026, 11, 13, tzinfo=timezone.utc)
    assert not is_recent(by_date[4].posted_at, fetched)
    by_label = linkedin.parse(raw, fetched)
    assert by_label[4].posted_at == datetime(2026, 11, 13, 23, 45, tzinfo=timezone.utc)
    assert by_label[0].posted_at == datetime(2026, 11, 14, 0, 45, tzinfo=timezone.utc)
    assert by_label[5].posted_at == datetime(2026, 11, 13, 17, 45, tzinfo=timezone.utc)  # "1 day ago"
    assert all(is_recent(j.posted_at, fetched) for j in by_label)


def test_indeed_and_linkedin_intervals_fit_their_own_quota():
    config = {"job_titles": ["a", "b"], "indeed": {"monthly_requests": 100}}
    assert indeed.min_interval_hours(config) == 17
    assert linkedin.min_interval_hours(config) == 9  # no setting: 200, like JSearch


# --- extra details shown in the message ----------------------------------------

def test_indeed_details():
    jobs = indeed.parse((FIXTURES / "indeed.json").read_text())
    job = jobs[3]
    assert (job.job_type, job.work_setup, job.level) == ("Full-time", "Remote", None)
    assert job.tags == ["Promotion to permanent employee", "Paid training"]  # "Full-time", "Remote" left out
    assert job.summary.startswith("Job Title: Ecommerce Account Analyst - Virtual Assistant")
    assert job.summary.endswith("…") and len(job.summary) <= 201 and "*" not in job.summary
    # "Work from Home" counts as remote even though Indeed's flag says no,
    # and a job that is not flagged remote is not called on-site.
    assert (jobs[0].job_type, jobs[0].work_setup) == ("Part-time", "Remote")
    assert jobs[1].work_setup is None
    assert jobs[2].job_type is None


def test_linkedin_details():
    jobs = linkedin.parse((FIXTURES / "linkedin.json").read_text())
    assert (jobs[0].job_type, jobs[0].work_setup, jobs[0].level) == ("Full-time", None, "Mid-Senior level")
    assert jobs[1].level is None  # "Not Applicable" or missing
    assert jobs[5].work_setup == "Remote"
    assert jobs[0].tags == []
    assert jobs[0].summary.startswith("Administrative Assistant Compensation: $1400-$2500 USD Per Month!")


def test_jsearch_details():
    raw = json.dumps({"data": [{
        "job_uid": "a", "job_title": "VA", "job_apply_link": "https://x/a",
        "job_posted_at_timestamp": 1794601152, "job_location": "Philippines",
        "job_employment_types": ["CONTRACTOR"], "job_is_remote": True,
        "job_description": "Line one.\n\nLine two.",
    }]})
    job = jsearch.parse(raw)[0]
    assert (job.job_type, job.work_setup, job.summary) == ("Contract", "Remote", "Line one. Line two.")
    old = jsearch.parse((FIXTURES / "jsearch.json").read_text())[0]  # sample without a description
    assert old.summary is None and old.work_setup is None


def test_remoteok_details():
    jobs = remoteok.parse((FIXTURES / "remoteok_details.json").read_text())
    assert (jobs[0].job_type, jobs[0].work_setup, jobs[0].level) == (None, "Remote", None)
    assert jobs[0].tags == ["web3", "sys admin", "finance", "exec", "content writing"]
    assert jobs[0].summary.startswith("About the Role We are looking for a Global Partnerships BD Lead")
    assert "DoiT’s" in jobs[1].summary  # the feed sends this as "DoiTâ\x80\x99s"


def test_weworkremotely_details():
    jobs = weworkremotely.parse((FIXTURES / "weworkremotely_details.rss").read_text())
    assert (jobs[0].job_type, jobs[0].work_setup) == ("Full-time", "Remote")
    assert jobs[0].tags == ["Communication Skills"]
    assert jobs[0].summary.startswith("This is a remote position.")  # "Headquarters: ... URL: ..." is dropped
    assert jobs[1].job_type == "Contract"
    assert len(jobs[1].tags) == 5


def test_himalayas_details():
    jobs = himalayas.parse((FIXTURES / "himalayas_details.json").read_text())
    assert (jobs[0].job_type, jobs[0].work_setup, jobs[0].level) == ("Full-time", "Remote", "Senior")
    assert (jobs[1].job_type, jobs[1].level) == ("Contract", "Mid-level")
    assert jobs[0].tags == []
    assert jobs[0].summary.startswith("helps companies in the US and Europe hire experienced engineers")


def test_jobicy_details():
    jobs = jobicy.parse((FIXTURES / "jobicy_details.json").read_text())
    assert (jobs[0].job_type, jobs[0].work_setup, jobs[0].level) == ("Full-time", "Remote", "Director")
    assert jobs[1].level is None  # Jobicy says "Any"
    assert jobs[0].summary.startswith("Unstructured is defining the standard")


def test_monthly_requests_0_means_no_limit():
    config = {"job_titles": ["a", "b", "c"]}
    for source, section in ((jsearch, "jsearch"), (indeed, "indeed"), (linkedin, "linkedin")):
        config[section] = {"monthly_requests": 0}
        assert source.min_interval_hours(config) == 0  # fetch_all treats 0 as "every run"
