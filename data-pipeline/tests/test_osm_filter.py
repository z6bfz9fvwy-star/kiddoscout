from __future__ import annotations

import json
import os
import unittest

from kiddoscout_pipeline import osm_filter as f
from kiddoscout_pipeline.enrich import enrich_austin

try:
    from .helpers import DATA, read_fixture
except ImportError:  # run via `unittest discover -s tests`
    from helpers import DATA, read_fixture

with open(os.path.join(DATA, "austin-tx", "region.json"), encoding="utf-8") as _f:
    REGION = json.load(_f)


def square(lat, lon, d=0.002):
    return [{"lat": lat - d, "lon": lon - d}, {"lat": lat - d, "lon": lon + d}, {"lat": lat + d, "lon": lon + d},
            {"lat": lat + d, "lon": lon - d}, {"lat": lat - d, "lon": lon - d}]


def park(pid, name, lat, lon, d=0.002, **tags):
    t = {"leisure": "park", "name": name}
    t.update(tags)
    return {"type": "way", "id": pid, "tags": t, "geometry": square(lat, lon, d)}


def node(nid, lat, lon, **tags):
    return {"type": "node", "id": nid, "lat": lat, "lon": lon, "tags": tags}


class CategorizeTests(unittest.TestCase):
    def test_categories(self):
        self.assertEqual(f.categorize({"leisure": "playground"}), "playground")
        self.assertEqual(f.categorize({"playground": "splash_pad"}), "splashPad")
        self.assertEqual(f.categorize({"leisure": "water_park", "fee": "no"}), "splashPad")
        self.assertEqual(f.categorize({"leisure": "water_park", "name": "Typhoon"}), "waterPark")
        self.assertEqual(f.categorize({"amenity": "library"}), "library")
        self.assertEqual(f.categorize({"tourism": "theme_park"}), "attraction")
        self.assertEqual(f.categorize({"tourism": "attraction", "name": "Sunny Farm"}), "farm")
        self.assertIsNone(f.categorize({"shop": "toys"}))

    def test_exclusions(self):
        self.assertEqual(f.exclusion_reason({"leisure": "playground", "access": "private"}, "playground"), "access=private")
        self.assertEqual(f.exclusion_reason({"leisure": "playground", "access": "permissive"}, "playground"), "access=permissive")
        self.assertEqual(f.exclusion_reason({"leisure": "playground", "name": "Oak Ridge Apartments Playground"}, "playground"), "name")
        self.assertEqual(f.exclusion_reason({"leisure": "park", "name": "Corner Park", "operator": "Oak HOA"}, "park"), "operator")
        self.assertEqual(f.exclusion_reason({"leisure": "playground", "operator": "Round Rock ISD"}, "playground"), "operator")
        self.assertEqual(f.exclusion_reason({"leisure": "playground", "name": "First Baptist Church Play"}, "playground"), "name")
        self.assertEqual(f.exclusion_reason({"leisure": "playground", "disused:leisure": "playground"}, "playground"), "disused")
        self.assertEqual(f.exclusion_reason({"leisure": "swimming_pool", "name": "Summerlyn Community Pool"}, "pool"), "pool club")
        self.assertEqual(f.exclusion_reason({"amenity": "library", "name": "Perry-Castañeda Library"}, "library"), "academic library")
        self.assertIsNone(f.exclusion_reason({"leisure": "park", "name": "Barton Hills School Park", "operator": "City of Austin"}, "park"))
        self.assertIsNone(f.exclusion_reason({"leisure": "park", "name": "Zilker Park", "operator": "City of Austin"}, "park"))


class GeometryTests(unittest.TestCase):
    def test_point_in_ring_and_area(self):
        ring = [(p["lat"], p["lon"]) for p in square(30.0, -97.0, 0.001)]
        self.assertTrue(f.point_in_ring(30.0, -97.0, ring))
        self.assertFalse(f.point_in_ring(30.01, -97.0, ring))
        self.assertAlmostEqual(f.ring_area_m2(ring), 222 * 192, delta=5000)

    def test_assemble_relation_rings(self):
        a = [(0, 0), (0, 1), (1, 1)]
        b = [(1, 1), (1, 0), (0, 0)]
        rings = f.assemble_rings([a, b])
        self.assertEqual(len(rings), 1)
        self.assertEqual(rings[0][0], rings[0][-1])

    def test_opening_hours(self):
        self.assertEqual(len(f.parse_opening_hours("24/7")), 7)
        h = f.parse_opening_hours("Mo-Fr 09:00-17:00; Sa 10:00-17:00")
        self.assertEqual([x["weekday"] for x in h], [1, 2, 3, 4, 5, 6])
        self.assertEqual(h[-1], {"weekday": 6, "open": "10:00", "close": "17:00"})
        self.assertEqual(f.parse_opening_hours("Mo-Su 05:00-24:00")[0]["close"], "23:59")
        self.assertEqual([x["weekday"] for x in f.parse_opening_hours("Mo-Su 10:00-18:00; Tu off")], [1, 3, 4, 5, 6, 7])
        self.assertIsNone(f.parse_opening_hours("sunrise-sunset"))
        self.assertIsNone(f.parse_opening_hours("Mo-Fr 09:00-12:00,13:00-17:00"))

    def test_assign_city(self):
        cities = f.city_lookup(REGION)
        self.assertEqual(f.assign_city(30.4461, -97.6772, cities)["id"], "wells-branch")
        self.assertEqual(f.assign_city(30.2672, -97.7431, cities)["id"], "austin")
        self.assertEqual(f.assign_city(30.44, -97.62, cities)["id"], "pflugerville")
        self.assertEqual(f.assign_city(29.85, -98.0, cities)["id"], "san-marcos")  # venues: nearest, never None


class ProcessTests(unittest.TestCase):
    def run_process(self, elements):
        stats = {}
        return f.process(elements, REGION, "2026-12-21", stats=stats), stats

    def test_merge_into_park_and_filters(self):
        els = [
            park(1, "Gilleland Big Park", 30.44, -97.62, d=0.003),            # ~200k m² → big park
            node(10, 30.4401, -97.6201, leisure="playground", wheelchair="yes"),
            node(11, 30.4402, -97.6202, leisure="playground"),                 # second playground → same park
            node(12, 30.4403, -97.6199, playground="splash_pad"),
            node(20, 30.50, -97.70, leisure="playground"),                     # unnamed, outside park → drop
            node(21, 30.51, -97.71, leisure="playground", name="Community Playground"),
            {"type": "way", "id": 30, "tags": {"amenity": "school", "name": "X Elementary"}, "geometry": square(30.60, -97.60)},
            node(31, 30.60, -97.60, leisure="playground", name="School Yard"),  # inside school → drop
            park(2, "Tiny Pocket Park", 30.30, -97.75, d=0.0002),              # small, no playground → drop
            park(3, "HOA Park", 30.31, -97.75, operator="Some HOA"),
        ]
        places, stats = self.run_process(els)
        names = {p["name"]["en"]: p for p in places}
        self.assertIn("Gilleland Big Park", names)
        p = names["Gilleland Big Park"]
        self.assertEqual(p["categories"], ["park", "playground", "splashPad"])
        self.assertTrue(p["amenities"]["waterPlay"])
        self.assertTrue(p["amenities"]["wheelchairAccessible"])
        self.assertEqual(p["id"], "osm-way-1")
        self.assertEqual(p["sourceId"], "osm")
        self.assertIn("Community Playground", names)
        self.assertNotIn("School Yard", names)
        self.assertNotIn("Tiny Pocket Park", names)
        self.assertNotIn("HOA Park", names)
        self.assertEqual(stats["merged into park"], 3)
        self.assertEqual(stats["dropped:unnamed playground outside park"], 1)
        for pl in places:
            self.assertIn("zh", pl["summary"])
            self.assertTrue(0 <= pl["quality"] <= 100)

    def test_dedupe_near_duplicates(self):
        els = [node(1, 30.5, -97.7, leisure="playground", name="Oak Playground", website="https://x.org"),
               node(2, 30.5003, -97.7, leisure="playground", name="Oak Playground")]
        places, _ = self.run_process(els)
        self.assertEqual(len(places), 1)
        self.assertIn("website", places[0])

    def test_fixture_subset(self):
        els = json.loads(read_fixture("osm-overpass.json"))["elements"]
        places, stats = self.run_process(els)
        self.assertTrue(places)
        self.assertGreater(stats.get("merged into park", 0), 0)
        self.assertTrue(all(p["cityId"] for p in places))


def place(pid, name, lat, lon, cats, line1=None, rings=None):
    p = {"id": pid, "name": {"en": name}, "geo": {"lat": lat, "lon": lon}, "categories": list(cats),
         "address": {"city": "Austin", "state": "TX"}, "amenities": {}}
    if line1:
        p["address"]["line1"] = line1
    if rings:
        p["_rings"] = rings
    return p


class SamePlaceTests(unittest.TestCase):
    def test_same_street_line(self):
        a = place("pease-park", "Pease District Park", 30.2846, -97.7529, ["park"], "1100 Kingsbury St")
        b = place("osm-way-1", "Pease Park", 30.2800, -97.7510, ["park", "playground"], "1100 Kingsbury Street")
        self.assertTrue(f.same_place(a, b))

    def test_shared_address_needs_name_overlap(self):
        a = place("a", "Gaines Greenbelt", 30.24, -97.80, ["park"], "3918 S Mopac Expy Svrd")
        b = place("b", "Barton Creek Wilderness Park", 30.26, -97.81, ["nature"], "3918 S Mopac Expy Svrd")
        self.assertFalse(f.same_place(a, b))

    def test_point_inside_polygon(self):
        ring = [(p["lat"], p["lon"]) for p in square(30.608, -97.806, 0.012)]
        osm = place("osm-way-2", "Garey Park", 30.608, -97.806, ["park"], rings=[ring])
        cur = place("garey-park", "Garey Park", 30.6060, -97.7977, ["park", "nature"])
        self.assertTrue(f.same_place(cur, osm))
        far = place("x", "Garey Park", 30.70, -97.70, ["park"])
        self.assertFalse(f.same_place(far, osm))

    def test_large_area_same_core_name(self):
        a = place("a", "Westside Preserve", 30.4918, -97.8423, ["nature"])
        b = place("b", "Westside Preserve", 30.4977, -97.8463, ["nature", "park"])
        self.assertTrue(f.same_place(a, b))

    def test_distinct_neighbours_not_merged(self):
        a = place("a", "Buttercup Creek Cave Preserve", 30.50, -97.84, ["park"])
        b = place("b", "Whitestone Preserve", 30.503, -97.843, ["park"])
        self.assertFalse(f.same_place(a, b))
        pool = place("c", "Walnut Creek Pool", 30.40, -97.70, ["pool"])
        park_ = place("d", "Walnut Creek Metropolitan Park", 30.401, -97.701, ["park"])
        self.assertFalse(f.same_place(pool, park_))

    def test_osm_duplicates_merged_in_process(self):
        els = [park(1, "Rattan Creek Park", 30.45, -97.75, d=0.004), park(2, "Rattan Creek Park", 30.452, -97.752, d=0.003)]
        places, stats = ProcessTests().run_process(els)
        self.assertEqual(len(places), 1)
        self.assertEqual(stats.get("merged:duplicate"), 1)


class CityResolutionTests(unittest.TestCase):
    def setUp(self):
        self.cities = f.city_lookup(REGION)

    def test_addr_city_wins(self):
        c, why = f.resolve_city(30.519, -97.833, "Austin", self.cities)  # inside Cedar Park's radius
        self.assertEqual((c["id"], why), ("austin", "addr"))

    def test_alias(self):
        c, _ = f.resolve_city(30.2, -97.65, "Del Valle", self.cities)
        self.assertEqual(c["id"], "austin")

    def test_outside_city_dropped(self):
        for name in ("Luling", "Smithville", "Burnet", "Marble Falls"):
            c, why = f.resolve_city(30.0, -97.8, name, self.cities)
            self.assertIsNone(c, name)
            self.assertTrue(why.startswith("outside:"))

    def test_outside_radius_dropped(self):
        c, why = f.resolve_city(30.05, -97.48, "", self.cities)  # rural land between Lockhart and Bastrop
        self.assertIsNone(c)
        c, _ = f.resolve_city(30.44, -97.62, "", self.cities)
        self.assertEqual(c["id"], "pflugerville")

    def test_process_drops_outside_places(self):
        els = [node(1, 29.68, -97.65, leisure="playground", name="Luling Playground", **{"addr:city": "Luling"}),
               node(2, 30.2, -97.75, leisure="playground", name="Del Valle Playground", **{"addr:city": "Del Valle"})]
        places, stats = ProcessTests().run_process(els)
        self.assertEqual([p["name"]["en"] for p in places], ["Del Valle Playground"])
        self.assertEqual(places[0]["cityId"], "austin")
        self.assertEqual(stats["dropped:outside region"], 1)


class SamePlaceRound3Tests(unittest.TestCase):
    def test_same_name_same_spot_any_category(self):
        a = place("pioneer-farms", "Jourdan-Bachman Pioneer Farms", 30.3664, -97.6581, ["farm", "museum"])
        b = place("osm-way-388364304", "Jourdan-Bachman Pioneer Farms", 30.3664, -97.6581, ["park"])
        self.assertTrue(f.same_place(a, b))

    def test_point_venue_contained_name(self):
        a = place("typhoon-texas-austin", "Typhoon Texas Waterpark Austin", 30.4614, -97.5969, ["waterPark"])
        b = place("osm-node-1", "Typhoon Texas", 30.4626, -97.5968, ["waterPark"])
        self.assertTrue(f.same_place(a, b))

    def test_park_and_its_pool_stay_separate(self):
        park_ = place("a", "Govalle Neighborhood Park", 30.2602, -97.6905, ["park", "playground"], "5200 Bolm Rd")
        pool = place("b", "Govalle Neighborhood Pool", 30.2598, -97.6912, ["pool"], "5200 Bolm Rd")
        self.assertFalse(f.same_place(park_, pool))
        osp = place("c", "Old Settlers Park", 30.5385, -97.6268, ["park", "playground"], "3300 E Palm Valley Blvd")
        rnr = place("d", "Rock'N River Water Park", 30.5346, -97.6324, ["waterPark"], "3300 E Palm Valley Blvd")
        self.assertFalse(f.same_place(osp, rnr))

    def test_museum_and_historic_site_same_spot(self):
        a = place("a", "French Legation Museum", 30.26699, -97.7322, ["museum"])
        b = place("b", "French Legation State Historic Site", 30.267151, -97.732062, ["park"])
        self.assertTrue(f.same_place(a, b))

    def test_splash_pad_in_named_park(self):
        a = place("brushy-creek-lake-park", "Brushy Creek Lake Park", 30.5105, -97.7701, ["park", "splashPad"])
        b = place("osm-way-2", "Brushy Creek Splash Pad", 30.50895, -97.770923, ["splashPad"])
        self.assertTrue(f.same_place(a, b))


class EnrichTests(unittest.TestCase):
    def test_pard_address_and_splash_pad(self):
        places = [{"id": "osm-way-1", "name": {"en": "Bailey Neighborhood Park"}, "categories": ["park"], "cityId": "austin",
                   "sourceId": "osm", "address": {"city": "Austin", "state": "TX"}, "amenities": {}, "quality": 40},
                  {"id": "osm-way-2", "name": {"en": "Ramsey Pool"}, "categories": ["pool"], "cityId": "austin", "sourceId": "osm",
                   "address": {"city": "Austin", "state": "TX"}, "amenities": {}, "price": {"isFree": False}}]
        pard = {"parks": {"Bailey Neighborhood Park": {"address": {"line1": "1101 W 33rd St", "zip": "78705"}}},
                "splashPads": [{"name": "Bailey Splash Pad", "line1": "1201 W. 33rd St", "free": True}],
                "pools": [{"name": "Ramsey", "line1": "4201 Burnet Rd", "free": True}]}
        stats = {}
        enrich_austin(places, pard, stats)
        self.assertEqual(places[0]["address"]["line1"], "1101 W 33rd St")
        self.assertEqual(places[0]["address"]["zip"], "78705")
        self.assertIn("splashPad", places[0]["categories"])
        self.assertTrue(places[1]["price"]["isFree"])
        self.assertEqual(places[1]["address"]["line1"], "4201 Burnet Rd")


if __name__ == "__main__":
    unittest.main()
