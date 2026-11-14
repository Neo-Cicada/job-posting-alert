from jobbot.text import job_type_label, plain, summarize, top_tags


def test_summarize_strips_html_and_cuts_at_a_word():
    raw = "<p><strong>About</strong> the&nbsp;role<br />We need a *cloud* engineer &amp; mentor.</p><ul><li>AWS</li><li>Go</li></ul>"
    assert plain(raw) == "About the role We need a cloud engineer & mentor. AWS Go"
    assert summarize(raw, 30) == "About the role We need a…"
    assert summarize(raw) == plain(raw)  # short enough: no cut, no "…"
    assert summarize("x" * 300, 200) == "x" * 200 + "…"
    assert len(summarize("word " * 100)) <= 201
    for empty in (None, "", "  ", "<p> </p>"):
        assert summarize(empty) is None


def test_text_that_was_decoded_wrongly_is_repaired():
    assert plain("DoiTâ\x80\x99s team") == "DoiT’s team"
    assert plain("Needed â€“ now") == "Needed – now"
    assert plain("Café – ₱500") == "Café – ₱500"  # already correct: untouched


def test_job_type_label():
    assert job_type_label("FULLTIME") == "Full-time"
    assert job_type_label(["Full-Time"]) == "Full-time"
    assert job_type_label("Full Time") == "Full-time"
    assert job_type_label("Contractor") == "Contract"
    assert job_type_label(["PARTTIME", "CONTRACTOR", "PARTTIME"]) == "Part-time/Contract"
    assert job_type_label("INTERN") == "Internship"
    assert job_type_label("Seasonal") == "Seasonal"  # unknown: shown as given
    assert job_type_label(None) is None and job_type_label([]) is None and job_type_label("") is None


def test_top_tags():
    assert top_tags(["a", "b", "", "A", "c", "d", "e", "f"]) == ["a", "b", "c", "d", "e"]
    assert top_tags("SEO, Analytics, CRM Systems,  SEO, and  Data Visualization") == [
        "SEO", "Analytics", "CRM Systems", "Data Visualization",
    ]
    assert top_tags(["Full-time", "Sales", "remote"], skip=("Full-time", "Remote")) == ["Sales"]
    assert top_tags(None) == [] and top_tags("") == []
