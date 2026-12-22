"""WordPress ``/wp-json/wp/v2/<type>`` posts whose slug ends in ``-YYYYMMDD`` (e.g. the Bullock Museum).

The API exposes no event times, so these become all-day events dated from the slug.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Dict, List

from .. import normalize as nz
from ..timeutil import TZ
from .base import RawEvent, SourceContext

_SLUG_DATE = re.compile(r"-(20\d{2})(\d{2})(\d{2})$")


def parse(items: List[Dict[str, Any]]) -> List[RawEvent]:
    out: List[RawEvent] = []
    for it in items:
        m = _SLUG_DATE.search(it.get("slug", ""))
        if not m:
            continue
        try:
            day = dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=TZ)
        except ValueError:
            continue
        title = nz.clean_title((it.get("title") or {}).get("rendered", ""))
        text = nz.strip_html((it.get("excerpt") or {}).get("rendered", "") or (it.get("content") or {}).get("rendered", ""))
        out.append({"guid": str(it.get("id")) + "@" + it["slug"], "title": title, "html": text, "start": day,
                    "end": None, "allDay": True, "url": it.get("link") or "", "categories": []})
    return out


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    data = json.loads(ctx.fetcher.get(cfg["url"], cfg.get("fixture")).decode("utf-8"))
    events = parse(data)
    excl = cfg.get("excludeTitle")
    if excl:
        events = [e for e in events if not re.search(excl, e["title"], re.I)]
    return events
