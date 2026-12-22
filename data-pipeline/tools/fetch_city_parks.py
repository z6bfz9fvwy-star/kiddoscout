#!/usr/bin/env python3
"""Refresh data/austin-tx/city-parks.json from official city park directories.

* Pflugerville: https://www.pflugervilletx.gov/city-parks (park list with address + amenities
  embedded in the page's content JSON)
* Georgetown:   https://www.georgetowntexas.gov/parks/parks_and_trails/park_directory.php

Coordinates: the matching OpenStreetMap park (same name, cached Overpass data) or, failing
that, Nominatim on the official street address (≤ 1 request/s). Parks that cannot be located
are reported and left out. Run manually:  python3 tools/fetch_city_parks.py
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kiddoscout_pipeline import osm_filter  # noqa: E402
from kiddoscout_pipeline.http import fetch  # noqa: E402
from kiddoscout_pipeline.normalize import haversine_m, norm_tokens  # noqa: E402

OUT = os.path.join(ROOT, "data", "austin-tx", "city-parks.json")
CACHE = os.path.join(ROOT, ".cache", "osm-austin-tx.json")
PFLUGERVILLE = "https://www.pflugervilletx.gov/city-parks"
GEORGETOWN = "https://www.georgetowntexas.gov/parks/parks_and_trails/park_directory.php"


def text_of(page: str) -> str:
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", page)
    t = re.sub(r"<[^>]+>", " | ", t)
    t = html.unescape(t).replace("\xa0", " ")
    t = re.sub(r"\s+", " ", t)
    return re.sub(r"(\|\s*)+", "| ", t)


def parse_pflugerville(page: str):
    parks = []
    for m in re.finditer(r'"templatedData":\{"LINK_LIST":\{"title":"((?:[^"\\]|\\.)*)","body":"((?:[^"\\]|\\.)*)"', page):
        name = json.loads('"' + m.group(1) + '"').strip()
        body = json.loads('"' + m.group(2) + '"')
        a = re.match(r"^\s*(?:\d{10}\s+)?(\d+[^*]*?)\s+Pflugerville TX (\d{5})", body)
        if not a:
            continue
        feats = [f.strip() for f in re.findall(r"\*\s*([^*\n]+)", body)]
        parks.append({"name": name, "line1": a.group(1).strip(), "zip": a.group(2), "city": "Pflugerville",
                      "features": feats, "sourceUrl": PFLUGERVILLE,
                      "hoursNote": "Dawn to 10 p.m. unless posted (City of Pflugerville park hours)."})
    return parks


def parse_georgetown(page: str):
    t = text_of(page)
    body = t[t.find("Splash Pad | B |"):]
    body = body[:body.find("Share | this page")]
    blocks = body.split("Read More |")
    parks = []
    for k in range(len(blocks) - 1):
        am = re.match(r"\s*(?:\(\d{3}\) [0-9-]+ \|\s*)?(?:[^|]*@[^|]*\|\s*)?([^|]+?),?\s*\|\s*Georgetown, TX (\d{5})", blocks[k + 1])
        if not am:
            continue
        seg = re.split(r"Georgetown, TX \d{5} \|", blocks[k])[-1]
        parts = [x.strip() for x in seg.split("|") if x.strip()]
        parts = [x for x in parts if not re.fullmatch(r"[A-Z]", x) and x != "Follow us:"]
        if len(parts) > 1 and "/" in parts[0]:
            parts = parts[1:]
        if not parts:
            continue
        parks.append({"name": parts[0], "line1": am.group(1).strip().rstrip(","), "zip": am.group(2), "city": "Georgetown",
                      "features": parts[1:], "sourceUrl": GEORGETOWN, "weekly": ["05:00", "22:00"]})
    return parks


def osm_index():
    with open(CACHE, encoding="utf-8") as f:
        els = json.load(f)["elements"]
    idx = {}
    for e in els:
        n = e.get("tags", {}).get("name")
        if not n:
            continue
        if "center" in e:
            c = (e["center"]["lat"], e["center"]["lon"])
        elif "lat" in e:
            c = (e["lat"], e["lon"])
        else:
            rings = osm_filter.element_rings(e)
            c = osm_filter.centroid(rings) if rings else None
        if c:
            idx.setdefault(" ".join(norm_tokens(n)), []).append(c)
    return idx


def nominatim(line1, city, zipc):
    q = urllib.parse.urlencode({"street": line1, "city": city, "state": "TX", "postalcode": zipc, "format": "jsonv2", "limit": 1})
    data = json.loads(fetch("https://nominatim.openstreetmap.org/search?" + q, timeout=20, retries=1))
    time.sleep(1.1)
    return (float(data[0]["lat"]), float(data[0]["lon"])) if data else None


def main() -> int:
    parks = parse_pflugerville(fetch(PFLUGERVILLE).decode("utf-8", "replace")) + \
        parse_georgetown(fetch(GEORGETOWN).decode("utf-8", "replace"))
    idx = osm_index()
    out, missing = [], []
    for p in parks:
        geo = None
        try:
            geo = nominatim(p["line1"], p["city"], p["zip"])
        except Exception as e:  # noqa: BLE001 — report and continue
            print("nominatim failed", p["name"], e)
        cands = idx.get(" ".join(norm_tokens(p["name"])), [])
        if cands:
            best = min(cands, key=lambda c: haversine_m(c[0], c[1], *(geo or c)))
            if geo is None or haversine_m(best[0], best[1], geo[0], geo[1]) < 2000:
                geo = best  # OSM park centroid is closer to the playground than a street-address point
        if not geo:
            missing.append(p["name"])
            continue
        p["geo"] = {"lat": round(geo[0], 6), "lon": round(geo[1], 6)}
        out.append(p)
    data = {"_doc": "Official city park directories (see sourceUrl). Regenerate with tools/fetch_city_parks.py.",
            "fetchedAt": dt.date.today().isoformat(), "parks": out}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"{len(out)} parks written, {len(missing)} without coordinates: {missing}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
