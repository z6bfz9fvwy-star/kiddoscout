"""Austin Public Library events RSS.

``pubDate`` is the event start (no end time). The description starts with "<Branch> - ".
The plain feed URL is sometimes served from a stale cache, so several URL variants are
fetched and merged by guid. Kid relevance uses the ``/event/<category-slug>/`` path.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .. import normalize as nz
from ..timeutil import parse_rfc822
from .base import RawEvent, SourceContext
from .rss_common import parse_rss_items

INCLUDE_SLUGS = {
    "storytimes", "books-and-babies", "early-literacy-playgroup", "youth-programs-workshops", "lego-lab",
    "music-movement", "celebrations", "nature-and-environment", "gaming", "making-crafting", "all-ages-storytime",
    "toddler-storytime", "preschool-storytime", "pajama-storytime", "bilingual-storytime", "science-and-steam",
    "chinese-mandarin-english-storytime", "family-programs", "teen-programs", "kids-programs", "sensory-storytime",
    "barking-book-buddies", "nbtween-book-club", "movies", "music", "pop-library", "crafternoon", "board-games",
    "chess-club", "central-library-concerts",
}
EXCLUDE_SLUGS = {
    "health-wellness", "talk-time", "practiquemos-espanol", "language-practice", "crafty-adult", "book-clubs",
    "computers-technology", "tech-time", "computacion-basica", "conversation-cafe", "lectures-panels-conversations",
    "steeped-books", "cafe-au-lit", "writing", "fixit-clinic", "graphic-novel-book-club", "ya-adults-book-club",
}
# Slugs that are always for kids — no keyword check needed.
ALWAYS_KID = {
    "storytimes", "books-and-babies", "early-literacy-playgroup", "youth-programs-workshops", "lego-lab",
    "music-movement", "all-ages-storytime", "toddler-storytime", "preschool-storytime", "pajama-storytime",
    "bilingual-storytime", "chinese-mandarin-english-storytime", "sensory-storytime", "barking-book-buddies",
    "nbtween-book-club", "celebrations",
}


def slug_of(link: str) -> str:
    m = re.search(r"/event/([^/]+)/", link)
    return m.group(1) if m else ""


def apl_kid_relevant(slug: str, title: str, text: str) -> bool:
    if slug in EXCLUDE_SLUGS:
        return False
    if slug in ALWAYS_KID:
        return not re.search(r"adults? only|\b(18|21)\s*\+", title, re.I)
    if slug in INCLUDE_SLUGS:
        return nz.is_kid_relevant(title, text, [slug.replace("-", " ")])
    # programs-workshops and unknown slugs: keywords must say kids
    return nz.is_kid_relevant(title, text, [], {"descriptionMatch": False})


def parse(data: bytes) -> List[RawEvent]:
    out: List[RawEvent] = []
    for it in parse_rss_items(data):
        link = str(it.get("link", "")).replace("http://", "https://", 1)
        desc = nz.strip_html(str(it.get("description", "")))
        venue = ""
        m = re.match(r"^(.{3,80}?)\s+-\s+(.*)$", desc, re.S)
        if m:
            venue, desc = m.group(1).strip(), m.group(2).strip()
        ev: RawEvent = {
            "guid": str(it.get("guid") or link).replace("http://", "https://", 1),
            "title": nz.clean_title(str(it.get("title", ""))),
            "html": desc,
            "start": parse_rfc822(str(it["pubDate"])),
            "end": None,
            "allDay": False,
            "url": link,
            "venueName": venue,
            "city": "Austin",
            "categories": [slug_of(link).replace("-", " ")] if slug_of(link) else [],
        }
        out.append(ev)
    return out


def fetch(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    merged: Dict[str, RawEvent] = {}
    urls = cfg.get("urls") or [cfg["url"]]
    fixtures = cfg.get("fixtures") or [cfg.get("fixture")]
    errors = []
    for i, url in enumerate(urls):
        fx = fixtures[i] if i < len(fixtures) else None
        if ctx.fetcher.offline and not fx:
            continue
        try:
            for ev in parse(ctx.fetcher.get(url, fx)):
                merged.setdefault(ev["guid"], ev)
        except Exception as e:  # one variant failing is fine if another works
            errors.append(f"{url}: {e}")
    if not merged and errors:
        raise RuntimeError("; ".join(errors))
    result = []
    for ev in merged.values():
        slug = slug_of(ev["url"])
        if apl_kid_relevant(slug, ev["title"], ev["html"]):
            ev["kidChecked"] = True  # type: ignore[typeddict-unknown-key]
            result.append(ev)
    return result
