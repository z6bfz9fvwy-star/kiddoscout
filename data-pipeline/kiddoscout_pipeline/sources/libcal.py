"""Springshare LibCal public calendar list (``/ajax/calendar/list``) — used by many libraries.

Gives local start/end, audiences, categories, campus/location and registration flags.
Robots.txt Crawl-delay is honoured by the fetcher.
"""
from __future__ import annotations

import json
import urllib.parse
from typing import Any, Dict, List, Optional

from .. import normalize as nz
from ..timeutil import parse_local_naive
from .base import RawEvent, SourceContext

PER_PAGE = 100
MAX_PAGES = 6


def list_url(host: str, cid: int, page: int) -> str:
    q = urllib.parse.urlencode({"c": cid, "date": "0000-00-00", "perpage": PER_PAGE, "page": page})
    return f"https://{host}/ajax/calendar/list?{q}"


def audience_ages(audiences: List[str]) -> Optional[Dict[str, int]]:
    """Union of the age ranges of all audiences; None if any audience has no parseable range."""
    if not audiences:
        return None
    lo, hi = 216, 0
    for a in audiences:
        r = nz.parse_ages(a)
        if not r or r[0] is None or r[1] is None:
            return None
        lo, hi = min(lo, r[0]), max(hi, r[1])
    return {"minMonths": lo, "maxMonths": hi}


def parse_result(r: Dict[str, Any]) -> RawEvent:
    audiences = [a.get("name", "") for a in r.get("audiences") or []]
    cats = [c.get("name", "") for c in r.get("categories_arr") or []]
    all_day = bool(r.get("all_day"))
    start = parse_local_naive(r["startdt"])
    end = parse_local_naive(r["enddt"]) if r.get("enddt") else None
    if all_day:
        start = start.replace(hour=0, minute=0, second=0)
        end = None
    elif end is not None and end <= start:
        end = None
    venue = (r.get("campus") or "").strip()
    loc = (r.get("location") or "").strip()
    ev: RawEvent = {
        "guid": f"libcal-{r['id']}-{r['startdt']}",
        "title": nz.clean_title(r.get("title", "")),
        "html": nz.strip_html(r.get("description") or r.get("shortdesc") or ""),
        "start": start,
        "end": end,
        "allDay": all_day,
        "url": r.get("url") or "",
        "venueName": venue,
        "categories": cats + audiences,
        "ageText": " ".join(audiences),
        "cost": nz.strip_html(r.get("registration_cost") or ""),
        "isRecurringProgram": bool(r.get("recurring_event")),
    }
    if r.get("online_event") and not loc and not venue:
        ev["online"] = True  # type: ignore[typeddict-unknown-key]
    if r.get("registration_enabled") or r.get("online_registration") or r.get("in_person_registration"):
        ev["registration"] = "required"
    ev["audiences"] = audiences  # type: ignore[typeddict-unknown-key]
    ages = audience_ages(audiences)
    if ages:
        ev["ages"] = ages  # type: ignore[typeddict-item]
    return ev


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    host, cid = cfg["host"], int(cfg["cid"])
    fixtures = cfg.get("fixtures") or [cfg.get("fixture")]
    out: List[RawEvent] = []
    for page in range(1, MAX_PAGES + 1):
        fx = fixtures[page - 1] if page - 1 < len(fixtures) else None
        if ctx.fetcher.offline and not fx:
            break
        data = json.loads(ctx.fetcher.get(list_url(host, cid, page), fx).decode("utf-8"))
        results = data.get("results") or []
        for r in results:
            try:
                out.append(parse_result(r))
            except (KeyError, ValueError):
                continue
        if len(results) < PER_PAGE or (out and out[-1]["start"] > ctx.window_end):
            break
    exclude_aud = {a.lower() for a in cfg.get("excludeAudiences", ["Adults", "Seniors", "Adult"])}
    kid_aud = {a.lower() for a in cfg.get("kidAudiences", [])}
    res = []
    for ev in out:
        auds = {a.lower() for a in ev.get("audiences", [])}  # type: ignore[union-attr]
        if auds and auds <= exclude_aud:
            continue
        if ev.get("online"):
            continue
        campus_map = cfg.get("campusMap", {})
        if ev.get("venueName") in campus_map:
            ev["venueName"] = campus_map[ev["venueName"]]
        if auds & kid_aud:
            ev["kidChecked"] = True  # type: ignore[typeddict-unknown-key]
        res.append(ev)
    return res
