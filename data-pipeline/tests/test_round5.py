"""Facts two parents tripped over: closed days, "no registration" nobody stated, missing map pins."""
import datetime as dt
import unittest

from kiddoscout_pipeline import normalize as nz
from kiddoscout_pipeline.build import annotate_events


class ClosedDatesTests(unittest.TestCase):
    F, L = dt.date(2026, 11, 20), dt.date(2027, 1, 31)

    def test_phrases(self):
        for text, want in (
            ("usually 11 a.m. (to 6 p.m. Dec 24 and Jan 1; closed Christmas Day). Skating is ticketed.", ["2026-12-25"]),
            ("timed entry; closed Dec 24–25. Ages 2 and under free", ["2026-12-24", "2026-12-25"]),
            ("Included with admission; closed Dec 24, 25, 31 and Jan 1.", ["2026-12-24", "2026-12-25", "2026-12-31", "2027-01-01"]),
            ("open daily; closes 4 p.m. Dec 24", []),
            ("Closed Mondays.", []),
        ):
            self.assertEqual(nz.closed_dates(text, self.F, self.L), want, text)

    def test_outside_the_run(self):
        self.assertEqual(nz.closed_dates("closed Dec 24, 25", dt.date(2026, 12, 26), self.L), [])


class RegistrationTests(unittest.TestCase):
    def test_policy(self):
        for cur, text, want in (
            ("none", "Lots of fun for everyone.", ("none", False)),
            ("none", "Drop in any time.", ("none", True)),
            ("none", "Free, no tickets needed.", ("none", True)),
            ("none", "Everyone attending needs a ticket.", ("required", True)),
            ("none", "Free tickets may be required.", ("recommended", True)),
            ("required", "Fun.", ("required", True)),
        ):
            self.assertEqual(nz.registration_policy(cur, text), want, text)

    def test_recommended_ages(self):
        self.assertEqual(nz.recommended_ages("Join us! Recommended for ages 3 and up."), (36, None))
        self.assertEqual(nz.recommended_ages("Recommended for ages five and older."), (60, None))
        self.assertIsNone(nz.recommended_ages("Fun for ages."))


class AnnotateTests(unittest.TestCase):
    def test_all(self):
        e = {"sourceId": "picks", "start": "2026-11-27T00:00:00-06:00", "end": "2027-01-03T23:59:59-06:00", "allDay": True,
             "summary": {"en": "Open on select evenings; closed Christmas Day."}, "registration": "none", "categories": ["holiday"],
             "venue": {"name": "X", "address": {"city": "Austin", "state": "TX", "line1": "900 Chicon St"}}}
        annotate_events([e], {"900 chicon st, austin": [30.2, -97.7]})
        self.assertEqual(e["closedDates"], ["2026-12-25"])
        self.assertTrue(e["selectDates"] and e["registrationUnstated"])
        self.assertEqual(e["venue"]["geo"], {"lat": 30.2, "lon": -97.7})

    def test_placeholder_end(self):
        e = {"sourceId": "long-center", "start": "2026-12-22T14:00:00-06:00", "end": "2026-12-22T23:59:00-06:00", "allDay": False,
             "registration": "none", "categories": ["performance"], "venue": {"name": "X"}}
        annotate_events([e], {})
        self.assertNotIn("end", e)


class DailyHoursTests(unittest.TestCase):
    def test_hours(self):
        ev, day = ["evening"], ["morning", "afternoon", "evening"]
        for text, want in (
            ("open nightly through Jan 3; gates open 5:30 p.m.", ({"open": "17:30"}, ev)),
            ("5–10 p.m. every night", ({"open": "17:00", "close": "22:00"}, ev)),
            ("usually 11 a.m.–9 p.m. (to 6 p.m. Dec 24)", ({"open": "11:00", "close": "21:00"}, day)),
            ("Weekdays 3–10 p.m.; weekends 10 a.m.–10 p.m.", (None, [])),
            ("nightly from dusk to about 10 p.m.", (None, ev)),
            ("runs through Feb 28.", (None, [])),
        ):
            self.assertEqual(nz.daily_hours(text), want, text)

    def test_stated_months(self):
        self.assertEqual(nz.stated_months("for children 0–36 months and caregivers"), (0, 36))
        self.assertIsNone(nz.stated_months("ages 3-5"))


class IndoorNameTests(unittest.TestCase):
    def test_names(self):
        from kiddoscout_pipeline.osm_filter import INDOOR_NAMES as rx
        for n in ("Urban Air Adventure Park", "Indoor Swimming Pool", "Little Land Play Gym of Leander"):
            self.assertTrue(rx.search(n), n)
        for n in ("Zilker Metropolitan Park", "Jungle Gym Park"):
            self.assertFalse(rx.search(n), n)

    def test_applies_to_places_from_an_earlier_bundle(self):
        from kiddoscout_pipeline.osm_filter import mark_indoor
        ps = [{"name": {"en": n}, "setting": "outdoor", "rainyDayOK": False} for n in ("Urban Air Adventure Park", "Zilker Metropolitan Park")]
        mark_indoor(ps)
        self.assertEqual([(p["setting"], p["rainyDayOK"]) for p in ps], [("indoor", True), ("outdoor", False)])
