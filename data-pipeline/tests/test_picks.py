"""KiddoScout Picks (data/austin-tx/picks.json): data checks + source behaviour.
Counts and ids are not hard-coded — the file grows as events are verified."""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

from kiddoscout_pipeline import cli
from kiddoscout_pipeline.build import build_region, dedupe_events
from kiddoscout_pipeline.picks_check import check_entries
from kiddoscout_pipeline.sources import recurring
from kiddoscout_pipeline.timeutil import TZ

try:
    from .helpers import DATA, FIXTURES
except ImportError:  # run via `unittest discover -s tests`
    from helpers import DATA, FIXTURES

REGION_DIR = os.path.join(DATA, "austin-tx")
NOW = dt.datetime(2026, 12, 21, 8, 0, tzinfo=TZ)


def load(name):
    with open(os.path.join(REGION_DIR, name), encoding="utf-8") as f:
        return json.load(f)


REGION = load("region.json")
PLACE_IDS = {p["id"] for p in load("places.json")["places"]}


def entry(**kw):
    e = {"id": "test-pick", "title": {"en": "Test Fair"}, "url": "https://example.org/e", "sourceUrl": "https://example.org/e",
         "verifiedAt": "2026-12-21", "venueName": "Somewhere", "city": "Austin", "dates": ["2026-12-26"], "rule": {"start": "10:00"}}
    e.update(kw)
    return e


class PicksFileTests(unittest.TestCase):
    def test_every_entry_valid_and_sourced(self):
        for name in ("picks.json", "recurring.json"):
            data = load(name)
            entries = data.get("events", data.get("programs"))
            self.assertEqual(check_entries(entries, REGION, PLACE_IDS), [], name)
            for e in entries:
                self.assertTrue(e["sourceUrl"].startswith("http"), e["id"])
                self.assertRegex(e["verifiedAt"], r"^\d{4}-\d{2}-\d{2}$")

    def test_place_names_stay_english(self):
        for e in load("picks.json")["events"]:
            self.assertNotRegex(e.get("venueName", ""), r"[\u4e00-\u9fff]", e["id"])

    def test_checker_reports_id_and_field(self):
        bad = [entry(id="x-1", sourceUrl=""), entry(id="x-2", verifiedAt="yesterday"), entry(id="x-3", span={"from": "2027-01-02", "to": "2027-01-01"}, dates=None),
               entry(id="x-4", eventCategories=["party"]), entry(id="x-1")]
        bad[2].pop("dates")
        errs = check_entries(bad, REGION, PLACE_IDS)
        for frag in ("x-1: sourceUrl", "x-2: verifiedAt", "x-3: span", "x-4: eventCategories", "x-1: id: duplicate"):
            self.assertTrue(any(frag in e for e in errs), (frag, errs))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("region.json", "places.json"):
                shutil.copy(os.path.join(REGION_DIR, n), d)
            good, bad = os.path.join(d, "good.json"), os.path.join(d, "bad.json")
            with open(good, "w") as f:
                json.dump({"events": [entry()]}, f)
            with open(bad, "w") as f:
                json.dump({"events": [entry(url="ftp://x")]}, f)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.main(["check-picks", "--file", good]), 0)
                self.assertEqual(cli.main(["check-picks", "--file", bad]), 1)
            self.assertIn("test-pick: url", out.getvalue())


class PicksBehaviourTests(unittest.TestCase):
    def test_expired_entries_not_emitted(self):
        evs = recurring.expand([entry(id="old", dates=["2026-12-01"]), entry(id="old-span", span={"from": "2026-11-01", "to": "2026-12-20"}, dates=None)],
                               NOW, 45)
        self.assertEqual(evs, [])

    def test_span_is_one_multi_day_card(self):
        e = entry(id="lights", span={"from": "2026-11-27", "to": "2027-01-01"})
        e.pop("dates")
        e.pop("rule")
        evs = recurring.expand([e], NOW, 45)
        self.assertEqual(len(evs), 1)
        self.assertTrue(evs[0]["allDay"])
        self.assertEqual(evs[0]["end"].date(), dt.date(2027, 1, 2))  # exclusive midnight → 2027-01-01T23:59:59 in the bundle

    def test_build_end_dedupe_and_warning(self):
        with tempfile.TemporaryDirectory() as d:
            data = os.path.join(d, "data")
            shutil.copytree(DATA, data)
            picks = [entry(id="span-pick", span={"from": "2026-12-01", "to": "2027-01-01"}, title={"en": "Holiday Lights Walk"}),
                     entry(id="dup-pick", title={"en": "Books and Babies"}, dates=["2026-12-22"], rule={"start": "10:30"},
                           venueName="Twin Oaks Branch")]
            picks[0].pop("dates")
            picks[0].pop("rule")
            with open(os.path.join(data, "austin-tx", "picks.json"), "w") as f:
                json.dump({"events": picks}, f)
            with redirect_stdout(io.StringIO()):
                rep = build_region("austin-tx", os.path.join(d, "out"), fixtures=FIXTURES, now=NOW, env={}, verbose=False,
                                   data_dir=data, cache_dir=os.path.join(d, "c"))
            with open(rep.out_path, encoding="utf-8") as f:
                b = json.load(f)
            span = [e for e in b["events"] if e["title"]["en"] == "Holiday Lights Walk"]
            self.assertEqual(len(span), 1)
            self.assertTrue(span[0]["allDay"])
            self.assertEqual(span[0]["end"], "2027-01-01T23:59:59-06:00")
            self.assertTrue(any("KiddoScout Picks" in n for n in rep.notes))  # < 5 picks in the next 14 days
            self.assertTrue(any(s["id"] == "picks" for s in b["sources"]))

    def test_cross_source_duplicate_merged(self):
        v = {"name": "Thinkery", "placeId": "thinkery"}
        a = {"id": "evt-00000000000a", "sourceId": "picks", "title": {"en": "Thinkery NYE Celebration"}, "start": "2026-12-31T09:00:00-06:00",
             "venue": v, "categories": ["holiday"], "url": "https://a"}
        b = dict(a, id="evt-00000000000b", sourceId="other", url="https://b", summary={"en": "x" * 120})
        kept, removed = dedupe_events([a, b])
        self.assertEqual((len(kept), removed), (1, 1))


if __name__ == "__main__":
    unittest.main()
