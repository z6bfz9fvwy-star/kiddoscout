"""Common source types.

Every event source is a module exposing ``fetch(cfg, ctx) -> list[RawEvent]``. Raising any
exception marks the source failed; ``build`` then falls back to the previous bundle.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

try:
    from typing import TypedDict
except ImportError:  # pragma: no cover
    TypedDict = dict  # type: ignore

from ..http import Fetcher


class RawEvent(TypedDict, total=False):
    """Normalised source record. For all-day events ``end`` is the exclusive midnight after the
    last day (iCal DTEND semantics) or None for a single day."""
    guid: str
    title: str
    html: str
    start: dt.datetime
    end: Optional[dt.datetime]
    allDay: bool
    url: str
    venueName: str
    venueAddress: str
    lat: float
    lon: float
    city: str
    cost: str
    categories: List[str]
    ageText: str
    registration: str  # "none" | "recommended" | "required"
    isFree: bool
    setting: str
    zh: str  # Chinese title, when a source provides one (recurring.json)
    zhSummary: str
    featured: bool
    isRecurringProgram: bool
    placeId: str


@dataclass
class SourceContext:
    fetcher: Fetcher
    now: dt.datetime
    horizon_days: int = 45
    env: Dict[str, str] = field(default_factory=dict)
    data_dir: str = ""
    places: List[Dict[str, Any]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def window_end(self) -> dt.datetime:
        return self.now + dt.timedelta(days=self.horizon_days)


class SourceDisabled(Exception):
    """Raised by optional sources (e.g. LLM-backed) that are intentionally inactive."""
