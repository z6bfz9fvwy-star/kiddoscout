"""Optional: family events mentioned in local subreddits, extracted by Claude.

Only runs when ``ANTHROPIC_API_KEY`` is present. reddit.com's robots.txt currently disallows
generic crawlers (checked 2026-12-21), and the fetcher enforces robots.txt, so this source is
shipped disabled in sources.json; see SOURCES.md.
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.parse
from typing import Any, Dict, List

from .. import llm
from ..timeutil import parse_iso
from .base import RawEvent, SourceContext, SourceDisabled

QUERY = "(kids OR family OR toddler OR children) AND (event OR festival OR storytime OR free)"

EXTRACT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["events"],
    "properties": {"events": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["post", "title", "start", "venue", "city", "summary", "cost"],
        "properties": {
            "post": {"type": "integer"}, "title": {"type": "string"},
            "start": {"type": "string", "description": "ISO-8601 local start, e.g. 2026-12-26T10:00:00-06:00"},
            "venue": {"type": "string"}, "city": {"type": "string"}, "summary": {"type": "string"},
            "cost": {"type": "string"}}}}},
}
SYSTEM = ("Extract concrete, family-friendly public events in the Austin, Texas area from Reddit posts. "
          "Only include an event when the post states its date and place; never guess. Use America/Chicago times. "
          "Skip adults-only, bar, and private events.")


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    client = llm.client_from_env(ctx.env)
    if client is None:
        raise SourceDisabled("disabled: no API key")
    posts: List[Dict[str, str]] = []
    for sub in cfg.get("subreddits", ["Austin"]):
        url = f"https://www.reddit.com/r/{sub}/search.json?" + urllib.parse.urlencode(
            {"q": QUERY, "restrict_sr": 1, "sort": "new", "t": "week", "limit": 50})
        data = json.loads(ctx.fetcher.get(url, cfg.get("fixture")))
        for child in data.get("data", {}).get("children", []):
            d = child.get("data", {})
            posts.append({"url": "https://www.reddit.com" + d.get("permalink", ""),
                          "text": (d.get("title", "") + "\n" + d.get("selftext", ""))[:3000]})
    out: List[RawEvent] = []
    for i in range(0, len(posts), 15):
        batch = posts[i:i + 15]
        user = f"Today is {ctx.now.date().isoformat()}.\n" + json.dumps(
            [{"post": n, "text": p["text"]} for n, p in enumerate(batch)], ensure_ascii=False)
        res = client.json_call(SYSTEM, user, EXTRACT_SCHEMA)
        for e in res.get("events", []):
            try:
                start = parse_iso(e["start"])
                src = batch[int(e["post"])]
            except (ValueError, IndexError, KeyError):
                continue
            if start < ctx.now - dt.timedelta(hours=12) or not e["venue"]:
                continue
            out.append({"guid": src["url"] + "#" + e["title"], "title": e["title"], "html": e["summary"],
                        "start": start, "end": None, "allDay": False, "url": src["url"],
                        "venueName": e["venue"], "city": e["city"], "cost": e["cost"], "categories": []})
    return out
