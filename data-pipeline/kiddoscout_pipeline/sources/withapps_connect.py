"""City "Connect" community calendars on the withapps platform (e.g. connect.huttotx.gov).

The listing endpoint ``/site/communities/groups?cid=<id>&type=regular&view=auto&page=N`` returns
HTML fragments with organiser, title, description snippet, address/geo and a date (range).
The listing's dates are UTC, so evening events show up a day late there;
the detail page has the local date, which is the one used. Only single-day items from the configured organisers (library, parks…) are used; their detail
page supplies the exact "Event Time". Multi-day series without per-day times are skipped
rather than guessed.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import normalize as nz
from ..timeutil import TZ
from .base import RawEvent, SourceContext

MAX_PAGES = 12
_DATE = re.compile(r"\| ([A-Z][a-z]{2} \d{2}, \d{4})(?: - ([A-Z][a-z]{2} \d{2}, \d{4}))? \|")
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([AP]M)", re.I)


def _text(fragment: str) -> str:
    t = re.sub(r"<[^>]+>", " | ", fragment)
    t = htmllib.unescape(re.sub(r"\s+", " ", t))
    return re.sub(r"(\|\s*)+", "| ", t)


def parse_list_item(item: str) -> Optional[Dict[str, Any]]:
    leader = re.search(r'leader-name">([^<]+)<', item)
    name = re.search(r'activity-name h3">([^<]+)<', item)
    key = re.search(r'data-key=\\?"?(\d+)', item)
    href = re.search(r'href="(https?://[^"]+/\d+)"', item)
    if not (leader and name and key):
        return None
    t = _text(item)
    d = _DATE.search(t)
    loc = re.search(r"data-location=\"([^\"]*)\"", item)
    geo, address = None, ""
    if loc:
        try:
            info = json.loads(htmllib.unescape(loc.group(1)).replace("\\/", "/"))
            if isinstance(info, list):
                info = info[0] if info and isinstance(info[0], dict) else {}
            g = (info.get("geometry") or {}).get("location") or {}
            if "lat" in g and "lng" in g:
                geo = (float(g["lat"]), float(g["lng"]))
            address = info.get("formatted_address", "")
        except (ValueError, TypeError, AttributeError):
            pass
    snippet = ""
    m = re.search(re.escape(htmllib.unescape(name.group(1)).strip()) + r" \| (.*?) \|", t)
    if m:
        snippet = m.group(1)
    return {
        "organizer": htmllib.unescape(leader.group(1)).strip(),
        "title": nz.clean_title(name.group(1)),
        "key": key.group(1),
        "url": href.group(1) if href else "",
        "date": d.group(1) if d else None,
        "endDate": d.group(2) if d else None,
        "geo": geo,
        "address": address,
        "snippet": snippet,
    }


def parse_detail_time(page: str) -> Optional[Tuple[Tuple[int, int], Optional[Tuple[int, int]]]]:
    t = _text(page)
    m = re.search(r"Event Time \| ([^|]+)\|", t)
    if not m:
        return None
    times = list(_TIME.finditer(m.group(1)))
    if not times:
        return None

    def hm(x: "re.Match[str]") -> Tuple[int, int]:
        h, mi, ap = int(x.group(1)), int(x.group(2)), x.group(3).upper()
        if ap == "PM" and h != 12:
            h += 12
        if ap == "AM" and h == 12:
            h = 0
        return h, mi

    return hm(times[0]), (hm(times[1]) if len(times) > 1 else None)


def parse_detail_field(page: str, label: str) -> str:
    m = re.search(r"\| " + re.escape(label) + r" \| ([^|]+)\|", _text(page))
    return m.group(1).strip() if m else ""


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def outside_stated_dates(text: str, day: dt.date) -> bool:
    """True when the text states a run in day ranges ("December 9–11 and December 13–23") that leaves ``day`` out."""
    ranges = []
    for m in re.finditer(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? "
                         r"((?:\d{1,2}\s?[-–]\s?\d{1,2}(?!\d)(?:, | and |, and )?)+)", text, re.I):
        for a, b in re.findall(r"(\d{1,2})\s?[-–]\s?(\d{1,2})", m.group(2)):
            ranges.append((_MONTHS[m.group(1).lower()], int(a), int(b)))
    same_month = [r for r in ranges if r[0] == day.month]
    return bool(same_month) and not any(a <= day.day <= b for _, a, b in same_month)


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    base = cfg["base"].rstrip("/")
    organizers = set(cfg.get("organizers", []))
    fixtures = cfg.get("fixtures") or []
    items: List[Dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        fx = fixtures[page - 1] if page - 1 < len(fixtures) else None
        if ctx.fetcher.offline and not fx:
            break
        url = f"{base}/site/communities/groups?cid={cfg['cid']}&type=regular&view=auto&page={page}"
        data = json.loads(ctx.fetcher.get(url, fx).decode("utf-8"))
        frags = data.get("items") or []
        if not frags:
            break
        for f in frags:
            it = parse_list_item(f)
            if it:
                items.append(it)
    out: List[RawEvent] = []
    detail_fx = cfg.get("detailFixtures", {})
    for it in items:
        if organizers and it["organizer"] not in organizers:
            continue
        if not it["date"] or it["endDate"]:
            continue  # multi-day series: no reliable per-day time
        day = dt.datetime.strptime(it["date"], "%b %d, %Y").replace(tzinfo=TZ)
        if day < ctx.now.replace(hour=0, minute=0, second=0) or day > ctx.window_end:
            continue
        times, page = None, ""
        if it["url"]:
            fx = detail_fx.get(it["key"])
            if ctx.fetcher.offline and not fx:
                continue
            page = ctx.fetcher.get(it["url"], fx).decode("utf-8", "replace")
            times = parse_detail_time(page)
            try:
                day = dt.datetime.strptime(parse_detail_field(page, "Event Date"), "%b %d, %Y").replace(tzinfo=TZ)
            except ValueError:
                continue  # no plain local date: better no entry than one on the wrong day
            if outside_stated_dates(nz.tidy_text(it["snippet"]), day.date()):
                continue
        if not times:
            continue
        (sh, sm), end = times
        start = day.replace(hour=sh, minute=sm)
        ev: RawEvent = {
            "guid": f"{it['key']}@{start.isoformat()}",
            "title": it["title"],
            "html": it["snippet"],
            "start": start,
            "end": day.replace(hour=end[0], minute=end[1]) if end else None,
            "allDay": False,
            "url": it["url"] or base,
            "venueName": it["address"].split(",")[0] if it["address"] else cfg.get("organizerVenues", {}).get(it["organizer"], ""),
            "venueAddress": it["address"],
            "categories": [it["organizer"]],
        }
        where = parse_detail_field(page, "Location").split(",")[0].strip()
        if where and not where[0].isdigit():
            ev["venueName"] = where
        cost = parse_detail_field(page, "Price")
        if cost:
            ev["cost"] = cost
        if it["geo"]:
            ev["lat"], ev["lon"] = it["geo"]
        out.append(ev)
    return out
