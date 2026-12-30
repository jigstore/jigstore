import random
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from jigstore.chart.render import SpecError
from jigstore.ics import render_calendar, render_ics, render_vcf
from jigstore.registry import Jig
from jigstore.testing import check_jig

EXAMPLE = {
    "events": [{"title": "Kickoff", "start": "2026-03-02T10:00", "minutes": 60, "tz": "Europe/Berlin"}],
}
CARDS = {"contacts": [{"name": "Ana Diaz", "phones": ["+1 555 0100"]}]}

JIG = Jig(
    name="ics",
    summary="events or contacts -> a calendar file (.ics) or a vCard file (.vcf) that Google, Apple and Outlook import",
    render=lambda spec, fmt="ics", base_dir=None: render_calendar(spec, fmt, base_dir),
    formats=("ics", "vcf"),
    default="ics",
    example=EXAMPLE,
    example_by_format={"vcf": CARDS},
    package="jigstore.ics",
)


def unfold(text):
    """Check the RFC 5545 line rules by hand, then return the logical lines."""
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    raw = text[:-2].split("\r\n")
    for line in raw:
        assert len(line.encode("utf-8")) <= 75, line
    logical = []
    for line in raw:
        if line.startswith(" "):
            logical[-1] += line[1:]
        else:
            logical.append(line)
    return logical


def balanced(lines):
    stack = []
    for x in lines:
        if x.startswith("BEGIN:"):
            stack.append(x[6:])
        elif x.startswith("END:"):
            assert stack.pop() == x[4:]
    assert not stack


def prop(lines, name):
    return [x for x in lines if x.startswith(name + ":") or x.startswith(name + ";")]


class Contract(unittest.TestCase):
    def test_check_jig(self):
        check_jig(JIG)


class Calendar(unittest.TestCase):
    def test_structure_and_required_properties(self):
        lines = unfold(render_ics(EXAMPLE))
        balanced(lines)
        self.assertEqual(lines[:2], ["BEGIN:VCALENDAR", "VERSION:2.0"])
        self.assertIn("PRODID:-//jigstore//ics//EN", lines)
        self.assertEqual(len(prop(lines, "UID")), 1)
        self.assertRegex(prop(lines, "DTSTAMP")[0], r"^DTSTAMP:\d{8}T\d{6}Z$")
        event = lines[lines.index("BEGIN:VEVENT") :]
        self.assertEqual(prop(event, "DTSTART"), ["DTSTART;TZID=Europe/Berlin:20260302T100000"])
        self.assertEqual(prop(event, "DTEND"), ["DTEND;TZID=Europe/Berlin:20260302T110000"])

    def test_every_zone_has_a_vtimezone_with_the_real_offsets(self):
        lines = unfold(render_ics(EXAMPLE))
        i = lines.index("BEGIN:VTIMEZONE")
        block = "\n".join(lines[i : lines.index("END:VTIMEZONE") + 1])
        self.assertIn("TZID:Europe/Berlin", block)
        self.assertIn("TZOFFSETFROM:+0100\nTZOFFSETTO:+0200", block)
        self.assertIn("TZOFFSETFROM:+0200\nTZOFFSETTO:+0100", block)
        self.assertIn("BEGIN:DAYLIGHT", block)
        self.assertIn("BEGIN:STANDARD", block)

    def test_zone_without_clock_changes(self):
        lines = unfold(
            render_ics({"events": [{"title": "a", "start": "2026-03-02T10:00", "minutes": 30, "tz": "Asia/Kolkata"}]})
        )
        self.assertEqual(lines.count("BEGIN:STANDARD"), 1)
        self.assertNotIn("BEGIN:DAYLIGHT", lines)
        self.assertIn("TZOFFSETTO:+0530", lines)

    def test_utc_event_uses_z_and_no_vtimezone(self):
        text = render_ics({"events": [{"title": "a", "start": "2026-03-02T10:00", "minutes": 90, "tz": "UTC"}]})
        self.assertIn("DTSTART:20260302T100000Z", text)
        self.assertIn("DTEND:20260302T113000Z", text)
        self.assertNotIn("VTIMEZONE", text)

    def test_8_hour_event_across_us_clock_change_is_elapsed_time(self):
        ev = {"title": "Deploy", "start": "2026-03-07T20:00", "minutes": 480, "tz": "America/New_York"}
        lines = unfold(render_ics({"events": [ev]}))
        end = prop(lines, "DTEND")[0]
        # 20:00 EST + 8 real hours = 05:00 EDT the next day (9 hours on the wall clock).
        self.assertEqual(end, "DTEND;TZID=America/New_York:20260308T050000")
        ny = ZoneInfo("America/New_York")
        s = datetime(2026, 3, 7, 20, tzinfo=ny)
        e = datetime(2026, 3, 8, 5, tzinfo=ny)
        self.assertEqual(e.astimezone(timezone.utc) - s.astimezone(timezone.utc), timedelta(hours=8))
        # The block carries the 2026 change on 8 March at 02:00 local time.
        self.assertIn("DTSTART:20260308T020000", "\n".join(lines))

    def test_fall_back_event_and_doubled_end_time(self):
        ev = {"title": "a", "start": "2026-10-31T20:00", "minutes": 480, "tz": "America/New_York"}
        self.assertIn("DTEND;TZID=America/New_York:20261101T030000", render_ics({"events": [ev]}).replace("\r\n", "\n"))
        # 00:30 EDT + 60 min = 01:30 EDT (first). + 120 min = 01:30 EST (second): wall time is doubled, so UTC is written.
        ev = {"title": "a", "start": "2026-11-01T00:30", "minutes": 120, "tz": "America/New_York"}
        self.assertIn("DTEND:20261101T063000Z", render_ics({"events": [ev]}))

    def test_end_as_wall_clock(self):
        ev = {"title": "a", "start": "2026-03-07T20:00", "end": "2026-03-08T05:00", "tz": "America/New_York"}
        self.assertIn("DTEND;TZID=America/New_York:20260308T050000", render_ics({"events": [ev]}))
        with self.assertRaises(SpecError):
            render_ics({"events": [dict(ev, end="2026-03-07T19:00")]})

    def test_missing_or_doubled_wall_times_are_refused(self):
        for start in ("2026-03-08T02:30", "2026-11-01T01:30"):
            with self.assertRaises(SpecError):
                render_ics({"events": [{"title": "a", "start": start, "minutes": 5, "tz": "America/New_York"}]})

    def test_escaping(self):
        ev = {
            "title": "Plan, review; ship\\now",
            "start": "2026-03-02T10:00",
            "minutes": 30,
            "tz": "UTC",
            "description": "a\nb",
        }
        text = render_ics({"events": [ev]})
        self.assertIn("SUMMARY:Plan\\, review\\; ship\\\\now\r\n", text)
        self.assertIn("DESCRIPTION:a\\nb\r\n", text)

    def test_folding_keeps_utf8_characters_whole(self):
        desc = "Agenda \U0001f600 " + "\u4f1a\u8b70\u306e\u8a73\u7d30 " * 20 + "x" * 100
        ev = {"title": "t", "start": "2026-03-02T10:00", "minutes": 30, "tz": "UTC", "description": desc}
        text = render_ics({"events": [ev]})
        lines = unfold(text)  # asserts every physical line is at most 75 octets
        self.assertGreater(text.count("\r\n "), 3)
        self.assertEqual(prop(lines, "DESCRIPTION")[0], "DESCRIPTION:" + desc.replace(",", "\\,"))
        text.encode("utf-8").decode("utf-8")
        for part in text.split("\r\n"):
            self.assertNotIn("\ufffd", part)

    def test_exactly_75_octets_is_not_folded(self):
        ev = {"title": "x" * (75 - len("SUMMARY:")), "start": "2026-03-02T10:00", "minutes": 30, "tz": "UTC"}
        self.assertNotIn("\r\n ", render_ics({"events": [ev]}))
        ev["title"] += "x"
        self.assertIn("\r\n x\r\n", render_ics({"events": [ev]}))

    def test_uid_is_stable_and_dtstamp_defaults_to_first_start(self):
        a, b = render_ics(EXAMPLE), render_ics(EXAMPLE)
        self.assertEqual(a, b)
        self.assertIn("DTSTAMP:20260302T090000Z", a)
        self.assertIn("UID:", a)
        text = render_ics(dict(EXAMPLE, stamp="2026-01-01T00:00"))
        self.assertIn("DTSTAMP:20260101T000000Z", text)
        self.assertNotIn("@STAMP@", text)
        other = render_ics({"events": [dict(EXAMPLE["events"][0], title="Other")]})
        self.assertNotEqual(prop(unfold(a), "UID"), prop(unfold(other), "UID"))
        given = render_ics({"events": [dict(EXAMPLE["events"][0], uid="abc-1@example.com")]})
        self.assertIn("UID:abc-1@example.com", given)

    def test_duplicate_uid_refused(self):
        e = dict(EXAMPLE["events"][0], uid="same")
        with self.assertRaises(SpecError):
            render_ics({"events": [e, dict(e, title="b")]})

    def test_all_day_end_is_next_day_and_days(self):
        one = unfold(render_ics({"events": [{"title": "Holiday", "start": "2026-12-25"}]}))
        self.assertEqual(prop(one, "DTSTART"), ["DTSTART;VALUE=DATE:20261225"])
        self.assertEqual(prop(one, "DTEND"), ["DTEND;VALUE=DATE:20261226"])
        three = unfold(render_ics({"events": [{"title": "Trip", "start": "2026-12-30", "days": 3}]}))
        self.assertEqual(prop(three, "DTEND"), ["DTEND;VALUE=DATE:20270102"])
        span = unfold(render_ics({"events": [{"title": "Trip", "start": "2026-12-30", "end": "2027-01-01"}]}))
        self.assertEqual(prop(span, "DTEND"), ["DTEND;VALUE=DATE:20270102"])
        self.assertNotIn("VTIMEZONE", "".join(one))

    def test_yearly_ordinal_rule_is_pinned_to_the_start_month(self):
        ev = {
            "title": "Audit",
            "start": "2026-10-30T09:00",
            "minutes": 30,
            "tz": "Europe/London",
            "repeat": {"freq": "yearly", "days": ["-1FR"], "count": 3},
        }
        lines = unfold(render_ics({"events": [ev]}))
        self.assertEqual(prop(lines, "RRULE"), ["RRULE:FREQ=YEARLY;COUNT=3;BYDAY=-1FR;BYMONTH=10"])

    def test_contacts_with_an_ics_path_say_what_to_do(self):
        with self.assertRaisesRegex(SpecError, r"contacts need an output path ending in \.vcf"):
            render_ics({"contacts": [{"name": "Ana Diaz"}]})

    def test_monthly_last_friday_with_one_skipped_date(self):
        ev = {
            "title": "Review",
            "start": "2026-04-24T15:00",
            "minutes": 45,
            "tz": "Europe/London",
            "repeat": {"freq": "monthly", "days": ["-1FR"], "count": 6, "skip": ["2026-05-29"]},
        }
        lines = unfold(render_ics({"events": [ev]}))
        self.assertEqual(prop(lines, "RRULE"), ["RRULE:FREQ=MONTHLY;COUNT=6;BYDAY=-1FR"])
        self.assertEqual(prop(lines, "EXDATE"), ["EXDATE;TZID=Europe/London:20260529T150000"])
        self.assertTrue(
            datetime(2026, 5, 29).weekday() == 4 and datetime(2026, 6, 1).month - 5 == 1
        )  # 29 May is the last Friday

    def test_repeat_until_is_utc_for_timed_and_a_date_for_all_day(self):
        t = {
            "title": "a",
            "start": "2026-03-02T10:00",
            "minutes": 30,
            "tz": "Europe/Berlin",
            "repeat": {"freq": "weekly", "until": "2026-06-01", "days": ["MO"]},
        }
        self.assertIn("RRULE:FREQ=WEEKLY;UNTIL=20260601T215959Z;BYDAY=MO", render_ics({"events": [t]}))
        d = {"title": "a", "start": "2026-03-02", "repeat": {"freq": "daily", "until": "2026-03-09"}}
        self.assertIn("RRULE:FREQ=DAILY;UNTIL=20260309", render_ics({"events": [d]}))

    def test_timezone_block_covers_a_repeating_series(self):
        ev = {
            "title": "a",
            "start": "2026-01-05T09:00",
            "minutes": 30,
            "tz": "America/New_York",
            "repeat": {"freq": "weekly", "until": "2028-06-01"},
        }
        text = render_ics({"events": [ev]})
        for year in ("2026", "2027", "2028"):
            self.assertIn(f"DTSTART:{year}0308T020000" if year == "2026" else f"DTSTART:{year}", text)

    def test_reminder(self):
        ev = dict(EXAMPLE["events"][0], remind=15)
        lines = unfold(render_ics({"events": [ev]}))
        balanced(lines)
        self.assertIn("TRIGGER:-PT15M", lines)
        self.assertIn("ACTION:DISPLAY", lines)

    def test_tz_at_top_level_and_missing_tz(self):
        ev = {"title": "a", "start": "2026-03-02T10:00", "minutes": 30}
        self.assertIn("TZID=Asia/Tokyo", render_ics({"events": [ev], "tz": "Asia/Tokyo"}))
        with self.assertRaises(SpecError) as c:
            render_ics({"events": [ev]})
        self.assertIn("tz", str(c.exception))

    def test_bad_input_gets_a_clear_error(self):
        ok = EXAMPLE["events"][0]
        bad = [
            dict(ok, titel="x"),
            dict(ok, tz="Mars/Base"),
            dict(ok, tz="../etc"),
            dict(ok, start="2026-02-30T10:00"),
            dict(ok, start="tomorrow"),
            dict(ok, start="1850-01-01T10:00"),
            dict(ok, minutes=0),
            dict(ok, minutes=True),
            dict(ok, title=""),
            dict(ok, title="a\x00b"),
            dict(ok, end="2026-03-02T11:00"),
            dict(ok, url="javascript:x"),
            dict(ok, repeat={"freq": "weakly"}),
            dict(ok, repeat={"freq": "weekly", "count": 2, "until": "2026-09-01"}),
            dict(ok, repeat={"freq": "weekly", "days": ["-1FR"]}),
            dict(ok, repeat={"freq": "monthly", "skip": ["2026-01-01"]}),
            {"title": "x", "start": "2026-03-02", "minutes": 5},
        ]
        for ev in bad:
            with self.assertRaises(SpecError, msg=ev):
                render_ics({"events": [ev]})
        with self.assertRaises(SpecError) as c:
            render_ics({"events": [dict(ok, titel="x")]})
        self.assertIn('did you mean "title"', str(c.exception))
        for spec in ({"events": []}, {"evnts": []}, {"events": ["x"]}, {}):
            with self.assertRaises(SpecError):
                render_ics(spec)

    def test_fuzz_never_crashes(self):
        rng = random.Random(7)
        pieces = [
            "2026-03-08T02:30",
            "2026-11-01T01:30",
            "2026-12-25",
            5,
            -1,
            None,
            "x",
            "UTC",
            "Pacific/Auckland",
            [],
            {},
        ]
        keys = [
            "title",
            "start",
            "end",
            "minutes",
            "days",
            "tz",
            "repeat",
            "skip",
            "remind",
            "uid",
            "freq",
            "until",
            "count",
        ]
        for _ in range(400):
            ev = {rng.choice(keys): rng.choice(pieces) for _ in range(rng.randrange(1, 6))}
            if rng.random() < 0.5:
                ev["repeat"] = {rng.choice(keys): rng.choice(pieces) for _ in range(rng.randrange(0, 4))}
            try:
                render_ics({"events": [ev]})
            except SpecError:
                pass


class VCard(unittest.TestCase):
    SPEC = {
        "contacts": [
            {
                "name": "Jos\u00e9 \u00c1lvarez-Mu\u00f1oz",
                "family": "\u00c1lvarez-Mu\u00f1oz",
                "given": "Jos\u00e9",
                "org": "Caf\u00e9 Rojo, S.A.",
                "phones": [
                    {"type": "cell", "number": "+34 600 123 456"},
                    {"type": "work", "number": "+34 91 555 0100"},
                ],
                "emails": ["jose@example.com"],
                "address": {"street": "Calle Mayor 1", "city": "Madrid", "country": "Spain", "type": "work"},
                "note": "Likes; commas, too",
            }
        ]
    }

    def test_accents_and_two_phones(self):
        text = render_vcf(self.SPEC)
        lines = unfold(text)
        balanced(lines)
        self.assertEqual(lines[:2], ["BEGIN:VCARD", "VERSION:3.0"])
        self.assertIn("FN:Jos\u00e9 \u00c1lvarez-Mu\u00f1oz", lines)
        self.assertIn("N:\u00c1lvarez-Mu\u00f1oz;Jos\u00e9;;;", lines)
        self.assertIn("TEL;TYPE=CELL:+34 600 123 456", lines)
        self.assertIn("TEL;TYPE=WORK:+34 91 555 0100", lines)
        self.assertIn("ORG:Caf\u00e9 Rojo\\, S.A.", lines)
        self.assertIn("NOTE:Likes\\; commas\\, too", lines)
        self.assertIn("ADR;TYPE=WORK:;;Calle Mayor 1;Madrid;;;Spain", lines)
        self.assertIn("EMAIL;TYPE=INTERNET:jose@example.com", lines)

    def test_name_split_and_two_cards(self):
        text = render_vcf({"contacts": [{"name": "Ana Maria Diaz"}, {"name": "Prince"}]})
        self.assertIn("N:Diaz;Ana Maria;;;", text)
        self.assertIn("N:Prince;;;;", text)
        self.assertEqual(text.count("BEGIN:VCARD"), 2)

    def test_long_note_folds(self):
        lines = unfold(render_vcf({"contacts": [{"name": "A B", "note": "\u00e9" * 200}]}))
        self.assertEqual(prop(lines, "NOTE")[0], "NOTE:" + "\u00e9" * 200)

    def test_bad_contacts(self):
        for c in (
            {"name": ""},
            {"name": "A", "phones": ["call me"]},
            {"name": "A", "phones": [{"type": "pager", "number": "123"}]},
            {"name": "A", "emails": ["nope"]},
            {"name": "A", "phone": ["123"]},
            {"name": "A", "address": "Pune"},
            {"name": "A", "url": "ftp://x"},
        ):
            with self.assertRaises(SpecError, msg=c):
                render_vcf({"contacts": [c]})
        with self.assertRaises(SpecError):
            render_calendar(CARDS, "pdf")


if __name__ == "__main__":
    unittest.main()
