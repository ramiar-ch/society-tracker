from datetime import date

from society_tracker.dedupe import ExistingKeys, dedupe, dedupe_key, normalise


def existing_with(*rows):
    keys = ExistingKeys()
    for title, organisation, link in rows:
        keys.add_row(title, organisation, link)
    return keys


def test_normalise():
    assert normalise("The Example Bank  Spring-Week Programme 2027!") == "example bank spring week"
    assert normalise("Example Bank Example Bank Spring Week") == "example bank spring week"


def test_dedupe_key(make_opp):
    opp = make_opp(link="https://www.example.com/apply")
    assert dedupe_key(opp) == ("example.com/apply", "example bank spring insight week")
    assert dedupe_key(make_opp(link=None))[0] is None


def test_link_match_against_notion(make_opp):
    existing = existing_with(("A completely different name", "Someone Else", "http://example.com/apply/?utm_source=x"))
    new, dups = dedupe([make_opp()], existing)
    assert new == [] and len(dups) == 1


def test_normalised_org_and_title_match_against_notion(make_opp):
    existing = existing_with(("The Spring Insight Week Programme 2026", "EXAMPLE BANK", None))
    new, dups = dedupe([make_opp(link="https://example.com/other")], existing)
    assert new == [] and len(dups) == 1


def test_hand_added_row_without_organisation_matches_on_title(make_opp):
    existing = existing_with(("Example Bank Spring Insight Week 2027", "", None))
    new, dups = dedupe([make_opp(link=None)], existing)
    assert new == [] and len(dups) == 1


def test_hand_added_row_with_generic_title_does_not_match(make_opp):
    existing = existing_with(("Spring Insight Week", "", None))
    new, dups = dedupe([make_opp(link=None)], existing)
    assert len(new) == 1 and dups == []


def test_different_opportunities_are_new(make_opp):
    existing = existing_with(("Summer Internship", "Example Bank", "https://example.com/summer"))
    new, dups = dedupe([make_opp()], existing)
    assert len(new) == 1 and dups == []


def test_within_run_duplicates_keep_first_and_merge(make_opp):
    first = make_opp(deadline=None, link=None, eligibility=None, source_group="Group A")
    repost = make_opp(title="Spring Insight Week 2027", source_group="Group B")
    new, dups = dedupe([first, repost], ExistingKeys())
    assert new == [first] and dups == [repost]
    assert first.source_group == "Group A"
    assert first.deadline == date(2027, 1, 15)
    assert first.link == "https://example.com/apply"
    assert first.eligibility == "UK first-year undergraduates"


def test_within_run_merge_does_not_overwrite(make_opp):
    first = make_opp(deadline=date(2027, 1, 10))
    new, _ = dedupe([first, make_opp(deadline=date(2027, 1, 15))], ExistingKeys())
    assert new[0].deadline == date(2027, 1, 10)


def test_within_run_duplicate_by_link_with_different_wording(make_opp):
    new, dups = dedupe([make_opp(), make_opp(title="Insight week for first years", organisation="Example Bank plc")], ExistingKeys())
    assert len(new) == 1 and len(dups) == 1


def test_merged_link_is_checked_against_notion(make_opp):
    existing = existing_with(("Something else", "Someone Else", "https://example.com/apply"))
    new, dups = dedupe([make_opp(title="First years week", link=None), make_opp(title="First years week")], existing)
    assert new == [] and len(dups) == 2
