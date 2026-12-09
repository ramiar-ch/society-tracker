from datetime import date

import pytest

from society_tracker.validate import clean_url, is_us_canada_only, validate


def test_missing_title_or_organisation_dropped(make_opp):
    kept, dropped = validate([make_opp(), make_opp(title="  "), make_opp(organisation="")])
    assert len(kept) == 1
    assert [reason for _, reason in dropped] == ["missing title", "missing organisation"]


@pytest.mark.parametrize("restricted", ["US_only", "Canada_only", "US_Canada_only", "us_only"])
def test_us_canada_only_dropped_by_classification(restricted, make_opp):
    kept, dropped = validate([make_opp(restricted_to=restricted)])
    assert kept == []
    assert dropped[0][1] == "US/Canada-only"


@pytest.mark.parametrize(
    "eligibility",
    [
        "US students only",
        "U.S. citizens only",
        "Must be a US citizen",
        "Only open to students in the United States",
        "Canada only",
        "Canadian residents only",
        "US and Canada only",
        "US work authorisation required",
    ],
)
def test_us_canada_only_dropped_by_eligibility_text(eligibility, make_opp):
    assert is_us_canada_only(eligibility)
    kept, dropped = validate([make_opp(restricted_to="unknown", eligibility=eligibility)])
    assert kept == [] and dropped[0][1] == "US/Canada-only"


@pytest.mark.parametrize(
    "eligibility",
    [
        "UK undergraduates",
        "Open to students in the UK, US and Canada",
        "Must be a US or UK student",
        "Join us only if you can commit to all three days",
        "Penultimate-year students at UK universities only",
        None,
    ],
)
def test_other_eligibility_kept(eligibility, make_opp):
    assert not is_us_canada_only(eligibility)
    assert len(validate([make_opp(restricted_to="unknown", eligibility=eligibility)])[0]) == 1


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("https://example.com/apply?utm_source=whatsapp&utm_medium=social", "https://example.com/apply"),
        ("https://example.com/apply?fbclid=abc&gclid=def&mc_cid=1&mc_eid=2&igshid=3", "https://example.com/apply"),
        ("https://example.com/apply?role=analyst&utm_campaign=x&year=1", "https://example.com/apply?role=analyst&year=1"),
        ("https://Example.COM/Apply/", "https://example.com/Apply"),
        ("http://example.com/apply", "http://example.com/apply"),
        ("https://example.com/", "https://example.com"),
        ("https://example.com/apply.", "https://example.com/apply"),
        ("www.example.org/trading-comp", "https://www.example.org/trading-comp"),
    ],
)
def test_clean_url(raw, cleaned):
    assert clean_url(raw) == cleaned


@pytest.mark.parametrize("raw", [None, "", "not a url", "https://", "ftp://example.com/file", "mailto:someone@example.com", "https://localhost/x"])
def test_invalid_urls_become_none(raw):
    assert clean_url(raw) is None


def test_validate_cleans_link_and_whitespace(make_opp):
    kept, _ = validate([make_opp(title="  Spring   Insight\nWeek ", organisation="Example  Bank", link="https://example.com/apply/?utm_source=wa")])
    assert kept[0].title == "Spring Insight Week"
    assert kept[0].organisation == "Example Bank"
    assert kept[0].link == "https://example.com/apply"


@pytest.mark.parametrize(
    ("title", "cleaned"),
    [
        ("Example Bank Spring Insight Week", "Spring Insight Week"),
        ("example bank spring insight week", "spring insight week"),
        ("Example Bank's Spring Insight Week", "Spring Insight Week"),
        ("The Example Bank Spring Insight Week", "Spring Insight Week"),
        ("Example Bank: Spring Insight Week", "Spring Insight Week"),
        ("Example Bank - Spring Insight Week", "Spring Insight Week"),
        ("Spring Insight Week - Example Bank", "Spring Insight Week"),
        ("Spring Insight Week at Example Bank", "Spring Insight Week"),
        ("Spring Insight Week (Example Bank)", "Spring Insight Week"),
        ("Spring Insight Week", "Spring Insight Week"),
        ("Example Bank", "Example Bank"),
        ("Example Banking Week", "Example Banking Week"),
    ],
)
def test_organisation_removed_from_title(title, cleaned, make_opp):
    kept, _ = validate([make_opp(title=title)])
    assert kept[0].title == cleaned


def test_invalid_link_cleared_but_opportunity_kept(make_opp):
    kept, dropped = validate([make_opp(link="see the group description")])
    assert kept[0].link is None and dropped == []


def test_implausible_deadlines_cleared_and_noted(make_opp):
    notes = []
    kept, dropped = validate(
        [
            make_opp(title="Far", deadline=date(2030, 1, 1)),
            make_opp(title="Past", deadline=date(2026, 12, 1)),
            make_opp(title="Fine", deadline=date(2027, 1, 15)),
        ],
        notes,
    )
    assert dropped == []
    assert [o.deadline for o in kept] == [None, None, date(2027, 1, 15)]
    assert len(notes) == 2 and "Far" in notes[0] and "Past" in notes[1]


def test_validate_does_not_modify_its_input(make_opp):
    opp = make_opp(link="https://example.com/apply?utm_source=wa")
    validate([opp])
    assert opp.link == "https://example.com/apply?utm_source=wa"
