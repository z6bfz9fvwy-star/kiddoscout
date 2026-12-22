"""Enrich OSM places with official City of Austin PARD data (data/<region>/austin-pard.json).

Adds street addresses to Austin parks/pools matched by name, marks parks that host an
official splash pad, and sets pool entry fees. Pure function, unit-tested.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .normalize import norm_tokens

_GENERIC = {"neighborhood", "district", "metropolitan", "metro", "pocket", "park", "parks", "pool", "splash", "pad",
            "splashpad", "municipal", "the", "at", "of", "and", "community", "swimming", "wading"}
# Splash pads whose name does not carry the host park's name.
PAD_HOST = {"liz carpenter": "michael butler park at town lake metro park", "clarksville": "mary frances baylor clarksville pocket park"}


def stem(name: str) -> str:
    return " ".join(t for t in norm_tokens(name) if t not in _GENERIC)


def enrich_austin(places: List[Dict[str, Any]], pard: Dict[str, Any], stats: Dict[str, int]) -> None:
    parks = pard.get("parks", {})
    by_norm = {" ".join(norm_tokens(k)): (k, v) for k, v in parks.items()}
    by_stem: Dict[str, List[str]] = {}
    for k in parks:
        by_stem.setdefault(stem(k), []).append(k)
    by_line1 = {}
    for k, v in parks.items():
        if v.get("address"):
            by_line1.setdefault(_line_key(v["address"]["line1"]), k)

    def park_for(name: str):
        n = " ".join(norm_tokens(name))
        if n in by_norm:
            return by_norm[n][0]
        cands = by_stem.get(stem(name), [])
        return cands[0] if len(cands) == 1 else None

    austin = [p for p in places if p.get("cityId") == "austin" and p.get("sourceId") == "osm"]
    park_place_by_pard: Dict[str, Dict[str, Any]] = {}
    for p in austin:
        if "park" not in p["categories"] and "nature" not in p["categories"]:
            continue
        k = park_for(p["name"]["en"])
        if not k:
            continue
        park_place_by_pard[k] = p
        addr = parks[k].get("address")
        if addr and "line1" not in p["address"]:
            p["address"]["line1"] = _clean_line(addr["line1"])
            if addr.get("zip"):
                p["address"]["zip"] = addr["zip"]
            p["address"]["city"] = "Austin"
            stats["pard:address"] = stats.get("pard:address", 0) + 1
        if not p.get("website"):
            p["website"] = "https://www.austintexas.gov/parks/locations/park-directory"

    for pad in pard.get("splashPads", []):
        s = stem(pad["name"])
        host = PAD_HOST.get(s)
        k = host if host in parks else None
        if not k:
            k = by_line1.get(_line_key(pad["line1"]))
        if not k:
            cands = by_stem.get(s, [])
            k = cands[0] if len(cands) == 1 else None
        target = park_place_by_pard.get(k) if k else None
        if target is None:
            continue
        if "splashPad" not in target["categories"]:
            target["categories"].insert(1, "splashPad")
            target["amenities"]["waterPlay"] = True
            target["quality"] = min(90, target.get("quality", 40) + 10)
            stats["pard:splashPad"] = stats.get("pard:splashPad", 0) + 1

    for pool in pard.get("pools", []):
        s = stem(pool["name"])
        for p in austin:
            if "pool" in p["categories"] and stem(p["name"]["en"]) == s:
                if "line1" not in p["address"]:
                    p["address"]["line1"] = _clean_line(pool["line1"])
                    p["address"]["city"] = "Austin"
                p["price"] = {"isFree": bool(pool["free"])}
                stats["pard:pool"] = stats.get("pard:pool", 0) + 1
                break


def _clean_line(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().rstrip(".,")


def _line_key(s: str) -> str:
    t = norm_tokens(s)
    return " ".join(t[:2])
