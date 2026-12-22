from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from kiddoscout_pipeline import cli
from kiddoscout_pipeline.schema_check import check_bundle, validate

try:
    from .helpers import sample_bundle
except ImportError:  # run via `unittest discover -s tests`
    from helpers import sample_bundle


class SchemaTests(unittest.TestCase):
    def test_fixture_is_valid(self):
        self.assertEqual(check_bundle(sample_bundle()), [])

    def assertInvalid(self, bundle, fragment):
        errors = check_bundle(bundle)
        self.assertTrue(errors, "expected validation errors")
        self.assertTrue(any(fragment in e for e in errors), errors)

    def test_missing_required(self):
        b = sample_bundle()
        del b["places"][0]["summary"]
        self.assertInvalid(b, "$.places[0]: missing required 'summary'")

    def test_bad_enum_reports_path(self):
        b = sample_bundle()
        b["places"][1]["setting"] = "inside"
        self.assertInvalid(b, "$.places[1].setting")

    def test_extra_property(self):
        b = sample_bundle()
        b["events"][0]["venue"]["foo"] = 1
        self.assertInvalid(b, "unexpected property 'foo'")

    def test_null_not_allowed(self):
        b = sample_bundle()
        b["events"][0]["end"] = None
        self.assertInvalid(b, "$.events[0].end")

    def test_bad_patterns(self):
        b = sample_bundle()
        b["events"][0]["id"] = "evt-XYZ"
        b["events"][1]["start"] = "2026-12-26 00:00"
        b["places"][0]["phone"] = "512-555-1212"
        errors = validate(b)
        self.assertTrue(any("$.events[0].id" in e for e in errors))
        self.assertTrue(any("$.events[1].start" in e for e in errors))
        self.assertTrue(any("$.places[0].phone" in e for e in errors))

    def test_range_and_min_items(self):
        b = sample_bundle()
        b["forecast"][0]["precipChance"] = 120
        b["places"][0]["categories"] = []
        errors = validate(b)
        self.assertTrue(any("precipChance" in e for e in errors))
        self.assertTrue(any("fewer than 1 items" in e for e in errors))

    def test_business_rules(self):
        b = sample_bundle()
        b["places"][2]["cityId"] = "atlantis"
        b["events"][0]["venue"]["placeId"] = "nowhere"
        b["places"][0]["price"]["maxUSD"] = 1
        b["events"][2]["id"] = b["events"][3]["id"]
        errors = check_bundle(b)
        self.assertTrue(any("unknown city 'atlantis'" in e for e in errors), errors)
        self.assertTrue(any("unknown place 'nowhere'" in e for e in errors), errors)
        self.assertTrue(any("minUSD > maxUSD" in e for e in errors), errors)
        self.assertTrue(any("duplicate id" in e for e in errors), errors)

    def test_cli_validate(self):
        with tempfile.TemporaryDirectory() as d:
            good = os.path.join(d, "good.json")
            bad = os.path.join(d, "bad.json")
            b = sample_bundle()
            with open(good, "w") as f:
                json.dump(b, f)
            b["schemaVersion"] = 2
            with open(bad, "w") as f:
                json.dump(b, f)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["validate", good]), 0)
                self.assertEqual(cli.main(["validate", bad]), 1)


if __name__ == "__main__":
    unittest.main()
