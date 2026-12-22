"""Austin Public Library event listing pages (``/events?aud[..]=..&page=N``).

The RSS feed only covers ~2 weeks; the listing (filtered server-side to the babies…teens
audiences) reaches months ahead and carries end times, branch addresses and audiences.
Pages are fetched politely (robots.txt-checked, ≥1 s apart) until past the build window.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from .. import normalize as nz
from ..timeutil import TZ
from .apl_rss import EXCLUDE_SLUGS, slug_of
from .base import RawEvent, SourceContext

BASE = "https://library.austintexas.gov/events"
KID_AUDIENCES = {"5387": "Babies (ages 0-1)", "5388": "Toddlers (ages 1-3)", "5389": "Preschoolers (ages 3-5)",
                 "32": "Kids (ages 6-10)", "5390": "Tweens (ages 9-12)", "31": "Teens (ages 13-18)"}
MAX_PAGES = 45
_MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                        "september", "october", "november", "december"], 1)}
_TIME = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([AP]M)", re.I)


def page_url(page: int) -> str:
    q = [(f"aud[{k}]", k) for k in KID_AUDIENCES]
    if page:
        q.append(("page", str(page)))
    return BASE + "?" + urllib.parse.urlencode(q)


def _clock(m: "re.Match[str]") -> Tuple[int, int]:
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).upper()
    if ap == "PM" and h != 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    return h, mi


def parse_when(text: str, now: dt.datetime) -> Optional[Tuple[dt.datetime, Optional[dt.datetime], bool]]:
    """'Monday, December 21 - 1:00 PM to 3:00 PM' → (start, end, allDay). Year inferred from ``now``."""
    m = re.search(r"([A-Za-z]+)\s+(\d{1,2})(?:,\s*(\d{4}))?", text.split(",", 1)[-1] if "," in text else text)
    if not m or m.group(1).lower() not in _MONTHS:
        return None
    month, day = _MONTHS[m.group(1).lower()], int(m.group(2))
    year = int(m.group(3)) if m.group(3) else now.year
    if not m.group(3) and (month - now.month) < -6:
        year += 1  # "January" seen in December
    try:
        base = dt.datetime(year, month, day, tzinfo=TZ)
    except ValueError:
        return None
    times = list(_TIME.finditer(text))
    if not times:
        return base, None, True
    sh, sm = _clock(times[0])
    start = base.replace(hour=sh, minute=sm)
    end = None
    if len(times) > 1:
        eh, em = _clock(times[1])
        end = base.replace(hour=eh, minute=em)
        if end <= start:
            end = None
    return start, end, False


def parse_page(page: str, now: dt.datetime) -> List[RawEvent]:
    out: List[RawEvent] = []
    for art in re.findall(r'(?s)<article data-history-node-id="\d+">(.*?)</article>', page):
        link = re.search(r'<h2 class="event-title"><a href="([^"]+)"[^>]*>(.*?)</a>', art, re.S)
        when = re.search(r'class="event_time">([^<]+)<', art)
        if not link or not when:
            continue
        parsed = parse_when(htmllib.unescape(when.group(1)), now)
        if not parsed:
            continue
        start, end, all_day = parsed
        loc = re.search(r'class="event_location">(.*?)</span>', art, re.S)
        loc_parts = [nz.one_line(x) for x in re.split(r"(?i)<br\s*/?>", loc.group(1))] if loc else []
        loc_parts = [nz.strip_html(x) for x in loc_parts if nz.strip_html(x)]
        audiences = [htmllib.unescape(a).strip() for a in re.findall(r'/taxonomy/term/\d+">([^<]+)<', art)]
        url = urllib.parse.urljoin(BASE, link.group(1))
        ev: RawEvent = {
            "guid": url,
            "title": nz.clean_title(link.group(2)),
            "html": "",
            "start": start,
            "end": end,
            "allDay": all_day,
            "url": url,
            "venueName": loc_parts[0] if loc_parts else "",
            "venueAddress": ", ".join(loc_parts[1:]),
            "city": "Austin",
            "categories": [slug_of(url).replace("-", " ")] + audiences,
            "ageText": " ".join(audiences),
        }
        ev["audiences"] = audiences  # type: ignore[typeddict-unknown-key]
        out.append(ev)
    return out


def audience_ages(audiences: List[str]) -> Optional[Dict[str, int]]:
    kids = [a for a in audiences if a in KID_AUDIENCES.values()]
    if not kids:
        return None
    lo, hi = 216, 0
    for a in kids:
        r = nz.parse_ages(a)
        if not r or r[0] is None or r[1] is None:
            return None
        lo, hi = min(lo, r[0]), max(hi, r[1])
    return {"minMonths": lo, "maxMonths": hi}


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    fixtures = cfg.get("fixtures") or []
    seen: Dict[str, RawEvent] = {}
    for page in range(cfg.get("maxPages", MAX_PAGES)):
        fx = fixtures[page] if page < len(fixtures) else None
        if ctx.fetcher.offline and not fx:
            break
        evs = parse_page(ctx.fetcher.get(page_url(page), fx).decode("utf-8", "replace"), ctx.now)
        if not evs:
            break
        for e in evs:
            seen.setdefault(e["guid"] + e["start"].isoformat(), e)
        if max(e["start"] for e in evs) > ctx.window_end:
            break
    out = []
    for e in seen.values():
        auds = e.get("audiences", [])  # type: ignore[union-attr]
        if slug_of(e["url"]) in EXCLUDE_SLUGS or not any(a in KID_AUDIENCES.values() for a in auds):
            continue
        ages = audience_ages(auds)
        if ages:
            e["ages"] = ages  # type: ignore[typeddict-item]
        e["kidChecked"] = True  # type: ignore[typeddict-unknown-key]
        out.append(e)
    return out
