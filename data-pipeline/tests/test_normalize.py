from __future__ import annotations

import datetime as dt
import unittest

from kiddoscout_pipeline import normalize as nz
from kiddoscout_pipeline.timeutil import fmt, parse_iso, parse_rfc822


class TextTests(unittest.TestCase):
    def test_strip_html(self):
        self.assertEqual(nz.strip_html("<p>Hi&amp;nbsp;there</p><br>Line&#39;2"), "Hi there\nLine'2")
        self.assertEqual(nz.strip_html("<script>x()</script><b>Bold</b>"), "Bold")

    def test_summarize_limit(self):
        s = nz.summarize("word " * 200)
        self.assertLessEqual(len(s), 300)
        self.assertTrue(s.endswith("…"))
        self.assertEqual(nz.summarize("short text"), "short text")

    def test_name_similar(self):
        self.assertTrue(nz.name_similar("Twin Oaks Branch", "Austin Public Library - Twin Oaks Branch"))
        self.assertTrue(nz.name_similar("Zilker Metropolitan Park", "Zilker Park"))
        self.assertFalse(nz.name_similar("Pease District Park", "Zilker Park"))


class KidTests(unittest.TestCase):
    def test_adult_programs_excluded(self):
        for title in ["Yoga with Patti", "Talk Time", "Spicy Reads Book Club", "ESL Class", "Tax Help", "City Council Meeting",
                      "Senior Social Hour", "Adults Only Trivia", "Mahjong", "Medicare 101"]:
            self.assertFalse(nz.is_kid_relevant(title, "Kids welcome"), title)

    def test_kid_programs_included(self):
        for title in ["Toddler Storytime", "Lego Lab", "Family Movie", "Teen Gaming", "Baby Social Hour", "Homeschool Day",
                      "Puppet Show", "Kids Craft", "Noon Year's Eve Party!"]:
            self.assertTrue(nz.is_kid_relevant(title), title)

    def test_kid_word_overrides_generic_exclude(self):
        self.assertTrue(nz.is_kid_relevant("Family Yoga"))
        self.assertFalse(nz.is_kid_relevant("Yoga for Adults 18+ (kids watch)"))

    def test_description_match(self):
        self.assertTrue(nz.is_kid_relevant("Winter Fun", "A program for kids ages 5-8."))
        self.assertFalse(nz.is_kid_relevant("Winter Fun", "A program for kids ages 5-8.", kid_cfg={"descriptionMatch": False}))

    def test_source_rules(self):
        cfg = {"includeCategories": ["Parks and Recreation Family"], "include": ["trail of lights"], "excludeCategories": ["50+"]}
        self.assertTrue(nz.is_kid_relevant("Earth Day", categories=["Parks and Recreation Family"], kid_cfg=cfg))
        self.assertTrue(nz.is_kid_relevant("Trail of Lights", kid_cfg=cfg))
        self.assertFalse(nz.is_kid_relevant("Kids dance", categories=["50+"], kid_cfg=cfg))
        self.assertTrue(nz.is_kid_relevant("Anything", kid_cfg={"mode": "all"}))


class AgeTests(unittest.TestCase):
    def test_parse_ages(self):
        cases = {
            "0-18 months": (0, 18), "ages 3-5": (36, 71), "Ages 6 to 11": (72, 143), "babies": (0, 12),
            "Toddlers": (12, 36), "preschoolers": (36, 71), "grades K-5": (60, 143), "Teens": (156, 216),
            "ages 8+": (96, None), "Early Childhood (0-5)": (0, 71), "birth-6 years": (0, 83),
            "Storytime for babies thru pre-k": (0, 71), "tweens": (108, 155), "ages 5 and under": (0, 59),
        }
        for text, want in cases.items():
            self.assertEqual(nz.parse_ages(text), want, text)
        self.assertIsNone(nz.parse_ages("Join us for fun"))
        self.assertIsNone(nz.parse_ages(""))


class PriceTests(unittest.TestCase):
    def test_parse_price(self):
        self.assertEqual(nz.parse_price("Free"), {"isFree": True})
        self.assertEqual(nz.parse_price("$20.00"), {"isFree": False, "minUSD": 20.0})
        self.assertEqual(nz.parse_price("$5 – $10"), {"isFree": False, "minUSD": 5.0, "maxUSD": 10.0})
        self.assertEqual(nz.parse_price("$0"), {"isFree": True})
        self.assertEqual(nz.parse_price("", "", default_free=True), {"isFree": True})
        self.assertEqual(nz.parse_price("", "Tickets $12 at the door"), {"isFree": False, "minUSD": 12.0})
        self.assertEqual(nz.parse_price("", "This event is free and open to the public."), {"isFree": True})
        self.assertEqual(nz.parse_price("", ""), {"isFree": False})


class InferenceTests(unittest.TestCase):
    def test_setting(self):
        self.assertEqual(nz.infer_setting("Storytime in the park"), "outdoor")
        self.assertEqual(nz.infer_setting("Lego Lab", "indoor"), "indoor")
        self.assertEqual(nz.infer_setting("Weather permitting this will be outdoors; otherwise inside"), "mixed")
        self.assertEqual(nz.infer_setting("Meet at the museum"), "indoor")

    def test_registration(self):
        self.assertEqual(nz.infer_registration("Registration is required."), "required")
        self.assertEqual(nz.infer_registration("Space is limited, please arrive early to get a ticket."), "recommended")
        self.assertEqual(nz.infer_registration("Drop in!"), "none")

    def test_classify(self):
        self.assertEqual(nz.classify("Toddler Storytime")[0], "storytime")
        self.assertIn("stem", nz.classify("Lego Lab"))
        self.assertEqual(nz.classify("Flashlight Egg Hunt")[0], "holiday")
        self.assertEqual(nz.classify("H-E-B Free First Sunday")[0], "freeDay")
        self.assertEqual(nz.classify("Zzz"), ["other"])
        self.assertLessEqual(len(nz.classify("Holiday music craft science festival story")), 3)

    def test_translate_title(self):
        g = {"exact": {"Storytime": "故事时间", "Lego Lab": "乐高实验室"},
             "patterns": [{"re": r"story ?time\s*[-–:@]\s*(.+)", "zh": "故事时间·{1}"}]}
        self.assertEqual(nz.translate_title("Storytime", g), "故事时间")
        self.assertEqual(nz.translate_title("STORYTIME!", g), "故事时间")
        self.assertEqual(nz.translate_title("Storytime: Lego Lab", g), "故事时间·乐高实验室")
        self.assertIsNone(nz.translate_title("Something Else", g))


class TimeTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(fmt(parse_rfc822("Wed, 09 Dec 2026 12:30:00 -0600")), "2026-12-09T12:30:00-06:00")
        self.assertEqual(fmt(parse_iso("2026-07-04T15:00:00Z")), "2026-07-04T10:00:00-05:00")
        self.assertEqual(fmt(parse_iso("2026-12-22T14:00-6:00")), "2026-12-22T14:00:00-06:00")
        self.assertEqual(fmt(parse_iso("2026-12-22T14:00:00.250-0600")), "2026-12-22T14:00:00-06:00")
        self.assertEqual(fmt(dt.datetime(2026, 12, 22, 9, 0)), "2026-12-22T09:00:00-06:00")


if __name__ == "__main__":
    unittest.main()
