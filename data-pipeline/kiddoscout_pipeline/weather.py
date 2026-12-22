"""7-day forecast from the US National Weather Service (api.weather.gov, free, needs a User-Agent)."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from .http import Fetcher
from .models import ForecastDay, LocalizedText
from .timeutil import parse_iso

CONDITION_RULES = [
    ("thunderstorm", r"thunder|t-storm"),
    ("snow", r"snow|sleet|flurr|ice|wintry|freezing"),
    ("rain", r"rain|shower|drizzle"),
    ("fog", r"fog|haze|smoke|mist"),
    ("wind", r"wind|breez|blustery"),
    ("cloudy", r"^(mostly )?cloudy|overcast"),
    ("partlyCloudy", r"partly|mostly sunny|mostly clear|few clouds|scattered clouds"),
    ("clear", r"sunny|clear|fair"),
]
ZH = {
    "thunderstorm": "雷阵雨", "snow": "雪", "rain": "有雨", "fog": "有雾", "wind": "大风", "cloudy": "多云",
    "partlyCloudy": "晴间多云", "clear": "晴", "unknown": "未知",
}


def condition_for(short: str) -> str:
    s = short.lower()
    for cond, rx in CONDITION_RULES:
        if re.search(rx, s):
            return cond
    return "unknown"


def merge_periods(periods: List[Dict[str, Any]]) -> List[ForecastDay]:
    days: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for p in periods:
        date = parse_iso(p["startTime"]).date().isoformat()
        if date not in days:
            days[date] = {"high": None, "low": None, "precip": 0, "short": None}
            order.append(date)
        d = days[date]
        temp = p.get("temperature")
        if isinstance(temp, dict):
            temp = temp.get("value")
        if p.get("temperatureUnit") == "C" and temp is not None:
            temp = round(temp * 9 / 5 + 32)
        pop = (p.get("probabilityOfPrecipitation") or {}).get("value") or 0
        d["precip"] = max(d["precip"], int(pop))
        if p.get("isDaytime"):
            d["high"] = temp
            d["short"] = p.get("shortForecast") or d["short"]
        else:
            d["low"] = temp
            if d["short"] is None:
                d["short"] = p.get("shortForecast")
    out: List[ForecastDay] = []
    for date in order:
        d = days[date]
        hi, lo = d["high"], d["low"]
        if hi is None and lo is None:
            continue
        hi = hi if hi is not None else lo
        lo = lo if lo is not None else hi
        cond = condition_for(d["short"] or "")
        out.append(ForecastDay(date=date, highF=int(round(hi)), lowF=int(round(min(lo, hi))), precipChance=min(100, d["precip"]),
                               condition=cond, summary=LocalizedText(en=d["short"], zh=ZH[cond]) if d["short"] else None))
    return out[:7]


def fetch_forecast(lat: float, lon: float, fetcher: Fetcher, fixtures: Optional[Dict[str, str]] = None) -> List[ForecastDay]:
    fixtures = fixtures or {}
    headers = {"Accept": "application/geo+json"}
    pts = json.loads(fetcher.get(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}", fixtures.get("points"),
                                 headers=headers, robots=False))
    url = pts["properties"]["forecast"]
    fc = json.loads(fetcher.get(url, fixtures.get("forecast"), headers=headers, robots=False))
    return merge_periods(fc["properties"]["periods"])
