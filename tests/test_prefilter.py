import pytest

from society_tracker import config
from society_tracker.prefilter import is_candidate, prefilter


@pytest.mark.parametrize(
    "text",
    [
        "thanks!",
        "lol nice",
        "<Media omitted>",
        "image omitted",
        "apply now",  # keyword but far too short
        "https://example.com",  # link but far too short
        "Has anyone seen my umbrella? I left it in the lecture hall",
        "That was such a good social last night, thanks everyone for coming along",
    ],
)
def test_chatter_is_dropped(text, make_msg):
    assert not is_candidate(make_msg(text))


@pytest.mark.parametrize(
    "text",
    [
        "Example Bank are running something for first years, details here https://example.com/x",
        "Have a look at www.example.org/trading-comp if you are interested in markets",
        "Short link for the form everyone was asking about: bit.ly/example-form",
        "Example Capital are looking for first years, get your CV in by Friday please",
        "The Example Labs thing closes on 20/12 so do not leave it to the last minute",
        "Example Foundation are taking first years again this year, opens in March",
        "Example Corp summer internship for penultimate years has just been announced",
        "Applications are open for the Example Society committee SPRING WEEK panel",
        "You can sign up for the Example Bank insight day at the careers office",
    ],
)
def test_links_dates_and_keywords_are_kept(text, make_msg):
    assert is_candidate(make_msg(text))


def test_prefilter_keeps_order_and_only_candidates(make_msg):
    msgs = [
        make_msg("thanks!"),
        make_msg("Example Labs hackathon registration is open to all students this term"),
        make_msg("ok see you there"),
        make_msg("Details for the fellowship are at https://example.org/fellowship"),
    ]
    assert prefilter(msgs) == [msgs[1], msgs[3]]


def test_keywords_are_editable_in_config(make_msg, monkeypatch):
    msg = make_msg("Example Society bake sale volunteers needed outside the library")
    assert not is_candidate(msg)
    monkeypatch.setattr(config, "KEYWORDS", [*config.KEYWORDS, "volunteers"])
    assert is_candidate(msg)
