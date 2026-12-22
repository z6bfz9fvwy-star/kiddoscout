"""Offline validation of hand-maintained event files (picks.json / recurring.json).

    python3 -m kiddoscout_pipeline check-picks [--file data/austin-tx/picks.json]

Prints one line per problem as ``<entry id>: <field>: <message>`` and exits non-zero on errors.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from typing import Any, Dict, List

from . import osm_filter
from .schema_check import load_schema, validate

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ALLOWED = {"id", "title", "summary", "span", "dates", "rule", "validFrom", "validTo", "excludeDates", "placeId",
           "venueName", "venueAddress", "city", "geo", "eventCategories", "price", "ages", "setting", "registration",
           "isRecurringProgram", "featured", "tags", "url", "sourceUrl", "verifiedAt", "verifiedBy", "_note"}


def _date_ok(v: Any) -> bool:
    if not isinstance(v, str) or not DATE.match(v):
        return False
    try:
        dt.date.fromisoformat(v)
        return True
    except ValueError:
        return False


def check_entries(entries: List[Dict[str, Any]], region: Dict[str, Any], place_ids: set) -> List[str]:
    schema = load_schema()
    defs = schema["$defs"]

    def sub(name: str, value: Any, path: str) -> List[str]:
        return [e.replace("$", path, 1) for e in validate(value, {"$defs": defs, "$ref": f"#/$defs/{name}"})]

    cities = osm_filter.city_lookup(region)
    errors: List[str] = []
    seen = set()
    for i, e in enumerate(entries):
        eid = e.get("id") if isinstance(e, dict) else None
        tag = eid or f"#{i}"

        def err(field: str, msg: str) -> None:
            errors.append(f"{tag}: {field}: {msg}")

        if not isinstance(e, dict):
            err("-", "entry is not an object")
            continue
        if not eid or not re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", eid):
            err("id", "missing or not a slug")
        elif eid in seen:
            err("id", "duplicate id")
        seen.add(eid)
        for k in e:
            if k not in ALLOWED:
                err(k, "unknown field")
        if not isinstance(e.get("title"), dict) or not e["title"].get("en"):
            err("title.en", "required")
        else:
            errors.extend(f"{tag}: {x}" for x in sub("localizedText", e["title"], "title"))
        if "summary" in e:
            errors.extend(f"{tag}: {x}" for x in sub("localizedText", e["summary"], "summary"))
        for f in ("url", "sourceUrl"):
            if not isinstance(e.get(f), str) or not e[f].startswith(("http://", "https://")):
                err(f, "required http(s) URL")
        if not _date_ok(e.get("verifiedAt")):
            err("verifiedAt", "required YYYY-MM-DD")
        when = [k for k in ("span", "dates") if k in e] + (["rule.weekdays"] if (e.get("rule") or {}).get("weekdays") else [])
        if len(when) != 1:
            err("span/dates/rule", f"exactly one of span, dates, rule.weekdays required (found {when or 'none'})")
        if "span" in e:
            sp = e["span"]
            if not isinstance(sp, dict) or not _date_ok(sp.get("from")) or not _date_ok(sp.get("to")):
                err("span", "needs from/to dates")
            elif sp["from"] > sp["to"]:
                err("span", "from after to")
        for d in e.get("dates", []) + e.get("excludeDates", []):
            if not _date_ok(d):
                err("dates", f"bad date {d!r}")
        for k in ("validFrom", "validTo"):
            if k in e and not _date_ok(e[k]):
                err(k, "bad date")
        rule = e.get("rule") or {}
        for wd in rule.get("weekdays", []):
            if wd not in range(1, 8):
                err("rule.weekdays", f"{wd!r} not in 1..7")
        times = rule.get("times") or ([{"start": rule.get("start"), "end": rule.get("end")}] if "start" in rule else [])
        for t in times:
            for k in ("start", "end"):
                if t.get(k) is not None and not HHMM.match(str(t[k])):
                    err(f"rule.{k}", f"bad time {t[k]!r}")
            if t.get("start") and t.get("end") and t["end"] <= t["start"]:
                err("rule.end", "not after start")
        if "eventCategories" in e:
            for c in e["eventCategories"]:
                if c not in defs["eventCategory"]["enum"]:
                    err("eventCategories", f"{c!r} not allowed")
        if "price" in e:
            errors.extend(f"{tag}: {x}" for x in sub("price", e["price"], "price"))
        if "ages" in e:
            errors.extend(f"{tag}: {x}" for x in sub("ageRange", e["ages"], "ages"))
        for k, enum in (("setting", ("indoor", "outdoor", "mixed")), ("registration", ("none", "recommended", "required"))):
            if k in e and e[k] not in enum:
                err(k, f"{e[k]!r} not in {enum}")
        if "placeId" in e and e["placeId"] not in place_ids:
            err("placeId", f"unknown place {e['placeId']!r}")
        if "placeId" not in e and not e.get("venueName"):
            err("venueName", "placeId or venueName required")
        if "city" in e and not osm_filter.city_by_name(e["city"], cities):
            err("city", f"{e['city']!r} is not a region city or alias")
        if "geo" in e:
            errors.extend(f"{tag}: {x}" for x in sub("geo", e["geo"], "geo"))
    return errors


def run(path: str, data_dir: str) -> int:
    region_dir = os.path.dirname(os.path.abspath(path))
    with open(path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except ValueError as ex:
            print(f"{path}: invalid JSON: {ex}")
            return 1
    entries = data.get("events") if "events" in data else data.get("programs")
    if not isinstance(entries, list):
        print(f"{path}: top-level 'events' list missing")
        return 1
    with open(os.path.join(region_dir, "region.json"), encoding="utf-8") as f:
        region = json.load(f)
    place_ids = set()
    pf = os.path.join(region_dir, "places.json")
    if os.path.exists(pf):
        with open(pf, encoding="utf-8") as f:
            place_ids = {p["id"] for p in json.load(f)["places"]}
    errors = check_entries(entries, region, place_ids)
    for e in errors:
        print(e)
    today = dt.date.today().isoformat()
    expired = [e.get("id") for e in entries if isinstance(e, dict) and (
        (e.get("span") or {}).get("to", "9999") < today or (e.get("dates") and max(e["dates"]) < today))]
    print(f"{len(entries)} entries, {len(errors)} error(s), {len(expired)} expired (ignored at build)")
    return 1 if errors else 0
