"""schema.org Event objects from ``<script type="application/ld+json">`` blocks of listed pages."""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Dict, Iterator, List

from .. import normalize as nz
from ..timeutil import parse_iso
from .base import RawEvent, SourceContext

_SCRIPT = re.compile(r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>')


def _walk(node: Any) -> Iterator[Dict[str, Any]]:
    if isinstance(node, list):
        for x in node:
            yield from _walk(x)
    elif isinstance(node, dict):
        t = node.get("@type")
        types = t if isinstance(t, list) else [t]
        if any(isinstance(x, str) and x.endswith("Event") for x in types):
            yield node
        for key in ("@graph", "itemListElement", "item", "subEvent", "event", "events"):
            if key in node:
                yield from _walk(node[key])


def extract_events(page: str) -> List[Dict[str, Any]]:
    found = []
    for block in _SCRIPT.findall(page):
        block = block.strip().rstrip(";")
        try:
            data = json.loads(block)
        except ValueError:
            try:
                data = json.loads(re.sub(r"[\x00-\x1f]", " ", block))
            except ValueError:
                continue
        found.extend(_walk(data))
    return found


def _text(v: Any) -> str:
    if isinstance(v, list):
        v = v[0] if v else ""
    if isinstance(v, dict):
        v = v.get("name") or v.get("@value") or ""
    return nz.clean_title(str(v or ""))


def to_raw(e: Dict[str, Any], page_url: str) -> RawEvent:
    start_s = str(e["startDate"])
    all_day = len(start_s) == 10
    start = parse_iso(start_s + ("T00:00:00" if all_day else ""))
    end = None
    if e.get("endDate"):
        es = str(e["endDate"])
        try:
            end = parse_iso(es + ("T00:00:00" if len(es) == 10 else ""))
        except ValueError:
            end = None
        if all_day and end is not None:
            # schema.org endDate is the last day (inclusive) → exclusive midnight after it
            end = end.replace(hour=0, minute=0, second=0) + dt.timedelta(days=1)
            if end - start <= dt.timedelta(days=1):
                end = None
        elif end and end <= start:
            end = None
    loc = e.get("location") or {}
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    ev: RawEvent = {
        "guid": str(e.get("@id") or e.get("url") or e.get("name")) + "@" + start_s,
        "title": nz.clean_title(str(e.get("name", ""))),
        "html": nz.strip_html(str(e.get("description") or "")),
        "start": start,
        "end": end,
        "allDay": all_day,
        "url": str(e.get("url") or page_url),
        "categories": [],
    }
    if isinstance(loc, dict):
        if loc.get("@type") == "VirtualLocation":
            ev["online"] = True  # type: ignore[typeddict-unknown-key]
        ev["venueName"] = _text(loc.get("name"))
        addr = loc.get("address")
        if isinstance(addr, dict):
            parts = [addr.get("streetAddress"), addr.get("addressLocality"), addr.get("postalCode")]
            ev["venueAddress"] = ", ".join(str(p) for p in parts if p)
            if addr.get("addressLocality"):
                ev["city"] = str(addr["addressLocality"])
        elif isinstance(addr, str):
            ev["venueAddress"] = addr
        geo = loc.get("geo") or {}
        try:
            ev["lat"], ev["lon"] = float(geo["latitude"]), float(geo["longitude"])
        except (KeyError, TypeError, ValueError):
            pass
    offers = e.get("offers")
    if isinstance(offers, list):
        offers = offers[0] if offers else None
    if e.get("isAccessibleForFree") in (True, "true", "True"):
        ev["cost"] = "Free"
    elif isinstance(offers, dict) and offers.get("price") not in (None, ""):
        try:
            price = float(str(offers["price"]).replace("$", ""))
            ev["cost"] = "Free" if price == 0 else f"${price:g}"
        except ValueError:
            pass
    return ev


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    urls = cfg.get("urls") or [cfg["url"]]
    fixtures = cfg.get("fixtures") or [cfg.get("fixture")]
    out: List[RawEvent] = []
    for i, url in enumerate(urls):
        fx = fixtures[i] if i < len(fixtures) else None
        if ctx.fetcher.offline and not fx:
            continue
        page = ctx.fetcher.get(url, fx).decode("utf-8", "replace")
        for e in extract_events(page):
            status = str(e.get("eventStatus", ""))
            if "Cancelled" in status or not e.get("startDate") or not e.get("name"):
                continue
            try:
                ev = to_raw(e, url)
            except ValueError:
                continue
            if not ev.get("online"):
                out.append(ev)
    return out
