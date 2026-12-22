"""Checks on the hand-maintained data files and the GitHub workflow."""
from __future__ import annotations

import json
import os
import re
import unittest

from kiddoscout_pipeline.build import SOURCE_MODULES
from kiddoscout_pipeline.schema_check import load_schema, validate

try:
    from .helpers import DATA, PIPELINE
except ImportError:  # run via `unittest discover -s tests`
    from helpers import DATA, PIPELINE

REGION_DIR = os.path.join(DATA, "austin-tx")


def load(name):
    with open(os.path.join(REGION_DIR, name), encoding="utf-8") as f:
        return json.load(f)


class CuratedPlacesTests(unittest.TestCase):
    def test_places_valid_and_verified(self):
        schema = load_schema()
        places = load("places.json")["places"]
        self.assertGreaterEqual(len(places), 45)
        ids = set()
        for i, p in enumerate(places):
            errs = validate(p, {"$defs": schema["$defs"], **schema["$defs"]["place"]})
            self.assertEqual(errs, [], p["id"])
            self.assertNotIn(p["id"], ids)
            ids.add(p["id"])
            self.assertTrue(p.get("website", "").startswith("https://"), p["id"])
            self.assertRegex(p["lastVerified"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertNotIn("zh", p["name"], "place names are English-only")
            self.assertTrue(29.7 < p["geo"]["lat"] < 30.9 and -98.3 < p["geo"]["lon"] < -97.2, p["id"])

    def test_region_cities_complete(self):
        region = load("region.json")
        cities = {c["id"] for a in region["areas"] for c in a["cities"]}
        for cid in ("pflugerville", "round-rock", "austin", "cedar-park", "georgetown", "san-marcos", "kyle", "buda", "lakeway"):
            self.assertIn(cid, cities)
        places = load("places.json")["places"]
        for p in places:
            self.assertIn(p["cityId"], cities, p["id"])

    def test_sources_registry(self):
        sources = load("sources.json")["sources"]
        ids = [s["id"] for s in sources]
        self.assertEqual(len(ids), len(set(ids)))
        place_ids = {p["id"] for p in load("places.json")["places"]}
        for s in sources:
            self.assertRegex(s["id"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
            if s.get("kind") == "places":
                continue
            self.assertIn(s["type"], SOURCE_MODULES, s["id"])
            pid = (s.get("venue") or {}).get("placeId")
            if pid:
                self.assertIn(pid, place_ids, s["id"])

    def test_curated_city_matches_address(self):
        region = load("region.json")
        names = {}
        for a in region["areas"]:
            for c in a["cities"]:
                names[c["id"]] = [c["name"]["en"].lower()] + [x.lower() for x in c.get("postalCities", []) + c.get("aliases", [])]
        for p in load("places.json")["places"]:
            self.assertIn(p["address"]["city"].lower(), names[p["cityId"]], p["id"])

    def test_venues_reference_places(self):
        place_ids = {p["id"] for p in load("places.json")["places"]}
        for v in load("venues.json")["venues"]:
            if "placeId" in v:
                self.assertIn(v["placeId"], place_ids, v["name"])

    def test_glossary_patterns_compile(self):
        g = load("glossary.zh.json")
        for p in g["patterns"]:
            re.compile(p["re"])
        self.assertTrue(all(v for v in g["exact"].values()))


class WorkflowTests(unittest.TestCase):
    """Minimal structural check of daily.yml (PyYAML is not in the standard library)."""

    def setUp(self):
        path = os.path.join(os.path.dirname(PIPELINE), ".github", "workflows", "daily.yml")
        with open(path, encoding="utf-8") as f:
            self.text = f.read()

    def test_no_tabs_and_balanced_indentation(self):
        self.assertNotIn("\t", self.text)
        for ln in self.text.splitlines():
            if ln.strip():
                self.assertEqual((len(ln) - len(ln.lstrip(" "))) % 2, 0, ln)

    def test_required_parts(self):
        t = self.text
        self.assertEqual(len(re.findall(r'^\s+- cron: "\d+ \d+ \* \* \*"$', t, re.M)), 2)
        for needle in ("workflow_dispatch:", "pages: write", "id-token: write", "contents: read", "group: pages",
                       "actions/upload-pages-artifact", "actions/deploy-pages", 'python-version: "3.12"',
                       "python -m unittest discover -s tests", "--previous", "ANTHROPIC_API_KEY", "GITHUB_REPOSITORY",
                       "branches: [main]"):
            self.assertIn(needle, t)
        self.assertNotIn("${{ github.event.repository", t)  # empty on schedule runs
        top = [ln.split(":")[0] for ln in t.splitlines() if ln and not ln.startswith((" ", "#"))]
        self.assertEqual(top, ["name", "on", "permissions", "concurrency", "jobs"])


if __name__ == "__main__":
    unittest.main()
