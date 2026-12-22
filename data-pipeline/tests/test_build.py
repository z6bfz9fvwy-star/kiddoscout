from __future__ import annotations

import datetime as dt
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from kiddoscout_pipeline import cli
from kiddoscout_pipeline.build import BuildError, build_region, city_mismatches, dedupe_events, load_previous, merge_curated, regression_errors
from kiddoscout_pipeline.schema_check import check_bundle
from kiddoscout_pipeline.timeutil import TZ, parse_iso

try:
    from .helpers import DATA, FIXTURES, sample_bundle
except ImportError:  # run via `unittest discover -s tests`
    from helpers import DATA, FIXTURES, sample_bundle

NOW = dt.datetime(2026, 12, 21, 8, 0, tzinfo=TZ)


def build(out, fixtures=FIXTURES, **kw):
    kw.setdefault("now", NOW)
    kw.setdefault("env", {})
    kw.setdefault("verbose", False)
    return build_region("austin-tx", out, fixtures=fixtures, **kw)


class FixtureBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.cache = tempfile.mkdtemp()
        cls.report = build(cls.tmp, cache_dir=cls.cache)
        with open(cls.report.out_path, encoding="utf-8") as f:
            cls.bundle = json.load(f)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)
        shutil.rmtree(cls.cache)

    def test_outputs_valid(self):
        self.assertEqual(check_bundle(self.bundle), [])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "v1", "regions.json")))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "index.html")))

    def test_time_window(self):
        for e in self.bundle["events"]:
            s = parse_iso(e["start"])
            last = parse_iso(e["end"]) if "end" in e else s  # multi-day events in progress are kept
            self.assertGreaterEqual(last, NOW - dt.timedelta(hours=12), e["title"])
            self.assertLessEqual(s, NOW + dt.timedelta(days=45))

    def test_no_adult_or_closed_events(self):
        for e in self.bundle["events"]:
            t = e["title"]["en"].lower()
            self.assertNotIn("talk time", t)
            self.assertFalse(t.startswith("canceled"), t)
            self.assertNotIn("libraries closed", t)
            if e["sourceId"] == "apl-rss":
                self.assertNotIn("yoga", t)

    def test_sources_and_counts(self):
        src = {s["id"]: s for s in self.bundle["sources"]}
        ok_events = [s for s in src.values() if s.get("kind") == "events" and s["ok"] and s["eventCount"] > 0]
        self.assertGreaterEqual(len(ok_events), 6)
        self.assertTrue(src["apl-rss"]["ok"])
        self.assertTrue(src["nws"]["ok"])
        self.assertEqual(len(self.bundle["forecast"]), src["nws"]["eventCount"])
        self.assertIn("Map data © OpenStreetMap contributors (ODbL)", self.bundle["attributions"])

    def test_places(self):
        ids = {p["id"] for p in self.bundle["places"]}
        self.assertIn("thinkery", ids)
        self.assertTrue(any(i.startswith("osm-") for i in ids))
        self.assertFalse(any("radiusMiles" in c for a in self.bundle["region"]["areas"] for c in a["cities"]))

    def test_venue_matching(self):
        matched = [e for e in self.bundle["events"] if "placeId" in e["venue"]]
        # Picks are often at theaters, plazas and markets that are not in places.json.
        calendar = [e for e in self.bundle["events"] if e["sourceId"] != "picks"]
        self.assertGreater(len([e for e in matched if e["sourceId"] != "picks"]), len(calendar) // 2)
        rr = [e for e in self.bundle["events"] if e["sourceId"] == "round-rock-library"]
        self.assertTrue(all(e["venue"].get("placeId") == "round-rock-library" for e in rr))

    def test_city_consistency(self):
        self.assertEqual(self.report.city_mismatches, [])

    def test_no_internal_keys_leak(self):
        self.assertFalse(any(k.startswith("_") for p in self.bundle["places"] for k in p))

    def test_ids_stable(self):
        tmp2 = tempfile.mkdtemp()
        try:
            rep = build(tmp2, cache_dir=self.cache)
            with open(rep.out_path, encoding="utf-8") as f:
                b2 = json.load(f)
            self.assertEqual([e["id"] for e in b2["events"]], [e["id"] for e in self.bundle["events"]])
        finally:
            shutil.rmtree(tmp2)


class FallbackTests(unittest.TestCase):
    def test_broken_source_uses_previous(self):
        with tempfile.TemporaryDirectory() as d:
            prev_rep = build(os.path.join(d, "prev"), cache_dir=os.path.join(d, "c"))
            fx = os.path.join(d, "fx")
            shutil.copytree(FIXTURES, fx)
            os.remove(os.path.join(fx, "libcal-buda.json"))  # break one source
            rep = build(os.path.join(d, "out"), fixtures=fx, previous_url=prev_rep.out_path, cache_dir=os.path.join(d, "c"))
            src = {s["id"]: s for s in rep.sources}
            prev = {s["id"]: s for s in prev_rep.sources}
            self.assertFalse(src["buda-library"]["ok"])
            self.assertTrue(src["buda-library"]["usedFallback"])
            self.assertEqual(src["buda-library"]["eventCount"], prev["buda-library"]["eventCount"])
            self.assertTrue(src["apl-rss"]["ok"])
            self.assertFalse(src["apl-rss"]["usedFallback"])

    def test_broken_source_without_previous(self):
        with tempfile.TemporaryDirectory() as d:
            fx = os.path.join(d, "fx")
            shutil.copytree(FIXTURES, fx)
            os.remove(os.path.join(fx, "tribe-wildflower.json"))
            rep = build(os.path.join(d, "out"), fixtures=fx, cache_dir=os.path.join(d, "c"))
            src = {s["id"]: s for s in rep.sources}
            self.assertFalse(src["wildflower-center"]["ok"])
            self.assertFalse(src["wildflower-center"]["usedFallback"])
            self.assertIn("error", src["wildflower-center"])

    def test_osm_fallback_to_previous_places(self):
        with tempfile.TemporaryDirectory() as d:
            prev_rep = build(os.path.join(d, "prev"), cache_dir=os.path.join(d, "c"))
            fx = os.path.join(d, "fx")
            shutil.copytree(FIXTURES, fx)
            os.remove(os.path.join(fx, "osm-overpass.json"))
            rep = build(os.path.join(d, "out"), fixtures=fx, previous_url=prev_rep.out_path, cache_dir=os.path.join(d, "empty"))
            osm = next(s for s in rep.sources if s["id"] == "osm")
            self.assertTrue(osm["usedFallback"])
            self.assertEqual(rep.place_count, prev_rep.place_count)

    def test_translations_inherited(self):
        with tempfile.TemporaryDirectory() as d:
            prev_rep = build(os.path.join(d, "prev"), cache_dir=os.path.join(d, "c"))
            with open(prev_rep.out_path, encoding="utf-8") as f:
                prev = json.load(f)
            target = next(e for e in prev["events"] if "zh" not in e["title"])
            target["title"]["zh"] = "测试译名"
            p = os.path.join(d, "prev.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(prev, f, ensure_ascii=False)
            rep = build(os.path.join(d, "out"), previous_url=p, cache_dir=os.path.join(d, "c"))
            with open(rep.out_path, encoding="utf-8") as f:
                out = json.load(f)
            same = [e for e in out["events"] if e["title"]["en"] == target["title"]["en"]]
            self.assertTrue(same)
            self.assertTrue(all(e["title"].get("zh") == "测试译名" for e in same))


class RegressionGateTests(unittest.TestCase):
    def bundle(self, places, events, ok_sources):
        return {"places": [{}] * places, "events": [{}] * events,
                "sources": [{"kind": "events", "ok": True, "eventCount": 3}] * ok_sources}

    def test_gate(self):
        prev = self.bundle(800, 700, 10)
        self.assertEqual(regression_errors(self.bundle(790, 650, 10), prev), [])
        self.assertTrue(any("places dropped" in e for e in regression_errors(self.bundle(66, 650, 10), prev)))
        self.assertTrue(any("events dropped" in e for e in regression_errors(self.bundle(800, 200, 10), prev)))
        self.assertTrue(any("event sources ok" in e for e in regression_errors(self.bundle(800, 700, 3), None)))

    def test_build_refuses_place_collapse(self):
        with tempfile.TemporaryDirectory() as d:
            prev_rep = build(os.path.join(d, "prev"), cache_dir=os.path.join(d, "c"))
            with open(prev_rep.out_path, encoding="utf-8") as f:
                prev = json.load(f)
            prev["places"] = prev["places"] * 3  # pretend the last bundle had 3× the places
            for i, p in enumerate(prev["places"]):
                p["id"] = f"p-{i}"
            pp = os.path.join(d, "prev.json")
            with open(pp, "w", encoding="utf-8") as f:
                json.dump(prev, f)
            prev["events"] = []
            with self.assertRaises(BuildError) as cm:
                build(os.path.join(d, "out"), previous_url=pp, cache_dir=os.path.join(d, "c"))
            self.assertIn("places dropped", str(cm.exception))
            rep = build(os.path.join(d, "out"), previous_url=pp, cache_dir=os.path.join(d, "c"), allow_regression=True)
            self.assertTrue(os.path.exists(rep.out_path))

    def test_previous_missing_vs_network_error(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertIsNone(load_previous("http://127.0.0.1:9/v1/austin-tx.json"))
        self.assertIn("WARNING", out.getvalue())

    def test_city_mismatch_detection(self):
        import copy
        b = sample_bundle()
        with open(os.path.join(DATA, "austin-tx", "region.json"), encoding="utf-8") as f:
            region = json.load(f)
        self.assertEqual(city_mismatches(b, region), [])
        b2 = copy.deepcopy(b)
        b2["places"][2]["address"]["city"] = "Lockhart"
        self.assertEqual(len(city_mismatches(b2, region)), 1)


class BrokenDataTests(unittest.TestCase):
    def test_bad_place_setting_fails_with_path(self):
        with tempfile.TemporaryDirectory() as d:
            data = os.path.join(d, "data")
            shutil.copytree(DATA, data)
            p = os.path.join(data, "austin-tx", "places.json")
            with open(p, encoding="utf-8") as f:
                places = json.load(f)
            places["places"][3]["setting"] = "inside"
            with open(p, "w", encoding="utf-8") as f:
                json.dump(places, f)
            with self.assertRaises(BuildError) as cm:
                build(os.path.join(d, "out"), data_dir=data, cache_dir=os.path.join(d, "c"))
            self.assertIn(".setting", str(cm.exception))
            self.assertIn("'inside'", str(cm.exception))
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = cli.main(["build", "--region", "austin-tx", "--out", os.path.join(d, "out2"), "--fixtures", FIXTURES,
                                 "--now", "2026-12-21T08:00:00-06:00", "--data-dir", data, "--cache-dir", os.path.join(d, "c")])
            self.assertNotEqual(code, 0)
            self.assertIn("$.places[", err.getvalue())

    def test_unknown_region(self):
        with self.assertRaises(BuildError):
            build_region("nowhere", tempfile.gettempdir(), fixtures=FIXTURES, verbose=False)


def ev(eid, title, start, venue, source="a", summary=""):
    e = {"id": eid, "sourceId": source, "title": {"en": title}, "start": start, "venue": venue, "categories": ["other"]}
    if summary:
        e["summary"] = {"en": summary}
    return e


class DedupeTests(unittest.TestCase):
    def test_cross_source(self):
        v = {"name": "Central Library", "placeId": "central-library"}
        events = [ev("evt-000000000001", "Toddler Storytime", "2026-12-22T10:30:00-06:00", v, "apl-rss"),
                  ev("evt-000000000002", "Toddler Storytime!", "2026-12-22T10:45:00-06:00", v, "other", summary="x" * 200),
                  ev("evt-000000000003", "Toddler Storytime", "2026-12-22T14:00:00-06:00", v),       # different time
                  ev("evt-000000000004", "Toddler Storytime", "2026-12-22T10:30:00-06:00", {"name": "Elsewhere"})]
        kept, removed = dedupe_events(events)
        self.assertEqual(removed, 1)
        ids = {e["id"] for e in kept}
        self.assertIn("evt-000000000002", ids)  # richer one wins
        self.assertNotIn("evt-000000000001", ids)

    def test_merge_curated_drops_osm_twin(self):
        curated = [{"id": "zilker-park", "name": {"en": "Zilker Metropolitan Park"}, "geo": {"lat": 30.2669, "lon": -97.7729},
                    "categories": ["park"], "amenities": {}}]
        osm = [{"id": "osm-way-1", "name": {"en": "Zilker Metropolitan Park"}, "geo": {"lat": 30.2675, "lon": -97.7730},
                "categories": ["park", "playground"], "amenities": {"restrooms": True}},
               {"id": "osm-way-2", "name": {"en": "Other Park"}, "geo": {"lat": 30.2675, "lon": -97.7730},
                "categories": ["park"], "amenities": {}}]
        merged, dropped = merge_curated(curated, osm)
        self.assertEqual(dropped, 1)
        self.assertEqual([p["id"] for p in merged], ["zilker-park", "osm-way-2"])
        self.assertTrue(merged[0]["amenities"]["restrooms"])


if __name__ == "__main__":
    unittest.main()


class OptionalLLMTests(unittest.TestCase):
    def test_reddit_disabled_without_key(self):
        from kiddoscout_pipeline.http import Fetcher
        from kiddoscout_pipeline.sources import reddit_llm
        from kiddoscout_pipeline.sources.base import SourceContext, SourceDisabled
        with self.assertRaises(SourceDisabled):
            reddit_llm.fetch({"id": "reddit"}, SourceContext(fetcher=Fetcher(no_network=True), now=NOW, env={}))

    def test_translation_uses_client_and_budget(self):
        from unittest import mock

        from kiddoscout_pipeline import build as b
        from kiddoscout_pipeline.llm import LLMClient
        events = [{"title": {"en": "Winter Fun"}, "summary": {"en": "Crafts for kids."}},
                  {"title": {"en": "Already", "zh": "已有"}}]
        client = LLMClient("k", max_requests=1)

        def fake_batch(c, items):
            c.requests += 1
            return {it["i"]: {"title": "冬季乐趣", "summary": "儿童手工。"} for it in items}

        rep = b.BuildReport()
        with mock.patch.object(b, "client_from_env", return_value=client), mock.patch.object(b, "translate_batch", fake_batch):
            b.apply_translations(events, None, {"ANTHROPIC_API_KEY": "k"}, rep)
        self.assertEqual(events[0]["title"]["zh"], "冬季乐趣")
        self.assertEqual(events[0]["summary"]["zh"], "儿童手工。")
        self.assertEqual(events[1]["title"]["zh"], "已有")
