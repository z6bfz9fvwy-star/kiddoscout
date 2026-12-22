from __future__ import annotations

import datetime as dt
import json
import os
import unittest

from kiddoscout_pipeline.http import Fetcher
from kiddoscout_pipeline.sources import apl_html, apl_rss, assabet_rss, ical, jsonld_events, libcal, recurring, tribe_json, wp_event_slug
from kiddoscout_pipeline.sources.base import SourceContext
from kiddoscout_pipeline.timeutil import TZ, fmt

try:
    from .helpers import DATA, FIXTURES, read_fixture
except ImportError:  # run via `unittest discover -s tests`
    from helpers import DATA, FIXTURES, read_fixture

NOW = dt.datetime(2026, 12, 21, 8, 0, tzinfo=TZ)


def ctx(now=NOW):
    return SourceContext(fetcher=Fetcher(fixture_dir=FIXTURES), now=now, data_dir=os.path.join(DATA, "austin-tx"))


class AplTests(unittest.TestCase):
    def test_parse_fixture(self):
        evs = apl_rss.parse(read_fixture("apl-rss.xml"))
        self.assertGreater(len(evs), 50)
        e = evs[0]
        self.assertTrue(e["url"].startswith("https://library.austintexas.gov/event/"))
        self.assertIsNotNone(e["start"].tzinfo)
        self.assertTrue(e["venueName"])  # "Carver Branch - ..." split off
        self.assertNotIn(" - ", e["venueName"])

    def test_adult_programs_filtered(self):
        cfg = {"urls": ["u1", "u2"], "fixtures": ["apl-rss.xml", "apl-rss-fresh.xml"]}
        titles = [e["title"] for e in apl_rss.fetch(cfg, ctx())]
        self.assertTrue(titles)
        import re
        adult_titles = [t for t in titles if not re.search(r"\b(jr|teens?|tweens?|kids?|family)\b", t, re.I)]
        for bad in ("Yoga", "Talk Time", "Book Club", "Tech Savvy Seniors", "Practiquemos"):
            self.assertFalse(any(bad.lower() in t.lower() for t in adult_titles), bad)
        self.assertTrue(any("Books and Babies" in t or "Storytime" in t for t in titles))

    def test_slug_rules(self):
        self.assertFalse(apl_rss.apl_kid_relevant("health-wellness", "Family Yoga", ""))
        self.assertTrue(apl_rss.apl_kid_relevant("storytimes", "Storytime", ""))
        self.assertFalse(apl_rss.apl_kid_relevant("programs-workshops", "Senior Social Hour", "for kids"))
        self.assertTrue(apl_rss.apl_kid_relevant("programs-workshops", "Teen Anime Club", ""))


class AplHtmlTests(unittest.TestCase):
    def test_parse_when(self):
        s, e, all_day = apl_html.parse_when("Monday, December 21 - 1:00 PM to 3:00 PM", NOW)
        self.assertEqual((fmt(s), fmt(e), all_day), ("2026-12-21T13:00:00-06:00", "2026-12-21T15:00:00-06:00", False))
        s, e, _ = apl_html.parse_when("Wednesday, January 6 - 10:15 AM to 11:15 AM", NOW)
        self.assertEqual(fmt(s), "2027-01-06T10:15:00-06:00")
        s, e, all_day = apl_html.parse_when("Saturday, January 9", NOW)
        self.assertTrue(all_day)
        self.assertIsNone(apl_html.parse_when("Someday soon", NOW))

    def test_fixture_pages(self):
        evs = apl_html.fetch({"fixtures": ["apl-events-p0.html", "apl-events-p1.html"]}, ctx())
        self.assertGreater(len(evs), 20)
        for e in evs:
            self.assertTrue(e["url"].startswith("https://library.austintexas.gov/event/"))
            self.assertTrue(e["venueName"])
            if "ages" in e:
                self.assertLessEqual(e["ages"]["minMonths"], e["ages"]["maxMonths"])
        self.assertTrue(any("ages" in e for e in evs))
        self.assertTrue(any(e["end"] for e in evs))


class LibcalTests(unittest.TestCase):
    def test_fetch_excludes_adult_only(self):
        cfg = {"host": "roundrocktexas.libcal.com", "cid": 19825, "fixtures": ["libcal-roundrock.json"],
               "excludeAudiences": ["Adults (ages 18+)"], "kidAudiences": ["Young Children (birth-6 years)"]}
        evs = libcal.fetch(cfg, ctx())
        self.assertTrue(evs)
        for e in evs:
            self.assertNotEqual(e.get("audiences"), ["Adults (ages 18+)"])
            self.assertTrue(e["url"].startswith("https://roundrocktexas.libcal.com/"))

    def test_audience_ages_union(self):
        self.assertEqual(libcal.audience_ages(["Young Children (birth-6 years)", "Teens (ages 13-18)"]),
                         {"minMonths": 0, "maxMonths": 216})
        self.assertIsNone(libcal.audience_ages(["Children", "Teens"]))


class AssabetTests(unittest.TestCase):
    def test_parse(self):
        evs = assabet_rss.parse(read_fixture("assabet-laketravis.rss"))
        self.assertTrue(evs)
        with_end = [e for e in evs if e["end"]]
        self.assertTrue(with_end)
        self.assertTrue(all(e["end"] > e["start"] for e in with_end))

    def test_end_parsing(self):
        start = dt.datetime(2026, 12, 21, 10, 30, tzinfo=TZ)
        self.assertEqual(assabet_rss.end_from_text(start, "Monday, December 21, 2026 10:30—11:00 AM").hour, 11)
        start = dt.datetime(2026, 12, 21, 12, 0, tzinfo=TZ)
        self.assertEqual(assabet_rss.end_from_text(start, "12:00—2:00 PM").hour, 14)


ICS = """BEGIN:VCALENDAR
BEGIN:VTIMEZONE
TZID:America/Chicago
BEGIN:STANDARD
DTSTART:20241103T020000
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:a1
SUMMARY:Toddler Storytime\\, with songs
DESCRIPTION:Line one\\nLine two that is folded
  over two lines
DTSTART;TZID=America/Chicago:20261222T103000
DTEND;TZID=America/Chicago:20261222T110000
LOCATION:Main Library\\, 123 Main St
CATEGORIES:Kids,Family
URL:https://example.org/a1
END:VEVENT
BEGIN:VEVENT
UID:a2
SUMMARY:UTC event
DTSTART:20261223T160000Z
END:VEVENT
BEGIN:VEVENT
UID:a3
SUMMARY:All day fair
DTSTART;VALUE=DATE:20261224
DTEND;VALUE=DATE:20261225
END:VEVENT
BEGIN:VEVENT
UID:w1
SUMMARY:Weekly Lego
DTSTART;TZID=America/Chicago:20261221T160000
DTEND;TZID=America/Chicago:20261221T170000
RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=5
EXDATE;TZID=America/Chicago:20261223T160000
END:VEVENT
BEGIN:VEVENT
UID:w1
RECURRENCE-ID;TZID=America/Chicago:20261228T160000
SUMMARY:Weekly Lego (moved)
DTSTART;TZID=America/Chicago:20261228T170000
END:VEVENT
BEGIN:VEVENT
UID:c1
SUMMARY:Cancelled thing
STATUS:CANCELLED
DTSTART:20261222T160000Z
END:VEVENT
END:VCALENDAR
"""


class IcalTests(unittest.TestCase):
    def setUp(self):
        self.events = ical.to_raw(ical.parse_events(ICS), NOW, NOW + dt.timedelta(days=45))
        self.by_title = {}
        for e in self.events:
            self.by_title.setdefault(e["title"], []).append(e)

    def test_text_and_tzid(self):
        e = self.by_title["Toddler Storytime, with songs"][0]
        self.assertEqual(fmt(e["start"]), "2026-12-22T10:30:00-06:00")
        self.assertEqual(fmt(e["end"]), "2026-12-22T11:00:00-06:00")
        self.assertIn("Line two that is folded over two lines", e["html"])
        self.assertEqual(e["venueName"], "Main Library")
        self.assertEqual(e["categories"], ["Kids", "Family"])

    def test_utc_and_date(self):
        self.assertEqual(fmt(self.by_title["UTC event"][0]["start"]), "2026-12-23T10:00:00-06:00")
        fair = self.by_title["All day fair"][0]
        self.assertTrue(fair["allDay"])
        self.assertIsNone(fair["end"])

    def test_rrule_exdate_override(self):
        starts = sorted(fmt(e["start"]) for e in self.by_title["Weekly Lego"])
        # COUNT=5 → 21, 23(ex), 28(overridden), 30, Jan 4
        self.assertEqual(starts, ["2026-12-21T16:00:00-06:00", "2026-12-30T16:00:00-06:00", "2027-01-04T16:00:00-06:00"])
        self.assertEqual(len(self.by_title["Weekly Lego (moved)"]), 1)

    def test_cancelled_dropped(self):
        self.assertNotIn("Cancelled thing", self.by_title)

    def test_civicplus_fixture(self):
        cfg = {"url": "u", "fixture": "ical-taylor-library.ics", "eventUrl": "https://www.taylortx.gov/Calendar.aspx?CID=15"}
        evs = ical.fetch(cfg, ctx())
        self.assertTrue(evs)
        self.assertTrue(all(e["url"].startswith("https://") for e in evs))
        self.assertFalse(any("calendar.aspx?EID" in e["html"] for e in evs))


class TribeTests(unittest.TestCase):
    def test_fixture(self):
        evs = tribe_json.fetch({"url": "u", "fixtures": ["tribe-wildflower.json"]}, ctx())
        self.assertTrue(evs)
        self.assertTrue(all(e["url"].startswith("https://") for e in evs))
        self.assertTrue(all(e["start"].tzinfo for e in evs))

    def test_parse_event(self):
        e = tribe_json.parse_event({"id": 1, "title": "Egg Hunt &#8211; Kids", "description": "<p>Fun</p>", "start_date": "2027-03-20 10:00:00",
                                    "end_date": "2027-03-20 12:00:00", "all_day": False, "url": "https://x", "cost": "Free",
                                    "categories": [{"name": "Kids"}], "tags": [],
                                    "venue": {"venue": "Old Settlers Park", "city": "Round Rock", "geo_lat": "30.5", "geo_lng": "-97.6"}})
        self.assertEqual(e["title"], "Egg Hunt – Kids")
        self.assertEqual(e["venueName"], "Old Settlers Park")
        self.assertEqual(e["lat"], 30.5)
        self.assertEqual(e["cost"], "Free")


class JsonLdTests(unittest.TestCase):
    def test_extract(self):
        page = """<script type="application/ld+json">{"@context":"https://schema.org","@graph":[
          {"@type":"WebPage"},{"@type":"ChildrensEvent","name":"Puppet Show","startDate":"2026-12-26T10:00:00-06:00",
           "location":{"@type":"Place","name":"Hall","address":{"streetAddress":"1 Main St","addressLocality":"Austin","postalCode":"78701"}},
           "offers":{"price":"0"}}]}</script>"""
        evs = jsonld_events.extract_events(page)
        self.assertEqual(len(evs), 1)
        raw = jsonld_events.to_raw(evs[0], "https://p")
        self.assertEqual(raw["venueName"], "Hall")
        self.assertEqual(raw["cost"], "Free")
        self.assertEqual(raw["city"], "Austin")

    def test_fixture(self):
        evs = jsonld_events.fetch({"urls": ["u"], "fixtures": ["jsonld-longcenter.html"]}, ctx())
        self.assertTrue(evs)


class WpSlugTests(unittest.TestCase):
    def test_fixture(self):
        items = json.loads(read_fixture("wp-bullock.json"))
        evs = wp_event_slug.parse(items)
        self.assertTrue(evs)
        self.assertTrue(all(e["allDay"] and e["start"].hour == 0 for e in evs))


class RecurringTests(unittest.TestCase):
    def test_nth_weekday_and_excludes(self):
        e = {"id": "x", "title": {"en": "First Sunday"}, "url": "https://x", "rule": {"weekdays": [7], "nth": [1], "start": "10:00"},
             "excludeDates": ["2027-01-03"], "validTo": "2027-03-31"}
        days = recurring.occurrences(e, dt.date(2026, 12, 21), 120)
        self.assertEqual([d.isoformat() for d in days], ["2027-02-07", "2027-03-07"])

    def test_last_weekday(self):
        e = {"rule": {"weekdays": [6], "nth": [-1]}}
        days = recurring.occurrences(e, dt.date(2027, 1, 1), 40)
        self.assertEqual([d.isoformat() for d in days], ["2027-01-30"])

    def test_data_file_entries_are_verified(self):
        progs = recurring.load(os.path.join(DATA, "austin-tx", "recurring.json"))
        self.assertTrue(progs)
        for p in progs:
            self.assertTrue(p.get("sourceUrl", "").startswith("http"), p["id"])
            self.assertRegex(p.get("verifiedAt", ""), r"^\d{4}-\d{2}-\d{2}$")
        evs = recurring.fetch({}, ctx())
        self.assertTrue(evs)
        self.assertTrue(all(e["start"] >= NOW.replace(hour=0) for e in evs))


if __name__ == "__main__":
    unittest.main()
