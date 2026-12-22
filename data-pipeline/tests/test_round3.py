"""Regression tests for the round-3 QA fixes (English names, event quality, multi-day events,
venue splitting, new city sources, gates)."""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

from kiddoscout_pipeline import normalize as nz
from kiddoscout_pipeline.build import build_region, in_window, regression_errors, to_event, VenueMatcher
from kiddoscout_pipeline.city_parks import to_place
from kiddoscout_pipeline import osm_filter
from kiddoscout_pipeline.http import Fetcher
from kiddoscout_pipeline.sources import ical, revize_calendar, withapps_connect
from kiddoscout_pipeline.sources.base import SourceContext
from kiddoscout_pipeline.timeutil import TZ, fmt

try:
    from .helpers import DATA, FIXTURES, read_fixture
except ImportError:  # run via `unittest discover -s tests`
    from helpers import DATA, FIXTURES, read_fixture

NOW = dt.datetime(2026, 12, 21, 8, 0, tzinfo=TZ)
with open(os.path.join(DATA, "austin-tx", "region.json"), encoding="utf-8") as _f:
    REGION = json.load(_f)
CITIES = osm_filter.city_lookup(REGION)


with open(os.path.join(DATA, "austin-tx", "venues.json"), encoding="utf-8") as _f:
    VENUES = json.load(_f)["venues"]


def matcher(places=()):
    return VenueMatcher(REGION, VENUES, list(places))


def raw(title, **kw):
    r = {"guid": title, "title": title, "html": kw.pop("html", ""), "start": kw.pop("start", NOW + dt.timedelta(days=1)),
         "end": None, "allDay": False, "url": "https://example.org/e", "categories": []}
    r.update(kw)
    return r


DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "austin-tx")


class EnglishNamesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        rep = build_region("austin-tx", cls.tmp, fixtures=FIXTURES, now=NOW, env={}, verbose=False,
                           cache_dir=tempfile.mkdtemp())
        with open(rep.out_path, encoding="utf-8") as f:
            cls.bundle = json.load(f)
        cls.report = rep

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_no_chinese_place_or_city_names(self):
        for p in self.bundle["places"]:
            self.assertNotIn("zh", p["name"], p["id"])
        for a in self.bundle["region"]["areas"]:
            self.assertIn("zh", a["name"])  # area (direction) names stay bilingual
            for c in a["cities"]:
                self.assertNotIn("zh", c["name"], c["id"])

    def test_no_transliterated_place_names_in_chinese_text(self):
        texts = [self.bundle["region"]["name"].get("zh", "")]
        for p in self.bundle["places"]:
            texts.append(p["summary"].get("zh", ""))
            texts += [t.get("zh", "") for t in p.get("tips", [])]
            for k in ("text", "freeDays"):
                texts.append((p["price"].get(k) or {}).get("zh", ""))
            texts.append(((p.get("hours") or {}).get("note") or {}).get("zh", ""))
        for e in self.bundle["events"]:
            texts += [e["title"].get("zh", ""), (e.get("summary") or {}).get("zh", "")]
        bad = [t for t in texts if nz.has_transliteration(t)]
        self.assertEqual(bad, [])

    def test_per_city_counts_reported(self):
        self.assertIn("pflugerville", self.report.city_counts)
        self.assertGreater(self.report.city_counts["georgetown"]["events"], 0)
        self.assertGreater(self.report.city_counts["hutto"]["events"], 0)


class EventQualityTests(unittest.TestCase):
    def test_non_outings_excluded_everywhere(self):
        for t in ["Study Hall @ Westbank", "VICTORY Tutoring", "CPR Certification for Teens and Adults",
                  "Slow Flow Yoga with True Nature Yoga", "2026 Winter Reading Challenge", "2026 Winter Reading Challenge ends today!",
                  "Adulting 101 for Teens – Take 10 CPR, AED and Fire Extinguisher Training",
                  "Library closing early at 5:00 pm", "SAT Prep", "Free SAT Practice Test", "PSAT Strategies", "First Aid Certification", "End of Vivien WuShuan Burns: Water and Imagination"]:
            self.assertTrue(nz.is_non_outing(t), t)
            self.assertIsNone(to_event(raw(t, kidChecked=True), {"id": "s", "name": "S"}, matcher(), {}, []), t)
        for t in ["Toddler Yoga Storytime with ATX Yoga Girl", "Family Yoga @ Laura's", "Kids' Meditation and Yoga with Chelsea",
                  "Sat. Family Storytime", "Lego Sat!", "Story Time - Sat", "Sensory Sat: Family Play", "First Aid for Kids"]:
            self.assertFalse(nz.is_non_outing(t), t)

    def test_classification_examples(self):
        self.assertEqual(nz.classify("Trail of Lights")[0], "holiday")
        self.assertNotIn("stem", nz.classify("Family Pajama Day! Hot Coco and Games"))
        self.assertEqual(nz.classify("Toddler Time")[0], "storytime")
        self.assertEqual(nz.classify("Preschool Play @ Laura's")[0], "playgroup")

    def test_ages_examples(self):
        e = to_event(raw("Family Yoga @ Laura's", kidChecked=True, ages={"minMonths": 156, "maxMonths": 216}),
                     {"id": "s", "name": "S"}, matcher(), {}, [])
        self.assertEqual((e.ages.minMonths, e.ages.maxMonths), (0, 216))
        e = to_event(raw("Baby Bloomers at Thinkery", kidChecked=True,
                         html="Thinkery opens early for babies and toddlers."), {"id": "s", "name": "S"}, matcher(), {}, [])
        self.assertEqual((e.ages.minMonths, e.ages.maxMonths), (0, 36))
        e = to_event(raw("Toddlertime", kidChecked=True, ages={"minMonths": 0, "maxMonths": 83}), {"id": "s", "name": "S"}, matcher(), {}, [])
        self.assertEqual((e.ages.minMonths, e.ages.maxMonths), (12, 36))
        e = to_event(raw("Tween Clay Creations (ages 9-12)"), {"id": "s", "name": "S"}, matcher(), {}, [])
        self.assertEqual((e.ages.minMonths, e.ages.maxMonths), (108, 155))


class MultiDayTests(unittest.TestCase):
    ICS = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:f1\nSUMMARY:Kids Festival\nDTSTART;VALUE=DATE:20261224\n"
           "DTEND;VALUE=DATE:20261227\nURL:https://example.org/f\nEND:VEVENT\nBEGIN:VEVENT\nUID:f2\nSUMMARY:One day fair\n"
           "DTSTART;VALUE=DATE:20261228\nDTEND;VALUE=DATE:20261229\nURL:https://example.org/g\nEND:VEVENT\nEND:VCALENDAR\n")

    def test_all_day_end_convention(self):
        raws = ical.to_raw(ical.parse_events(self.ICS), NOW, NOW + dt.timedelta(days=45))
        evs = {r["title"]: to_event(r, {"id": "s", "name": "S", "kid": {"mode": "all"}}, matcher(), {}, []) for r in raws}
        fest = evs["Kids Festival"]
        self.assertTrue(fest.allDay)
        self.assertEqual(fest.start, "2026-12-24T00:00:00-06:00")
        self.assertEqual(fest.end, "2026-12-26T23:59:59-06:00")  # DTEND is exclusive
        self.assertIsNone(evs["One day fair"].end)

    def test_in_progress_event_kept(self):
        self.assertTrue(in_window("2026-12-19T00:00:00-06:00", NOW, end_iso="2026-12-26T23:59:59-06:00"))
        self.assertFalse(in_window("2026-12-19T00:00:00-06:00", NOW))
        self.assertFalse(in_window("2026-12-19T10:00:00-06:00", NOW, end_iso="2026-12-19T11:00:00-06:00"))

    def test_monthly_bysetpos(self):
        start = dt.datetime(2027, 1, 13, 18, 30, tzinfo=TZ)
        days = ical.expand(start, "FREQ=MONTHLY;INTERVAL=1;BYSETPOS=2;BYDAY=WE", [], NOW, NOW + dt.timedelta(days=90))
        self.assertEqual([d.date().isoformat() for d in days], ["2027-01-13", "2027-02-10", "2027-03-10"])
        days = ical.expand(dt.datetime(2027, 1, 23, 13, 0, tzinfo=TZ), "FREQ=MONTHLY;BYDAY=-1SA", [], NOW, NOW + dt.timedelta(days=70))
        self.assertEqual([d.date().isoformat() for d in days], ["2027-01-30", "2027-02-27"])


class VenueTests(unittest.TestCase):
    def test_split_name_and_address(self):
        self.assertEqual(nz.split_venue("City Hall Trail - 1102 Lohmans Crossing Rd. Lakeway TX 78734"),
                         ("City Hall Trail", "1102 Lohmans Crossing Rd. Lakeway TX 78734"))
        self.assertEqual(nz.split_venue("Lakeway TX 78734"), ("", "Lakeway TX 78734"))
        self.assertEqual(nz.split_venue("<p>Dickey Givens Community Center"), ("Dickey Givens Community Center", ""))

    def test_venue_entries_resolve_coordinates(self):
        m = matcher()
        v = m.match(raw("x", venueName="City Hall Trail - 1102 Lohmans Crossing Rd. Lakeway TX 78734"), {"id": "lakeway-city", "name": "L"})
        self.assertEqual(v.name, "City Hall Trail")
        self.assertIsNotNone(v.geo)
        self.assertEqual(v.cityId, "lakeway")
        v = m.match(raw("x", venueName="Georgetown Recreation Center Aerobics Room"), {"id": "georgetown-city", "name": "G"})
        self.assertEqual(v.name, "Georgetown Recreation Center")
        self.assertIsNotNone(v.geo)
        v = m.match(raw("x", venueName="Menchaca Road Branch", city="Austin"), {"id": "apl-events", "name": "APL"})
        self.assertIsNotNone(v.geo)
        v = m.match(raw("x", venueName="16957 Lavonde Drive, Bee Cave, TX, 78738"), {"id": "lake-travis-library", "name": "LT"})
        self.assertEqual(v.cityId, "bee-cave")
        self.assertEqual(v.address.line1, "16957 Lavonde Drive")


class NewSourceTests(unittest.TestCase):
    def ctx(self):
        return SourceContext(fetcher=Fetcher(fixture_dir=FIXTURES), now=NOW)

    def test_revize_parse_and_recurrence(self):
        items = json.loads(read_fixture("revize-georgetown.json"))
        evs = revize_calendar.parse(items, {"calendars": ["Library", "Library: Kids"], "eventUrl": "https://x"}, NOW,
                                    NOW + dt.timedelta(days=45))
        self.assertTrue(evs)
        self.assertTrue(all(e["url"].startswith("https://") for e in evs))
        self.assertTrue(all("%3C" not in e["html"] and "<" not in e["html"] for e in evs))

    def test_withapps_hutto(self):
        cfg = {"base": "https://connect.huttotx.gov", "cid": 24, "organizers": ["Hutto Public Library", "Hutto Parks & Recreation"],
               "fixtures": ["withapps-hutto-p1.json", "withapps-hutto-p2.json", "withapps-hutto-p3.json"],
               "detailFixtures": {k: v for k, v in [(f.split("-")[-1].split(".")[0], f) for f in os.listdir(FIXTURES)
                                                     if f.startswith("withapps-hutto-") and f.endswith(".html")]}}
        evs = withapps_connect.fetch(cfg, self.ctx())
        self.assertTrue(evs)
        for e in evs:
            self.assertIsNotNone(e["start"].tzinfo)
            self.assertNotEqual(e["start"].hour, 0)
            # the listing's date is UTC; the detail page has the local one
            f = next((f for i, f in cfg["detailFixtures"].items() if i in e["url"]), None)
            if f:
                with open(os.path.join(FIXTURES, f), encoding="utf-8") as fh:
                    self.assertEqual(withapps_connect.parse_detail_field(fh.read(), "Event Date"), e["start"].strftime("%b %d, %Y"))

    def test_city_park_to_place(self):
        p = {"name": "Stone Hill Park", "line1": "1124 Town Center Dr", "zip": "78660", "city": "Pflugerville",
             "features": ["Dog Park", "Pavilion", "Playground", "Restrooms", "Splash Pad"], "sourceUrl": "https://x",
             "geo": {"lat": 30.45, "lon": -97.6}}
        pl = to_place(p, CITIES, "2026-12-21")
        self.assertEqual(pl["id"], "pflugerville-stone-hill-park")
        self.assertEqual(pl["categories"], ["park", "playground", "splashPad"])
        self.assertTrue(pl["amenities"]["restrooms"] and pl["amenities"]["waterPlay"])
        self.assertNotIn("zh", pl["name"])
        self.assertIsNone(to_place(dict(p, features=["Coming in 2026!", "Playground"]), CITIES, "2026-12-21"))
        self.assertIsNone(to_place(dict(p, features=["Picnic", "Restrooms"]), CITIES, "2026-12-21"))


class OsmCacheFallbackTests(unittest.TestCase):
    def test_truncated_cache_falls_back_to_previous(self):
        with tempfile.TemporaryDirectory() as d:
            prev = build_region("austin-tx", os.path.join(d, "prev"), fixtures=FIXTURES, now=NOW, env={}, verbose=False,
                                cache_dir=os.path.join(d, "c0"))
            cache = os.path.join(d, "cache")
            os.makedirs(cache)
            with open(os.path.join(cache, "osm-austin-tx.json"), "w") as f:
                f.write('{"elements": [')  # truncated download
            from kiddoscout_pipeline.sources import osm_overpass
            orig = osm_overpass.download

            def boom(*a, **k):
                raise RuntimeError("overpass down")
            osm_overpass.download = boom
            try:
                fixtures = os.path.join(d, "fx")
                shutil.copytree(FIXTURES, fixtures)
                with redirect_stdout(io.StringIO()):
                    rep = build_region("austin-tx", os.path.join(d, "out"), previous_url=prev.out_path, now=NOW, env={},
                                       verbose=False, cache_dir=cache, refresh_osm=True, allow_regression=True,
                                       only="recurring")
            finally:
                osm_overpass.download = orig
            osm = next(s for s in rep.sources if s["id"] == "osm")
            self.assertTrue(osm["usedFallback"])
            with open(prev.out_path, encoding="utf-8") as f:
                prev_osm = [p for p in json.load(f)["places"] if p.get("sourceId") == "osm"]
            self.assertEqual(osm["eventCount"], len(prev_osm))
            self.assertTrue(any("cache unusable" in n for n in rep.notes))


class GateTests(unittest.TestCase):
    def test_refuses_to_publish_without_osm_places(self):
        src = [{"id": f"s{i}", "kind": "events", "ok": True, "eventCount": 5} for i in range(6)]
        b = {"places": [{}] * 121, "events": [{}] * 10, "sources": src + [{"id": "osm", "kind": "places", "ok": False, "eventCount": 0}]}
        self.assertEqual(regression_errors(b, None), ["no OpenStreetMap places"])
        b["sources"][-1]["eventCount"] = 700
        self.assertEqual(regression_errors(b, None), [])

    def test_committed_osm_snapshot_is_usable(self):
        from kiddoscout_pipeline.sources import osm_overpass
        with tempfile.TemporaryDirectory() as d:
            stamp = osm_overpass.restore_snapshot(DATA_DIR, d, "austin-tx")
            self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T")
            with open(osm_overpass.cache_path(d, "austin-tx"), encoding="utf-8") as f:
                self.assertGreater(len(json.load(f)["elements"]), 2000)
            self.assertIsNone(osm_overpass.restore_snapshot(d, d, "austin-tx"))

    def test_only_skips_source_count(self):
        b = {"places": [{}] * 10, "events": [{}] * 10, "sources": [{"kind": "events", "ok": True, "eventCount": 1}]}
        self.assertTrue(regression_errors(b, None))
        self.assertEqual(regression_errors(b, None, only="apl-rss"), [])


if __name__ == "__main__":
    unittest.main()
