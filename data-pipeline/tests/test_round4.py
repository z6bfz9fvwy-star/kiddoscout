"""Regressions reported after trying the app on a phone: garbled text, repeated shows, wrong dates, ages, prices."""
import datetime as dt
import unittest

from kiddoscout_pipeline import normalize as nz, osm_filter
from kiddoscout_pipeline.build import merge_picks, reclean_previous
from kiddoscout_pipeline.sources import withapps_connect as wc


def ev(id, src, title, start, all_day=False, end=None, zh=None, price=None):
    t = {"en": title}
    if zh:
        t["zh"] = zh
    e = {"id": id, "sourceId": src, "title": t, "start": start, "allDay": all_day,
         "venue": {"name": "Wildflower Center", "placeId": "w"}, "price": price or {"isFree": False}}
    if end:
        e["end"] = end
    return e


class TextTests(unittest.TestCase):
    def test_page_builder_codes_removed(self):
        t = nz.tidy_text('[et_pb_section fb_built=&#8221;1&#8243; _builder_version=&#8221;4.27&#8243;][et_pb_text]<p>Glow walk</p>[/et_pb_text][/et_pb_section]')
        self.assertEqual(t.strip(), "Glow walk")

    def test_one_day_notice_removed(self):
        self.assertEqual(nz.drop_stale_notice("Luminations is canceled tonight, Dec. 7, due to weather.\nA garden light walk."), "A garden light walk.")

    def test_past_years_removed(self):
        t = "A light walk.\nWednesdays – Sundays\nNov. 24, 2023 – Jan. 6, 2024*\nOld text"
        self.assertEqual(nz.drop_past_years(t, 2026), "A light walk.")
        self.assertEqual(nz.drop_past_years("Show Nov. 24, 2026", 2027), "Show Nov. 24, 2026")

    def test_free_admission(self):
        for t in ("Admission is free, and guests can enjoy lights", "FREE to attend"):
            self.assertTrue(nz.parse_price(t)["isFree"], t)


class HuttoDateTests(unittest.TestCase):
    def test_stated_dates(self):
        s = "December 9–11 and December 13–23, 6pm to 9pm"
        self.assertTrue(wc.outside_stated_dates(s, dt.date(2026, 12, 24)))
        self.assertFalse(wc.outside_stated_dates(s, dt.date(2026, 12, 23)))


class MergeTests(unittest.TestCase):
    def test_timed_pick_merges_into_organiser_entry(self):
        a = ev("a", "wildflower-center", "Luminations", "2026-12-22T17:45:00-06:00")
        p = ev("p", "picks", "Luminations at the Wildflower Center", "2026-12-22T17:45:00-06:00", zh="灯光夜",
               price={"isFree": False, "minUSD": 20})
        out, n = merge_picks([a, p])
        self.assertEqual((n, [e["id"] for e in out]), (1, ["a"]))
        self.assertEqual((out[0]["title"]["zh"], out[0]["price"]["minUSD"]), ("灯光夜", 20))

    def test_other_session_stays(self):
        a = ev("a", "wildflower-center", "Luminations", "2026-12-22T10:00:00-06:00")
        p = ev("p", "picks", "Luminations", "2026-12-22T17:45:00-06:00")
        self.assertEqual(merge_picks([a, p])[1], 0)


class TicketAgeTests(unittest.TestCase):
    def test_ticket_prices_are_not_the_age_range(self):
        for t in ("$30 adults, $20 ages 3–12, 2 and under free.", "Ages 3 and under free. Come enjoy the stars", "ticket $8; under 18 months free.",
                  "$16.99 ages 12 and under, $19.99 adults", "$38 ages 12 and under, $43 ages 13+, plus tax",
                  "$95 ages 11+, $40 ages 3–10, free 2 and under, plus tax"):
            self.assertIsNone(nz.parse_ages(t), t)

    def test_real_ranges_kept(self):
        self.assertEqual(nz.parse_ages("Free craft for ages 3–5"), (36, 71))
        self.assertEqual(nz.parse_ages("Free for ages 3-5 with a caregiver"), (36, 71))
        self.assertEqual(nz.parse_ages("Ages 6 and up. Free!"), (72, None))
        self.assertEqual(nz.parse_ages("Ages 8-12. $5 materials fee"), (96, 155))


class PreviousBundleTests(unittest.TestCase):
    def test_reused_entries_are_cleaned_again(self):
        e = ev("a", "w", "Homeschool Day", "2027-02-03T00:00:00-06:00")
        e["summary"] = {"en": "[et_pb_section fb_built=”1″ _builder_version=”4.16″][et_pb_column type=”4_4″…"}
        self.assertNotIn("summary", reclean_previous(e))
        e["summary"] = {"en": "A calm walk in the garden.", "zh": "花园散步"}
        self.assertEqual(reclean_previous(e), e)
        self.assertIsNone(reclean_previous(ev("b", "w", "Library Closing at 6 p.m. for Christmas", "2026-12-23T18:00:00-06:00")))


class NoticeTests(unittest.TestCase):
    def test_closing_notice_is_not_an_event(self):
        self.assertTrue(nz.is_non_outing("Library Closing at 6 p.m. for Christmas Holiday"))
        self.assertFalse(nz.is_non_outing("Closing Night: Family Movie at the Library"))


class PlaceTests(unittest.TestCase):
    def test_adult_places_left_out(self):
        self.assertTrue(osm_filter.unsuitable_name("Hippie Hollow Park"))
        self.assertFalse(osm_filter.unsuitable_name("Zilker Metropolitan Park"))

    def test_ages(self):
        self.assertEqual(nz.typical_event_ages("Austin Spurs vs. Rip City Remix", ["sports"]), {"minMonths": 0, "maxMonths": 216})


if __name__ == "__main__":
    unittest.main()
