from datetime import datetime
from pathlib import Path

from society_tracker.parse import parse_export, parse_lines
from society_tracker.readers.export_reader import read_all_exports, read_exports

FIXTURES = Path(__file__).parent.parent / "fixtures"


def test_android_fixture():
    msgs = parse_export(FIXTURES / "android_sample.txt")
    assert len(msgs) == 8
    assert {m.group for m in msgs} == {"android_sample"}
    assert msgs[0].ts == datetime(2026, 12, 8, 9, 15)
    assert msgs[0].sender == "Student A"
    assert msgs[0].text == "Hi all, welcome to the group!"


def test_iphone_fixture():
    msgs = parse_export(FIXTURES / "iphone_sample.txt")
    assert len(msgs) == 7
    assert msgs[0].ts == datetime(2026, 12, 7, 14, 10, 45)
    assert msgs[0].sender == "Student G"
    assert msgs[-1].ts == datetime(2026, 12, 9, 20, 5, 12)


def test_group_name_defaults_to_file_name_and_can_be_overridden():
    assert parse_export(FIXTURES / "iphone_sample.txt", group="Example AI Society")[0].group == "Example AI Society"


def test_multiline_messages_are_joined():
    android = parse_export(FIXTURES / "android_sample.txt")[1]
    assert android.text.startswith("Example Bank Spring Insight Week")
    assert android.text.count("\n") == 2
    assert android.text.endswith("Places are limited so get in early!")
    iphone = parse_export(FIXTURES / "iphone_sample.txt")[1]
    assert iphone.text.splitlines()[-1].startswith("Register by 10 January")


def test_system_messages_are_skipped():
    for name in ("android_sample.txt", "iphone_sample.txt"):
        text = " ".join(m.text for m in parse_export(FIXTURES / name))
        assert "end-to-end encrypted" not in text
        assert "invite link" not in text
        assert "created" not in text
        assert "changed the group description" not in text


def test_invisible_characters_are_stripped():
    for name in ("android_sample.txt", "iphone_sample.txt"):
        for m in parse_export(FIXTURES / name):
            assert "\u200e" not in m.text and "\u200f" not in m.text
    msgs, _ = parse_lines(["\u200e[09/12/2026, 21:05:12] Student A: \u200eimage omitted"], "g")
    assert msgs[0].text == "image omitted"


def test_media_placeholders_are_kept_as_text():
    assert "<Media omitted>" in [m.text for m in parse_export(FIXTURES / "android_sample.txt")]


def test_two_and_four_digit_years():
    msgs, _ = parse_lines(["09/12/26, 21:05 - Student A: two", "09/12/2026, 21:06 - Student A: four"], "g")
    assert [m.ts for m in msgs] == [datetime(2026, 12, 9, 21, 5), datetime(2026, 12, 9, 21, 6)]


def test_day_first_dates():
    msgs, _ = parse_lines(["03/04/2026, 10:00 - Student A: ambiguous", "12/25/2026, 10:00 - Student A: month first"], "g")
    assert msgs[0].ts == datetime(2026, 4, 3, 10, 0)
    assert msgs[1].ts == datetime(2026, 12, 25, 10, 0)


def test_am_pm_and_optional_seconds():
    msgs, _ = parse_lines(
        [
            "9/12/26, 8:05 pm - Student A: evening",
            "[09/12/2026, 12:15:30 AM] Student B: just after midnight",
            "[09/12/2026, 9:05\u202fPM] Student C: narrow space",
            "09/12/2026, 12:00 PM - Student D: noon",
        ],
        "g",
    )
    assert [m.ts for m in msgs] == [
        datetime(2026, 12, 9, 20, 5),
        datetime(2026, 12, 9, 0, 15, 30),
        datetime(2026, 12, 9, 21, 5),
        datetime(2026, 12, 9, 12, 0),
    ]


def test_message_text_may_contain_colons_and_timestamps():
    msgs, _ = parse_lines(["09/12/2026, 21:05 - Student A: Talk at 18:30: room 2", "see you on 10/12/2026, 18:30 sharp"], "g")
    assert len(msgs) == 1
    assert msgs[0].text == "Talk at 18:30: room 2\nsee you on 10/12/2026, 18:30 sharp"


def test_unparseable_lines_are_counted():
    msgs, skipped = parse_lines(["stray line before any message", "31/02/2026, 10:00 - Student A: bad date", "09/12/2026, 21:05 - Student A: fine"], "g")
    assert [m.text for m in msgs] == ["fine"]
    assert skipped == 2


def test_read_all_exports_reads_every_txt_file():
    msgs = read_all_exports(FIXTURES)
    assert {m.group for m in msgs} == {"android_sample", "iphone_sample"}
    assert len(msgs) == 15
    assert read_exports(FIXTURES)[1] == 0
