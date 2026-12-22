"""WordPress "The Events Calendar" REST API (``/wp-json/tribe/events/v1/events``)."""
from __future__ import annotations

import datetime as dt
import json
import urllib.parse
from typing import Any, Dict, List

from .. import normalize as nz
from ..timeutil import parse_local_naive
from .base import RawEvent, SourceContext

MAX_PAGES = 10


def parse_event(e: Dict[str, Any]) -> RawEvent:
    venue = e.get("venue") or {}
    if isinstance(venue, list):
        venue = venue[0] if venue else {}
    cats = [nz.clean_title(c.get("name", "")) for c in e.get("categories") or []]
    tags = [nz.clean_title(t.get("name", "")) for t in e.get("tags") or []]
    all_day = bool(e.get("all_day"))
    start = parse_local_naive(e["start_date"])
    end = parse_local_naive(e["end_date"]) if e.get("end_date") else None
    if all_day:
        # RawEvent convention for all-day events: ``end`` is the exclusive midnight after the last day.
        start = start.replace(hour=0, minute=0, second=0)
        end = None if not end or end.date() == start.date() else \
            (end.replace(hour=0, minute=0, second=0) + dt.timedelta(days=1))
    ev: RawEvent = {
        "guid": str(e.get("global_id") or e.get("id")) + "@" + e["start_date"],
        "title": nz.clean_title(e.get("title", "")),
        "html": nz.strip_html(e.get("description", "")),
        "start": start,
        "end": end,
        "allDay": all_day,
        "url": e.get("url") or e.get("website") or "",
        "categories": cats + tags,
        "cost": nz.strip_html(e.get("cost") or ""),
    }
    if venue:
        ev["venueName"] = nz.clean_title(venue.get("venue", ""))
        addr = ", ".join(x for x in [venue.get("address"), venue.get("city"), venue.get("zip")] if x)
        if addr:
            ev["venueAddress"] = nz.clean_title(addr)
        if venue.get("city"):
            ev["city"] = venue["city"]
        try:
            if venue.get("geo_lat") and venue.get("geo_lng"):
                ev["lat"], ev["lon"] = float(venue["geo_lat"]), float(venue["geo_lng"])
        except (TypeError, ValueError):
            pass
    return ev


def page_url(base: str, now: dt.datetime) -> str:
    if "start_date=" in base:
        return base
    sep = "&" if "?" in base else "?"
    return base + sep + urllib.parse.urlencode({"per_page": 50, "start_date": now.strftime("%Y-%m-%d 00:00:00")})


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    url = page_url(cfg["url"], ctx.now) if cfg.get("addParams", True) else cfg["url"]
    seen: Dict[str, RawEvent] = {}
    fixtures = cfg.get("fixtures") or [cfg.get("fixture")]
    for page in range(MAX_PAGES):
        fx = fixtures[page] if page < len(fixtures) else None
        if ctx.fetcher.offline and not fx:
            break
        data = json.loads(ctx.fetcher.get(url, fx).decode("utf-8"))
        new = 0
        for e in data.get("events", []):
            ev = parse_event(e)
            if ev["guid"] not in seen:
                seen[ev["guid"]] = ev
                new += 1
        nxt = data.get("next_rest_url")
        if not nxt or not new or ev_after_window(seen, ctx):
            break
        url = nxt
    return list(seen.values())


def ev_after_window(seen: Dict[str, RawEvent], ctx: SourceContext) -> bool:
    return bool(seen) and max(e["start"] for e in seen.values()) > ctx.window_end
