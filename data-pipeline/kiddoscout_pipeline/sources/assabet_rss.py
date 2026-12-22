"""Assabet Interactive library calendars (``/calendar/upcoming-events.rss``).

``pubDate`` = start. The first <p> of the description holds "Weekday, Month D, YYYY H:MM—H:MM AM",
the second <p> the room / branch / street address. <category> is the audience.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import re
from typing import Any, Dict, List, Optional

from .. import normalize as nz
from ..timeutil import parse_rfc822
from .base import RawEvent, SourceContext
from .rss_common import parse_rss_items

_RANGE = re.compile(r"(\d{1,2}):(\d{2})\s*(AM|PM)?\s*[—–-]\s*(\d{1,2}):(\d{2})\s*(AM|PM)", re.I)


def _h24(h: int, ampm: str) -> int:
    ampm = ampm.upper()
    if ampm == "PM" and h != 12:
        return h + 12
    if ampm == "AM" and h == 12:
        return 0
    return h


def end_from_text(start: dt.datetime, first_para: str) -> Optional[dt.datetime]:
    m = _RANGE.search(first_para)
    if not m:
        return None
    eh = _h24(int(m.group(4)), m.group(6))
    end = start.replace(hour=eh, minute=int(m.group(5)))
    return end if end > start else None


def parse(data: bytes) -> List[RawEvent]:
    out: List[RawEvent] = []
    for it in parse_rss_items(data):
        raw = str(it.get("description", ""))
        paras = [htmllib.unescape(p) for p in re.findall(r"(?is)<p>(.*?)</p>", raw)]
        start = parse_rfc822(str(it["pubDate"]))
        first = nz.strip_html(paras[0]) if paras else ""
        loc_lines = [nz.strip_html(x) for x in re.split(r"(?i)<br\s*/?>", paras[1])] if len(paras) > 1 else []
        body = nz.strip_html("".join(f"<p>{p}</p>" for p in paras[2:])) if len(paras) > 2 else ""
        all_day = "all day" in first.lower()
        ev: RawEvent = {
            "guid": f"{it.get('guid') or it.get('link')}@{start.isoformat()}",
            "title": nz.clean_title(str(it.get("title", ""))),
            "html": body,
            "start": start.replace(hour=0, minute=0) if all_day else start,
            "end": None if all_day else end_from_text(start, first),
            "allDay": all_day,
            "url": str(it.get("link", "")),
            "categories": list(it.get("categories", [])),  # type: ignore[arg-type]
            "ageText": " ".join(it.get("categories", [])),  # type: ignore[arg-type]
        }
        if len(loc_lines) >= 2:
            ev["venueName"] = loc_lines[1]
            ev["venueAddress"] = loc_lines[-1]
        elif loc_lines:
            ev["venueName"] = loc_lines[0]
        out.append(ev)
    return out


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    evs = parse(ctx.fetcher.get(cfg["url"], cfg.get("fixture")))
    excl = {c.lower() for c in cfg.get("excludeAudiences", ["Adult", "Adults"])}
    kid = {c.lower() for c in cfg.get("kidAudiences", ["Children", "Teen", "Teens", "Family"])}
    res = []
    for ev in evs:
        cats = {c.lower() for c in ev.get("categories", [])}
        if cats and cats <= excl:
            continue
        if cats & kid:
            ev["kidChecked"] = True  # type: ignore[typeddict-unknown-key]
        res.append(ev)
    return res
