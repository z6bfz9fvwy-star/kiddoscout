#!/usr/bin/env python3
"""Check hand-curated coordinates against OSM Nominatim (≤1 request/s, custom UA).

Usage:
  python3 tools/geocode.py places  [--region austin-tx]   # report places.json offsets (>1 km in red)
  python3 tools/geocode.py query "1830 Simond Ave, Austin, TX 78723"
Only prints a report; never edits files. Run manually when curating data.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kiddoscout_pipeline.http import fetch  # noqa: E402
from kiddoscout_pipeline.normalize import haversine_m  # noqa: E402

NOMINATIM = "https://nominatim.openstreetmap.org/search"
RED, END = "\033[31m", "\033[0m"


def geocode(q: str):
    url = NOMINATIM + "?" + urllib.parse.urlencode({"q": q, "format": "jsonv2", "limit": 1, "countrycodes": "us"})
    data = json.loads(fetch(url, timeout=20, retries=1))
    time.sleep(1.1)
    if not data:
        return None
    return float(data[0]["lat"]), float(data[0]["lon"]), data[0].get("display_name", "")


def check_places(region: str) -> int:
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", region, "places.json")
    with open(path, encoding="utf-8") as f:
        places = json.load(f)["places"]
    bad = 0
    for p in places:
        a = p["address"]
        q = ", ".join(x for x in [a.get("line1"), a["city"], a["state"], a.get("zip")] if x)
        try:
            r = geocode(q)
        except Exception as e:  # network trouble: report and continue
            print(f"?  {p['id']}: {e}")
            continue
        if not r:
            print(f"?  {p['id']}: no result for {q}")
            continue
        d = haversine_m(p["geo"]["lat"], p["geo"]["lon"], r[0], r[1])
        flag = RED + "!!" + END if d > 1000 else "ok"
        bad += d > 1000
        print(f"{flag} {p['id']}: {d:.0f} m  (nominatim {r[0]:.5f},{r[1]:.5f})")
    print(f"{bad} place(s) off by more than 1 km")
    return 1 if bad else 0


def main(argv) -> int:
    if len(argv) >= 2 and argv[0] == "query":
        print(geocode(" ".join(argv[1:])))
        return 0
    region = argv[argv.index("--region") + 1] if "--region" in argv else "austin-tx"
    return check_places(region)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
