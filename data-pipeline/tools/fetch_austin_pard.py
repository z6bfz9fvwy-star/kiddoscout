#!/usr/bin/env python3
"""Refresh data/austin-tx/austin-pard.json from City of Austin Parks & Recreation pages.

Parses the official park directory (name, street address, acres) and the pools & splash
pads tables. The build uses it to add street addresses / splash pads / pools to OSM places
in Austin. Run manually (pages change rarely):  python3 tools/fetch_austin_pard.py
"""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kiddoscout_pipeline.http import fetch  # noqa: E402

BASE = "https://www.austintexas.gov"
DIRECTORY = BASE + "/parks/locations/park-directory"
AQUATICS = BASE + "/parks/locations/pools-and-splash-pads"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "austin-tx", "austin-pard.json")


def rows(page: str):
    for r in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", page):
        cells = [html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).replace("\xa0", " ").strip()
                 for c in re.findall(r"(?is)<t[dh][^>]*>(.*?)</t[dh]>", r)]
        yield [c for c in cells if c]


def split_address(a: str):
    m = re.match(r"^(.*?),?\s*Austin,?\s*(?:Texas|TX),?\s*(\d{5})?\s*$", a.strip())
    if not m:
        return None
    line1 = m.group(1).strip().rstrip(",")
    return {"line1": line1, "zip": m.group(2)} if re.match(r"^\d", line1) else None


def parse_directory(page: str):
    parks = {}
    for cells in rows(page):
        if len(cells) < 2 or cells[0] in ("Park Name",) or len(cells[0]) < 3:
            continue
        addr = split_address(cells[1]) if len(cells) >= 3 else None
        acres = cells[-1].replace(",", "")
        try:
            acres_f = float(acres)
        except ValueError:
            acres_f = None
        parks[cells[0]] = {"address": addr, "acres": acres_f}
    return parks


def parse_aquatics(page: str):
    pools, pads = [], []
    for cells in rows(page):
        if len(cells) < 4 or cells[0] == "Status":
            continue
        name = cells[1]
        free = "*" in name
        name = name.replace("*", "").strip()
        addr = cells[-1].strip()
        entry = {"name": name, "line1": addr.rstrip("."), "free": free}
        (pads if re.search(r"splash ?pad", name, re.I) else pools).append(entry)
    for p in pads:  # the separate Pease table marks no asterisk but is free
        if p["name"].lower().startswith("pease"):
            p["free"] = True
    return pools, pads


def main() -> int:
    parks = parse_directory(fetch(DIRECTORY).decode("utf-8", "replace"))
    pools, pads = parse_aquatics(fetch(AQUATICS).decode("utf-8", "replace"))
    data = {"_source": [DIRECTORY, AQUATICS], "fetchedAt": dt.date.today().isoformat(),
            "parks": parks, "pools": pools, "splashPads": pads}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"parks={len(parks)} pools={len(pools)} splashPads={len(pads)} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
