"""Places from official city park directories (data/<region>/city-parks.json, see tools/fetch_city_parks.py)."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from . import osm_filter

FEATURE_MAP = [
    (r"^(playground|playscape)$", "playground"),
    (r"^splash pad$", "splashPad"),
    (r"^(pool|swimming pool)$", "pool"),
    (r"^(loop trail|hike and bike trail)$", "trail"),
]
EN = {"playground": "a playground", "splashPad": "a splash pad", "pool": "a pool", "trail": "a loop trail",
      "restrooms": "restrooms", "picnic": "picnic areas"}
ZH = {"playground": "游乐场", "splashPad": "戏水区", "pool": "泳池", "trail": "环形步道", "restrooms": "洗手间", "picnic": "野餐区"}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower().replace("’", "").replace("'", "")).strip("-")


def to_place(p: Dict[str, Any], cities: List[Dict[str, Any]], today: str) -> Dict[str, Any] | None:
    feats = [f.strip().lower() for f in p.get("features", [])]
    if "/" in p["name"] or any("coming in" in f for f in feats):
        return None  # mis-parsed row or park not open yet
    cats: List[str] = []
    for f in feats:
        for rx, cat in FEATURE_MAP:
            if re.match(rx, f) and cat not in cats:
                cats.append(cat)
    if not set(cats) & {"playground", "splashPad", "pool", "trail"}:
        return None
    city = osm_filter.city_by_name(p["city"], cities)
    if city is None:
        return None
    amen: Dict[str, bool] = {}
    if "restrooms" in feats:
        amen["restrooms"] = True
    if any(f.startswith(("picnic", "pavilion", "pavillion")) for f in feats):
        amen["picnicFriendly"] = True
    if {"splashPad", "pool"} & set(cats):
        amen["waterPlay"] = True
    primary = "splashPad" if re.search(r"splash pad", p["name"], re.I) and "playground" not in cats else "park"
    categories = [primary] + [c for c in cats if c != primary]
    listed = [c for c in categories if c != "park"] + (["restrooms"] if amen.get("restrooms") else []) + \
        (["picnic"] if amen.get("picnicFriendly") else [])
    en_list = ", ".join(EN[x] for x in listed[:-1]) + (" and " if len(listed) > 1 else "") + EN[listed[-1]] if listed else ""
    summary = {"en": f"City park in {city['en']}" + (f" with {en_list}." if en_list else "."),
               "zh": f"{city['en']} 的市立公园" + (f"，有{'、'.join(ZH[x] for x in listed)}。" if listed else "。")}
    place: Dict[str, Any] = {
        "id": f"{city['id']}-{slug(p['name'])}",
        "name": {"en": p["name"]},
        "summary": summary,
        "categories": categories,
        "setting": "outdoor",
        "address": {"line1": p["line1"], "city": city["en"], "state": "TX", "zip": p["zip"]},
        "geo": p["geo"],
        "cityId": city["id"],
        "areaId": city["areaId"],
        "price": {"isFree": True},
        "amenities": amen,
        "reservation": "none",
        "rainyDayOK": False,
        "tips": [],
        "website": p["sourceUrl"],
        "tags": [],
        "featured": False,
        "quality": 85,
        "sourceId": f"{city['id']}-parks",
        "addedAt": today,
        "lastVerified": today,
    }
    if p.get("weekly"):
        o, c = p["weekly"]
        place["hours"] = {"weekly": [{"weekday": d, "open": o, "close": c} for d in range(1, 8)]}
    elif p.get("hoursNote"):
        place["hours"] = {"note": {"en": p["hoursNote"], "zh": "日出至 22:00 开放（以现场公告为准）。"}}
    return place


def load_places(data: Dict[str, Any], region: Dict[str, Any], today: str) -> List[Dict[str, Any]]:
    cities = osm_filter.city_lookup(region)
    out, seen = [], set()
    for p in data.get("parks", []):
        pl = to_place(p, cities, data.get("fetchedAt", today))
        if pl and pl["id"] not in seen:
            seen.add(pl["id"])
            out.append(pl)
    return out
