"""Generic iCalendar (.ics) source.

Handles line folding, DTSTART/DTEND in TZID / UTC / floating / DATE forms, text escapes,
and expands simple DAILY/WEEKLY RRULEs (INTERVAL, COUNT, UNTIL, BYDAY, EXDATE) inside the
build window; other RRULEs contribute their first occurrence only.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .. import normalize as nz
from ..timeutil import TZ, to_local
from .base import RawEvent, SourceContext

_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_WIN_TZ = {"central standard time": "America/Chicago", "us/central": "America/Chicago", "cst6cdt": "America/Chicago"}


def unfold(text: str) -> List[str]:
    lines: List[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def unescape(v: str) -> str:
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v)


def split_prop(line: str) -> Tuple[str, Dict[str, str], str]:
    # NAME;PARAM=a;PARAM2="b:c":value
    i, quoted = 0, False
    while i < len(line):
        ch = line[i]
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            break
        i += 1
    head, value = line[:i], line[i + 1:]
    parts = head.split(";")
    params = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.upper()] = v.strip('"')
    return parts[0].upper(), params, value


def _zone(tzid: Optional[str]):
    if not tzid:
        return TZ
    name = _WIN_TZ.get(tzid.lower(), tzid)
    try:
        return ZoneInfo(name)
    except Exception:
        return TZ


def parse_dt(value: str, params: Dict[str, str]) -> Tuple[dt.datetime, bool]:
    """Return (local datetime, is_date_only)."""
    v = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", v):
        d = dt.datetime.strptime(v[:8], "%Y%m%d").replace(tzinfo=TZ)
        return d, True
    if v.endswith("Z"):
        d = dt.datetime.strptime(v[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=dt.timezone.utc)
        return to_local(d), False
    d = dt.datetime.strptime(v[:15], "%Y%m%dT%H%M%S").replace(tzinfo=_zone(params.get("TZID")))
    return to_local(d), False


def parse_events(text: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    depth = 0
    for line in unfold(text):
        if not line:
            continue
        name, params, value = split_prop(line)
        if name == "BEGIN":
            if value.upper() == "VEVENT":
                cur = {"exdates": []}
            elif cur is not None:
                depth += 1
            continue
        if name == "END":
            if value.upper() == "VEVENT" and cur is not None:
                if "DTSTART" in cur:
                    events.append(cur)
                cur, depth = None, 0
            elif cur is not None and depth:
                depth -= 1
            continue
        if cur is None or depth:
            continue
        if name in ("DTSTART", "DTEND", "RECURRENCE-ID"):
            try:
                cur[name] = parse_dt(value, params)
            except ValueError:
                pass
        elif name == "EXDATE":
            for v in value.split(","):
                try:
                    cur["exdates"].append(parse_dt(v, params)[0])
                except ValueError:
                    pass
        elif name == "CATEGORIES":
            cur.setdefault("CATEGORIES", []).extend(unescape(c).strip() for c in re.split(r"(?<!\\),", value) if c.strip())
        elif name in ("SUMMARY", "DESCRIPTION", "LOCATION", "URL", "UID", "RRULE", "X-ALT-DESC", "STATUS", "DURATION"):
            if name == "X-ALT-DESC" and "DESCRIPTION" in cur:
                continue
            cur[name] = unescape(value) if name not in ("RRULE", "URL") else value
    return events


def parse_rrule(rule: str) -> Dict[str, str]:
    return dict(p.split("=", 1) for p in rule.split(";") if "=" in p)


def expand(start: dt.datetime, rule: str, exdates: List[dt.datetime], window_start: dt.datetime,
           window_end: dt.datetime, limit: int = 120) -> List[dt.datetime]:
    r = parse_rrule(rule)
    freq = r.get("FREQ", "")
    if freq == "MONTHLY":
        return expand_monthly(start, r, exdates, window_start, window_end, limit)
    if freq not in ("DAILY", "WEEKLY"):
        return [start]
    interval = int(r.get("INTERVAL", "1") or 1)
    count = int(r["COUNT"]) if "COUNT" in r else None
    until = None
    if "UNTIL" in r:
        try:
            until = parse_dt(r["UNTIL"], {})[0]
            if until.hour == 0 and until.minute == 0 and len(r["UNTIL"]) == 8:
                until = until + dt.timedelta(days=1)
        except ValueError:
            until = None
    bydays = [_DAYS[d[-2:]] for d in r.get("BYDAY", "").split(",") if d[-2:] in _DAYS]
    if freq == "WEEKLY" and not bydays:
        bydays = [start.weekday()]
    ex = {e.replace(tzinfo=None) for e in exdates} | {e.date() for e in exdates if e.hour == 0 and e.minute == 0}
    out: List[dt.datetime] = []
    n = 0
    day = start.date()
    week0 = start.date() - dt.timedelta(days=start.weekday())
    while len(out) < limit:
        d_local = dt.datetime(day.year, day.month, day.day, start.hour, start.minute, start.second, tzinfo=TZ)
        if until and d_local > until:
            break
        if d_local > window_end:
            break
        if freq == "DAILY":
            ok = (day - start.date()).days % interval == 0 and (not bydays or day.weekday() in bydays)
        else:
            weeks = ((day - week0).days // 7)
            ok = weeks % interval == 0 and day.weekday() in bydays
        if ok and d_local >= start:
            n += 1
            if count is not None and n > count:
                break
            if d_local.replace(tzinfo=None) not in ex and day not in ex and d_local >= window_start:
                out.append(d_local)
        day += dt.timedelta(days=1)
    return out


def _month_days(year: int, month: int, r: Dict[str, str], start: dt.datetime) -> List[dt.date]:
    """Days of one month selected by BYDAY (optionally "2SA"/"-1FR"), BYSETPOS and BYMONTHDAY."""
    first = dt.date(year, month, 1)
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    days = [first + dt.timedelta(days=i) for i in range((nxt - first).days)]
    if "BYMONTHDAY" in r:
        want = {int(x) for x in r["BYMONTHDAY"].split(",") if x.strip().lstrip("-").isdigit()}
        return [d for d in days if d.day in want or (d.day - len(days) - 1) in want]
    if "BYDAY" not in r:
        return [d for d in days if d.day == start.day]
    picked: List[dt.date] = []
    plain = []
    for tok in r["BYDAY"].split(","):
        m = re.fullmatch(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)", tok.strip())
        if not m:
            continue
        wd = _DAYS[m.group(2)]
        matches = [d for d in days if d.weekday() == wd]
        if m.group(1):
            n = int(m.group(1))
            if -len(matches) <= n <= len(matches) and n != 0:
                picked.append(matches[n - 1] if n > 0 else matches[n])
        else:
            plain.extend(matches)
    plain.sort()
    if "BYSETPOS" in r and plain:
        for pos in r["BYSETPOS"].split(","):
            n = int(pos)
            if -len(plain) <= n <= len(plain) and n != 0:
                picked.append(plain[n - 1] if n > 0 else plain[n])
    elif plain:
        picked.extend(plain)
    return sorted(set(picked))


def expand_monthly(start: dt.datetime, r: Dict[str, str], exdates: List[dt.datetime], window_start: dt.datetime,
                   window_end: dt.datetime, limit: int = 60) -> List[dt.datetime]:
    interval = int(r.get("INTERVAL", "1") or 1)
    count = int(r["COUNT"]) if "COUNT" in r else None
    until = None
    if "UNTIL" in r:
        try:
            until = parse_dt(r["UNTIL"], {})[0]
        except ValueError:
            until = None
    ex = {e.replace(tzinfo=None) for e in exdates}
    out: List[dt.datetime] = []
    n = 0
    y, mo = start.year, start.month
    while len(out) < limit:
        for day in _month_days(y, mo, r, start):
            d_local = dt.datetime(day.year, day.month, day.day, start.hour, start.minute, start.second, tzinfo=TZ)
            if d_local < start:
                continue
            if (until and d_local > until) or d_local > window_end:
                return out
            n += 1
            if count is not None and n > count:
                return out
            if d_local.replace(tzinfo=None) not in ex and d_local >= window_start:
                out.append(d_local)
        mo += interval
        while mo > 12:
            mo -= 12
            y += 1
        if dt.datetime(y, mo, 1, tzinfo=TZ) > window_end:
            break
    return out


def to_raw(events: List[Dict[str, Any]], ctx_now: dt.datetime, window_end: dt.datetime) -> List[RawEvent]:
    overrides = {(e.get("UID"), e["RECURRENCE-ID"][0]) for e in events if "RECURRENCE-ID" in e}
    out: List[RawEvent] = []
    for e in events:
        if (e.get("STATUS") or "").upper() == "CANCELLED":
            continue
        start, date_only = e["DTSTART"]
        end = e.get("DTEND", (None, False))[0]
        if date_only and end is not None and (end - start).days <= 1:
            end = None
        duration = (end - start) if end else None
        starts = [start]
        if "RRULE" in e and "RECURRENCE-ID" not in e:
            starts = expand(start, e["RRULE"], e["exdates"], ctx_now - dt.timedelta(days=1), window_end)
        for s in starts:
            if s != start and (e.get("UID"), s) in overrides:
                continue
            uid = e.get("UID") or (e.get("SUMMARY", "") + e.get("URL", ""))
            ev: RawEvent = {
                "guid": f"{uid}@{s.isoformat()}",
                "title": nz.clean_title(e.get("SUMMARY", "")),
                "html": nz.strip_html(e.get("DESCRIPTION", "") or e.get("X-ALT-DESC", "")),
                "start": s,
                "end": (s + duration) if duration else None,
                "allDay": date_only,
                "url": (e.get("URL") or "").strip(),
                "categories": e.get("CATEGORIES", []),
            }
            loc = nz.one_line(e.get("LOCATION", ""))
            if loc:
                ev["venueName"] = loc.split(",")[0].strip()
                ev["venueAddress"] = loc
            out.append(ev)
    return out


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    urls = cfg.get("urls") or [cfg["url"]]
    fixtures = cfg.get("fixtures") or [cfg.get("fixture")]
    out: List[RawEvent] = []
    for i, url in enumerate(urls):
        fx = fixtures[i] if i < len(fixtures) else None
        if ctx.fetcher.offline and not fx:
            continue
        text = ctx.fetcher.get(url, fx).decode("utf-8", "replace")
        if "BEGIN:VCALENDAR" not in text:
            raise ValueError("not an iCalendar document")
        evs = to_raw(parse_events(text), ctx.now, ctx.window_end)
        default_url = cfg.get("eventUrl") or cfg.get("homepage") or url
        for ev in evs:
            if not ev["url"].startswith("http"):
                m = re.search(r"https?://\S+?(?:EID|eid)=\d+", ev["html"])
                ev["url"] = m.group(0) if m else default_url
            ev["html"] = re.sub(r"\s*https?://\S+?calendar\.aspx\?EID=\d+\S*", "", ev["html"], flags=re.I).strip()
            if ev.get("venueName", "").startswith("-") or ev.get("venueAddress", "").startswith("-"):
                loc = ev.get("venueAddress", "").lstrip("- ").strip()
                ev["venueAddress"] = loc
                ev["venueName"] = loc
        out.extend(evs)
    return out
