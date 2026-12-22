"""Time helpers. All output timestamps are ``YYYY-MM-DDTHH:MM:SS±HH:MM`` without fractions."""
from __future__ import annotations

import datetime as dt
import re
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

TZ_NAME = "America/Chicago"
TZ = ZoneInfo(TZ_NAME)


def now_local() -> dt.datetime:
    return dt.datetime.now(TZ).replace(microsecond=0)


def to_local(d: dt.datetime) -> dt.datetime:
    if d.tzinfo is None:
        d = d.replace(tzinfo=TZ)
    return d.astimezone(TZ).replace(microsecond=0)


def fmt(d: dt.datetime) -> str:
    d = to_local(d)
    s = d.strftime("%Y-%m-%dT%H:%M:%S%z")
    return s[:-2] + ":" + s[-2:]


def parse_iso(s: str) -> dt.datetime:
    """Parse ISO-8601 (with ``Z`` or offset or naive=local)."""
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    s = re.sub(r"T(\d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?([+-])(\d):?(\d{2})$", r"T\1\g<2>0\3:\4", s)
    s = re.sub(r"T(\d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?([+-])(\d{2}):?(\d{2})$", r"T\1\2\3:\4", s)
    s = re.sub(r"(T\d{2}:\d{2}:\d{2})\.\d+$", r"\1", s)
    d = dt.datetime.fromisoformat(s)
    return to_local(d)


def parse_rfc822(s: str) -> dt.datetime:
    return to_local(parsedate_to_datetime(s.strip()))


def parse_local_naive(s: str, fmt_str: str = "%Y-%m-%d %H:%M:%S") -> dt.datetime:
    return dt.datetime.strptime(s.strip(), fmt_str).replace(tzinfo=TZ)


def local_midnight(day: dt.date) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, tzinfo=TZ)


def today_str(now: dt.datetime | None = None) -> str:
    return (now or now_local()).date().isoformat()
