"""Hand-verified recurring programs from ``data/<region>/recurring.json``.

Each entry has ``rule`` = {weekdays: [1..7], nth?: [1..5 | -1], start: "HH:MM", end?: "HH:MM"}
or ``dates`` (explicit YYYY-MM-DD list), plus validFrom/validTo/excludeDates.
Every entry must carry ``sourceUrl`` and ``verifiedAt`` (checked by tests).
"""
from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any, Dict, List

from ..timeutil import TZ
from .base import RawEvent, SourceContext


def _nth_of_month(day: dt.date) -> int:
    return (day.day - 1) // 7 + 1


def _is_last_of_month(day: dt.date) -> bool:
    return (day + dt.timedelta(days=7)).month != day.month


def occurrences(entry: Dict[str, Any], start_day: dt.date, days: int) -> List[dt.date]:
    valid_from = dt.date.fromisoformat(entry["validFrom"]) if entry.get("validFrom") else None
    valid_to = dt.date.fromisoformat(entry["validTo"]) if entry.get("validTo") else None
    excluded = {dt.date.fromisoformat(d) for d in entry.get("excludeDates", [])}
    out = []
    explicit = {dt.date.fromisoformat(d) for d in entry.get("dates", [])}
    rule = entry.get("rule") or {}
    for i in range(days + 1):
        day = start_day + dt.timedelta(days=i)
        if valid_from and day < valid_from or valid_to and day > valid_to or day in excluded:
            continue
        if explicit:
            if day in explicit:
                out.append(day)
            continue
        if day.isoweekday() not in rule.get("weekdays", []):
            continue
        nth = rule.get("nth")
        if nth and not (_nth_of_month(day) in nth or (-1 in nth and _is_last_of_month(day))):
            continue
        out.append(day)
    return out


def _at(day: dt.date, hhmm: str) -> dt.datetime:
    h, m = hhmm.split(":")
    return dt.datetime(day.year, day.month, day.day, int(h), int(m), tzinfo=TZ)


def _span_event(e: Dict[str, Any], now: dt.datetime) -> List[RawEvent]:
    """One multi-day all-day event for ``span: {from, to}`` (inclusive dates), e.g. a light show
    open every night for weeks — a single card instead of one per night."""
    first = dt.date.fromisoformat(e["span"]["from"])
    last = dt.date.fromisoformat(e["span"]["to"])
    if last < now.date():
        return []
    start = _at(first, "00:00")
    end = _at(last + dt.timedelta(days=1), "00:00")  # RawEvent convention: exclusive midnight
    return [_raw(e, start, end if last > first else None, True)]


def _raw(e: Dict[str, Any], start: dt.datetime, end: Any, all_day: bool) -> RawEvent:
    ev: RawEvent = {
        "guid": f"{e['id']}@{start.isoformat()}",
        "title": e["title"]["en"],
        "zh": e["title"].get("zh", ""),
        "html": e.get("summary", {}).get("en", ""),
        "zhSummary": e.get("summary", {}).get("zh", ""),
        "start": start,
        "end": end,
        "allDay": all_day,
        "url": e["url"],
        "categories": [],
        "isRecurringProgram": e.get("isRecurringProgram", "span" not in e and not e.get("dates")),
        "featured": bool(e.get("featured", False)),
        "kidChecked": True,  # type: ignore[typeddict-unknown-key]
    }
    for key in ("placeId", "venueName", "venueAddress", "setting", "registration", "city"):
        if key in e:
            ev[key] = e[key]  # type: ignore[literal-required]
    for key in ("eventCategories", "price", "ages", "tags"):
        if key in e:
            ev[key] = e[key]  # type: ignore[literal-required]
    if "geo" in e:
        ev["lat"], ev["lon"] = e["geo"]["lat"], e["geo"]["lon"]
    return ev


def expand(entries: List[Dict[str, Any]], now: dt.datetime, days: int) -> List[RawEvent]:
    out: List[RawEvent] = []
    for e in entries:
        if "span" in e:
            out.extend(_span_event(e, now))
            continue
        rule = e.get("rule") or {}
        times = rule.get("times") or [{"start": rule.get("start"), "end": rule.get("end")}]
        for day in occurrences(e, now.date(), days):
            for t in times:
                all_day = not t.get("start")
                start = _at(day, t["start"]) if not all_day else _at(day, "00:00")
                end = _at(day, t["end"]) if t.get("end") and not all_day else None
                ev = _raw(e, start, end, all_day)
                out.append(ev)
    return out


def load(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("programs") or data.get("events") or []


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    return expand(load(os.path.join(ctx.data_dir, cfg.get("file", "recurring.json"))), ctx.now, ctx.horizon_days)
