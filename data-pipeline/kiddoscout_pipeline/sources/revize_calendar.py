"""Revize CMS calendars (e.g. City of Georgetown): ``/_assets_/plugins/revizeCalendar/calendar_data_handler.php``.

Returns every event of every calendar as JSON (start/end local, URL-encoded HTML description,
location, optional iCal-style ``rrule`` block). ``calendars`` in the source config selects
``primary_calendar_name`` values.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.parse
from typing import Any, Dict, List

from .. import normalize as nz
from ..timeutil import parse_local_naive
from .base import RawEvent, SourceContext
from .ical import expand, parse_dt


def _rrule_parts(block: str):
    rule, exdates = "", []
    for line in (block or "").replace("\\r", "").split("\\n"):
        if line.startswith("RRULE:"):
            rule = line[6:]
        elif line.startswith("EXDATE"):
            for v in line.split(":", 1)[1].split(","):
                try:
                    exdates.append(parse_dt(v, {})[0])
                except ValueError:
                    pass
    return rule, exdates


def parse(items: List[Dict[str, Any]], cfg: Dict[str, Any], now: dt.datetime, window_end: dt.datetime) -> List[RawEvent]:
    wanted = set(cfg.get("calendars", []))
    out: List[RawEvent] = []
    for e in items:
        if wanted and e.get("primary_calendar_name") not in wanted:
            continue
        try:
            start = parse_local_naive(e["start"], "%Y-%m-%dT%H:%M:%S")
            end = parse_local_naive(e["end"], "%Y-%m-%dT%H:%M:%S") if e.get("end") else None
        except (KeyError, ValueError):
            continue
        all_day = bool(e.get("allDay"))
        duration = (end - start) if end and end > start else None
        rule, exdates = _rrule_parts(e.get("rrule", ""))
        starts = expand(start, rule, exdates, now - dt.timedelta(days=1), window_end) if rule else [start]
        desc = nz.strip_html(urllib.parse.unquote(e.get("desc") or ""))
        url = (e.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            url = cfg.get("eventUrl", "")
        for s in starts:
            ev: RawEvent = {
                "guid": f"revize-{e.get('id')}@{s.isoformat()}",
                "title": nz.clean_title(e.get("title", "")),
                "html": desc,
                "start": s,
                "end": (s + duration) if duration and not all_day else None,
                "allDay": all_day,
                "url": url,
                "venueName": nz.clean_title(e.get("location") or ""),
                "categories": [e.get("primary_calendar_name", "")],
            }
            out.append(ev)
    return out


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    items = json.loads(ctx.fetcher.get(cfg["url"], cfg.get("fixture"), timeout=60).decode("utf-8"))
    return parse(items, cfg, ctx.now, ctx.window_end)
