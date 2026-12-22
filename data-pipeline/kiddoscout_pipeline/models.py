"""Bundle data model. ``to_json()`` omits ``None`` fields (the schema never uses null)."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _clean(value: Any) -> Any:
    if dataclasses.is_dataclass(value):
        return {k: _clean(v) for k, v in _fields(value) if v is not None}
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


def _fields(obj: Any):
    for f in dataclasses.fields(obj):
        yield f.metadata.get("json", f.name), getattr(obj, f.name)


class JsonModel:
    def to_json(self) -> Dict[str, Any]:
        return _clean(self)


@dataclass
class LocalizedText(JsonModel):
    en: str
    zh: Optional[str] = None


@dataclass
class GeoPoint(JsonModel):
    lat: float
    lon: float


@dataclass
class Address(JsonModel):
    city: str
    state: str = "TX"
    line1: Optional[str] = None
    line2: Optional[str] = None
    zip: Optional[str] = None


@dataclass
class Price(JsonModel):
    isFree: bool
    minUSD: Optional[float] = None
    maxUSD: Optional[float] = None
    text: Optional[LocalizedText] = None
    freeDays: Optional[LocalizedText] = None


@dataclass
class AgeRange(JsonModel):
    minMonths: Optional[int] = None
    maxMonths: Optional[int] = None


@dataclass
class Venue(JsonModel):
    name: str
    placeId: Optional[str] = None
    address: Optional[Address] = None
    geo: Optional[GeoPoint] = None
    cityId: Optional[str] = None
    areaId: Optional[str] = None


@dataclass
class Event(JsonModel):
    id: str
    sourceId: str
    title: LocalizedText
    categories: List[str]
    setting: str
    start: str
    allDay: bool
    venue: Venue
    price: Price
    registration: str
    url: str
    isRecurringProgram: bool
    featured: bool = False
    tags: List[str] = field(default_factory=list)
    summary: Optional[LocalizedText] = None
    end: Optional[str] = None
    ages: Optional[AgeRange] = None
    agesEstimated: Optional[bool] = None


@dataclass
class SourceStatus(JsonModel):
    id: str
    name: str
    ok: bool
    eventCount: int
    fetchedAt: str
    usedFallback: bool
    kind: Optional[str] = None
    error: Optional[str] = None


@dataclass
class ForecastDay(JsonModel):
    date: str
    highF: int
    lowF: int
    precipChance: int
    condition: str
    summary: Optional[LocalizedText] = None


# Places are assembled as plain dicts (they come from hand-curated JSON and OSM);
# see places.py. The schema check guards their shape.
Place = Dict[str, Any]
