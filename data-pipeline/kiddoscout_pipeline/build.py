"""Assemble a region bundle: places (curated + OSM), events (all sources), forecast; validate; write."""
from __future__ import annotations

import datetime as dt
import hashlib
import importlib
import json
import os
import re
import shutil
import traceback
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import normalize as nz
from . import osm_filter
from . import city_parks
from .enrich import enrich_austin
from .http import FetchError, Fetcher, fetch
from .llm import LLMBudgetExceeded, client_from_env, translate_batch
from .models import Address, AgeRange, Event, GeoPoint, LocalizedText, Price, SourceStatus, Venue
from .schema_check import check_bundle
from .sources import osm_overpass
from .sources.base import RawEvent, SourceContext, SourceDisabled
from .timeutil import fmt, now_local, parse_iso
from .weather import fetch_forecast

PIPELINE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PIPELINE_DIR, "data")
CACHE_DIR = os.path.join(PIPELINE_DIR, ".cache")
STATIC_DIR = os.path.join(PIPELINE_DIR, "static")
PAST_GRACE = dt.timedelta(hours=12)
HORIZON_DAYS = 45
OSM_ATTRIBUTION = "Map data © OpenStreetMap contributors (ODbL)"
NWS_ATTRIBUTION = "Weather: U.S. National Weather Service (api.weather.gov)"

SOURCE_MODULES = {
    "apl_rss": "apl_rss", "apl_html": "apl_html", "tribe_json": "tribe_json", "ical": "ical", "libcal": "libcal",
    "assabet_rss": "assabet_rss", "jsonld_events": "jsonld_events", "recurring": "recurring",
    "reddit_llm": "reddit_llm", "wp_event_slug": "wp_event_slug", "revize_calendar": "revize_calendar",
    "withapps_connect": "withapps_connect",
}


class BuildError(Exception):
    pass


MAX_PLACE_DROP = 0.30
MAX_EVENT_DROP = 0.60
MIN_OK_EVENT_SOURCES = 4


def regression_errors(bundle: Dict[str, Any], prev: Optional[Dict[str, Any]], only: Optional[str] = None) -> List[str]:
    """Reasons to refuse publishing (CI keeps the old site). Bypass with --allow-regression.
    With ``--only`` the other sources are copied from the previous bundle, so their ok flags say
    nothing about this run and the source-count check is skipped."""
    errs = []
    ok_sources = [s for s in bundle["sources"] if s.get("kind") == "events" and s["ok"] and s["eventCount"] > 0]
    if any(x.get("id") == "osm" and not x["eventCount"] for x in bundle["sources"]):
        errs.append("no OpenStreetMap places")
    if not only and len(ok_sources) < MIN_OK_EVENT_SOURCES:
        errs.append(f"only {len(ok_sources)} event sources ok (< {MIN_OK_EVENT_SOURCES})")
    if prev:
        pp, pe = len(prev.get("places", [])), len(prev.get("events", []))
        np_, ne = len(bundle["places"]), len(bundle["events"])
        if pp and np_ < pp * (1 - MAX_PLACE_DROP):
            errs.append(f"places dropped {pp} → {np_} (> {int(MAX_PLACE_DROP * 100)}%)")
        if pe and ne < pe * (1 - MAX_EVENT_DROP):
            errs.append(f"events dropped {pe} → {ne} (> {int(MAX_EVENT_DROP * 100)}%)")
    return errs


def city_mismatches(bundle: Dict[str, Any], region: Dict[str, Any]) -> List[str]:
    """Places whose address.city is neither their city's name nor one of its postal names/aliases."""
    cities = {c["id"]: c for c in osm_filter.city_lookup(region)}
    out = []
    for p in bundle["places"]:
        c = cities.get(p["cityId"])
        name = p["address"]["city"].strip().lower()
        if c and name != c["en"].lower() and name not in c["postalCities"] and name not in c["aliases"]:
            out.append(f"{p['id']}: address.city={p['address']['city']!r} cityId={p['cityId']}")
    return out


@dataclass
class BuildReport:
    out_path: str = ""
    sources: List[Dict[str, Any]] = field(default_factory=list)
    place_count: int = 0
    event_count: int = 0
    events_next7: int = 0
    category_counts: Dict[str, int] = field(default_factory=dict)
    osm_stats: Dict[str, int] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    city_mismatches: List[str] = field(default_factory=list)
    city_counts: Dict[str, Dict[str, int]] = field(default_factory=dict)


# ------------------------------------------------------------------ data loading

def load_json(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_region_data(region_id: str, data_dir: str = DATA_DIR) -> Dict[str, Any]:
    d = os.path.join(data_dir, region_id)
    if not os.path.isdir(d):
        raise BuildError(f"unknown region {region_id!r} ({d} missing)")

    def opt(name: str, default: Any) -> Any:
        p = os.path.join(d, name)
        return load_json(p) if os.path.exists(p) else default

    return {
        "dir": d,
        "region": load_json(os.path.join(d, "region.json")),
        "sources": load_json(os.path.join(d, "sources.json"))["sources"],
        "places": opt("places.json", {"places": []})["places"],
        "venues": opt("venues.json", {"venues": []})["venues"],
        "address_geo": opt("address-geo.json", {}),
        "featured": opt("featured.json", {}),
        "glossary": opt("glossary.zh.json", {}),
        "pard": opt("austin-pard.json", None),
        "photos": {k: v for k, v in opt("photos.json", {}).get("photos", {}).items()
                   if os.path.exists(os.path.join(STATIC_DIR, "photos", v["file"]))},
        "cityParks": opt("city-parks.json", None),
    }


def public_region(region: Dict[str, Any]) -> Dict[str, Any]:
    """Strip pipeline-only keys (bbox, notes, radiusMiles) so the bundle matches the schema."""
    out = {k: region[k] for k in ("id", "name", "timeZone", "center", "defaultHome")}
    out["areas"] = [{"id": a["id"], "name": a["name"],
                     "cities": [{"id": c["id"], "name": {"en": c["name"]["en"]}, "center": c["center"]} for c in a["cities"]]}
                    for a in region["areas"]]
    return out


def load_previous(ref: Optional[str]) -> Optional[Dict[str, Any]]:
    if not ref:
        return None
    try:
        if os.path.exists(ref):
            return load_json(ref)
        return json.loads(fetch(ref, timeout=30, retries=2).decode("utf-8"))
    except FetchError as e:
        if str(e) == "HTTP 404":
            print(f"  previous bundle not found ({ref}) — first deploy? building without fallback")
        else:
            print("::warning::" if os.environ.get("GITHUB_ACTIONS") else "", end="")
            print(f"WARNING: previous bundle could not be downloaded ({ref}): {e} — per-source fallback is DISABLED for this build")
        return None
    except (OSError, ValueError) as e:
        print(f"WARNING: previous bundle unreadable ({ref}): {e} — per-source fallback is DISABLED for this build")
        return None


# ------------------------------------------------------------------ places

def merge_curated(curated: List[Dict[str, Any]], osm: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Curated wins over any OSM record of the same site (same street line, inside the OSM park
    polygon with a similar name, or similar-named park/nature area within 600 m); the OSM
    amenity tags and features fill gaps in the curated entry."""
    kept: List[Dict[str, Any]] = []
    dropped = 0
    for o in osm:
        twin = next((c for c in curated if osm_filter.same_place(c, o)), None)
        if twin is not None:
            for k, v in o.get("amenities", {}).items():
                twin.setdefault("amenities", {}).setdefault(k, v)
            dropped += 1
            continue
        kept.append(o)
    return curated + kept, dropped


def finalize_places(places: List[Dict[str, Any]], prev_places: Dict[str, Dict[str, Any]], featured_ids: List[str],
                    today: str, photos: Optional[Dict[str, Dict[str, str]]] = None) -> List[Dict[str, Any]]:
    out = []
    for p in places:
        p = json.loads(json.dumps(p))  # deep copy; data files stay untouched
        for key in list(p):
            if key.startswith("_"):
                del p[key]
        prev = prev_places.get(p["id"])
        if prev and prev.get("addedAt") and p.get("sourceId") == "osm":
            p["addedAt"] = min(prev["addedAt"], p.get("addedAt", today))
        if p["id"] in featured_ids:
            p["featured"] = True
        p["name"] = {"en": p["name"]["en"]}  # place names are English-only (user request)
        if not p.get("ages"):
            typical = nz.typical_place_ages(p["categories"])
            if typical:
                p["ages"], p["agesEstimated"] = typical, True
        p.pop("photo", None)
        if p["id"] in (photos or {}):
            ph = photos[p["id"]]
            p["photo"] = {"path": "photos/" + ph["file"], "author": ph["author"], "license": ph["license"],
                          "sourceUrl": ph["sourceUrl"]}
        if ";" in p["name"]["en"]:  # OSM lists alternative names in one field
            p["name"]["en"] = p["name"]["en"].split(";")[-1].strip()
        p.setdefault("tips", [])
        p.setdefault("tags", [])
        p.setdefault("amenities", {})
        p.setdefault("reservation", "none")
        p.setdefault("featured", False)
        out.append(p)
    return out


# ------------------------------------------------------------------ venues

class VenueMatcher:
    def __init__(self, region: Dict[str, Any], venues: List[Dict[str, Any]], places: List[Dict[str, Any]]):
        self.cities = osm_filter.city_lookup(region)
        self.city_by_id = {c["id"]: c for c in self.cities}
        self.venues = venues
        self.places = places
        self.place_by_id = {p["id"]: p for p in places}
        self._norm_places = [(" ".join(nz.norm_tokens(p["name"]["en"])), p) for p in places]

    def city_for_name(self, name: str) -> Optional[Dict[str, Any]]:
        n = (name or "").strip().lower()
        for c in self.cities:
            if c["en"].lower() == n:
                return c
        return None

    def from_place(self, p: Dict[str, Any], display: str = "") -> Venue:
        a = p["address"]
        return Venue(name=display or p["name"]["en"], placeId=p["id"],
                     address=Address(city=a["city"], state=a.get("state", "TX"), line1=a.get("line1"), zip=a.get("zip")),
                     geo=GeoPoint(p["geo"]["lat"], p["geo"]["lon"]), cityId=p["cityId"], areaId=p["areaId"])

    def from_venue_entry(self, v: Dict[str, Any]) -> Venue:
        if v.get("placeId") in self.place_by_id:
            return self.from_place(self.place_by_id[v["placeId"]], v["name"])
        city = self.city_by_id.get(v.get("cityId", ""))
        addr = v.get("address")
        return Venue(name=v["name"],
                     address=Address(city=addr["city"], state=addr.get("state", "TX"), line1=addr.get("line1"), zip=addr.get("zip")) if addr else None,
                     geo=GeoPoint(v["geo"]["lat"], v["geo"]["lon"]) if v.get("geo") else None,
                     cityId=city["id"] if city else None, areaId=city["areaId"] if city else None)

    def find_place_by_name(self, name: str, city_id: Optional[str]) -> Optional[Dict[str, Any]]:
        key = " ".join(nz.norm_tokens(name))
        if len(key) < 6:
            return None
        best = None
        for norm, p in self._norm_places:
            if city_id and p["cityId"] != city_id:
                continue
            if norm == key:
                return p
            if len(key) >= 8 and (key in norm or (len(norm) >= 8 and norm in key)):
                if best is None or (p.get("sourceId") != "osm" and best.get("sourceId") == "osm"):
                    best = p
        return best

    def city_in_text(self, text: str) -> Optional[Dict[str, Any]]:
        t = (text or "").lower()
        for c in sorted(self.cities, key=lambda c: -len(c["en"])):
            if re.search(r"\b" + re.escape(c["en"].lower()) + r"\b", t):
                return c
        return None

    def venue_entry_for(self, name: str, addr: str, source_id: str) -> Optional[Dict[str, Any]]:
        low = " ".join(nz.norm_tokens(name)) if name else ""
        addr_n = " ".join(nz.norm_tokens(addr)) if addr else ""
        for v in self.venues:
            if v.get("sources") and source_id not in v["sources"]:
                continue
            names = [" ".join(nz.norm_tokens(n)) for n in [v["name"]] + v.get("aliases", [])]
            # exact name, or a room inside the venue ("Georgetown Recreation Center Gym 2")
            if low and any(low == n or (len(n) >= 12 and low.startswith(n + " ")) for n in names):
                return v
            if addr_n and any(addr_n.startswith(" ".join(nz.norm_tokens(x))) for x in v.get("addresses", [])):
                return v
        return None

    def match(self, raw: RawEvent, cfg: Dict[str, Any]) -> Venue:
        default = cfg.get("venue") or {}
        if raw.get("placeId") and raw["placeId"] in self.place_by_id:
            return self.from_place(self.place_by_id[raw["placeId"]], raw.get("venueName", ""))
        name, addr = nz.split_venue(raw.get("venueName") or "", raw.get("venueAddress") or "")
        if self.city_for_name(name):
            name = ""  # "Hutto" is where it is, not the venue's name
        if addr:
            raw["venueAddress"] = addr
        city = (self.city_for_name(raw.get("city", "")) or self.city_in_text(addr)
                or self.city_by_id.get(default.get("cityId", "")))
        city_id = city["id"] if city else None
        if name.lower() in ("tbd", "online", "virtual", "offsite", "off-site"):
            name = ""
        entry = self.venue_entry_for(name, addr, cfg["id"])
        if entry:
            return self.from_venue_entry(entry)
        if name:
            p = self.find_place_by_name(name, city_id)
            if p:
                return self.from_place(p, name)
        if "lat" in raw and "lon" in raw:
            lat, lon = raw["lat"], raw["lon"]
            for p in self.places:
                if nz.haversine_m(lat, lon, p["geo"]["lat"], p["geo"]["lon"]) < 150 and \
                        (not name or nz.name_similar(name, p["name"]["en"])):
                    return self.from_place(p, name)
            # The city the source names beats the nearest city centre ("Bass Pro Shops Round Rock" sits closer to Georgetown).
            c = self.city_for_name(raw.get("city", "")) or osm_filter.assign_city(lat, lon, self.cities)
            return Venue(name=name or c["en"], geo=GeoPoint(lat, lon), cityId=c["id"], areaId=c["areaId"],
                         address=self._address(raw, c))
        default_place = self.place_by_id.get(default.get("placeId", ""))
        if not name and addr and re.match(r"^\d", addr):
            if city is None and default_place:
                city = self.city_by_id.get(default_place["cityId"])
            return Venue(name=addr.split(",")[0].strip(), cityId=city["id"] if city else None,
                         areaId=city["areaId"] if city else None, address=self._address(raw, city) if city else None)
        if not name:
            if default_place:
                return self.from_place(default_place, default.get("name", ""))
            if default:
                # a default named after a known venue ("Elgin Public Library") gets its coordinates
                return self.from_venue_entry(self.venue_entry_for(default.get("name", ""), "", cfg["id"]) or default)
        if default_place and cfg.get("venueIsDefault"):
            return self.from_place(default_place)
        if city is None and default_place:
            city = self.city_by_id.get(default_place["cityId"])
            city_id = city["id"] if city else None
        return Venue(name=name or default.get("name") or cfg["name"], cityId=city_id,
                     areaId=city["areaId"] if city else None, address=self._address(raw, city) if city else None)

    @staticmethod
    def _address(raw: RawEvent, city: Optional[Dict[str, Any]]) -> Optional[Address]:
        if not city:
            return None
        addr = raw.get("venueAddress", "") or ""
        m = re.match(r"^\s*(\d+[^,]*?)\s*,", addr)
        line1 = m.group(1).strip() if m else None
        if not line1 and re.match(r"^\s*\d+\s+\S", addr):
            # "1102 Lohmans Crossing Rd. Lakeway TX 78734": drop the trailing "<city> TX <zip>"
            line1 = re.sub(r"\s+(" + re.escape(city["en"]) + r"\s+)?(TX|Texas)\b.*$", "", addr, flags=re.I).strip(" ,") or None
        zm = re.search(r"\b(7\d{4})\b", addr)
        return Address(city=city["en"], line1=line1, zip=zm.group(1) if zm else None)


# ------------------------------------------------------------------ events

def event_id(source_id: str, guid: str) -> str:
    return "evt-" + hashlib.sha1((source_id + "|" + guid).encode("utf-8")).hexdigest()[:12]


CANCELLED = re.compile(r"^\W*(cancell?ed|postponed|closed)\b|\b(library|libraries|branch|center|museum) (is |are |will be )?closed\b|"
                       r"\b(offices?|facilit(y|ies)) (is |are |will be )?closed\b|\bno events\b|\bclosure\b|\bclosed (for|on)\b", re.I)
STRONG_ADULT = re.compile(r"adults? only|\b(18|21)\s*\+|for adults\b", re.I)


def to_event(raw: RawEvent, cfg: Dict[str, Any], matcher: VenueMatcher, glossary: Dict[str, Any],
             featured_rx: List[re.Pattern]) -> Optional[Event]:
    title = nz.clean_title(raw.get("title", ""))
    url = (raw.get("url") or "").strip()
    if not title or not url.startswith("http") or CANCELLED.search(title):
        return None
    text = nz.drop_past_years(nz.tidy_text(raw.get("html", "") or ""), raw["start"].year)
    cats = raw.get("categories", []) or []
    age_text = raw.get("ageText", "") or ""
    if nz.is_non_outing(title):
        return None
    if raw.get("kidChecked"):
        if STRONG_ADULT.search(title):
            return None
    elif not nz.is_kid_relevant(title, text, cats, cfg.get("kid"), age_text):
        return None

    venue = matcher.match(raw, cfg)
    place = matcher.place_by_id.get(venue.placeId or "")
    ages = raw.get("ages")
    explicit = nz.parse_ages(title, keywords=False)
    if explicit:
        ages = {"minMonths": explicit[0], "maxMonths": explicit[1]}
    elif re.search(r"\bfamil(y|ies)\b|\ball ages\b", title, re.I):
        ages = dict(nz.ALL_AGES)  # family programs are for everyone, whatever audience tag the calendar uses
    elif ages is not None:
        # A specific title keyword ("Toddlertime", "Baby Storytime") narrows a broad audience tag.
        kw = nz.parse_ages(title)
        if kw and kw[0] is not None and kw[1] is not None and \
                ages.get("minMonths", 0) <= kw[0] and kw[1] <= ages.get("maxMonths", 216):
            ages = {"minMonths": kw[0], "maxMonths": kw[1]}
    else:
        parsed = nz.parse_ages(title + " " + age_text, keywords=False) or \
            nz.parse_ages(title + " " + age_text + " " + text[:300])
        if parsed:
            ages = {"minMonths": parsed[0], "maxMonths": parsed[1]}
        elif nz.mentions_all_ages(age_text + " " + text):
            ages = dict(nz.ALL_AGES)
    months = None if explicit else nz.stated_months(text)
    if months:
        ages = {"minMonths": months[0], "maxMonths": months[1]}
    elif not explicit and (not ages or ages == nz.ALL_AGES):
        rec = nz.recommended_ages(text)
        if rec:
            ages = {"minMonths": rec[0], "maxMonths": rec[1]}
    price = raw.get("price")
    if price is None:
        default_free = cfg.get("free")
        price = nz.parse_price(raw.get("cost", ""), title + ". " + text, default_free=default_free)
    if raw.get("isFree") is True:
        price = {"isFree": True}
    default_setting = raw.get("setting") or cfg.get("setting") or (place["setting"] if place and place["setting"] != "mixed" else None)
    setting = raw.get("setting") or nz.infer_setting(" ".join([title, text[:400]]), default_setting)
    registration = raw.get("registration") or nz.infer_registration(text)
    categories = raw.get("eventCategories") or nz.classify(title, text, cats)
    estimated = None
    if not ages or (ages.get("minMonths") is None and ages.get("maxMonths") is None):
        ages = nz.typical_event_ages(title, categories)
        estimated = True if ages else None
    start = raw["start"]
    end = raw.get("end")
    all_day = bool(raw.get("allDay"))
    if all_day:
        # Contract: multi-day all-day events end at 23:59:59 of their last day; single-day ones omit end.
        start = start.replace(hour=0, minute=0, second=0)
        if end is not None and end - start > dt.timedelta(days=1):
            end = (end - dt.timedelta(days=1)).replace(hour=23, minute=59, second=59)
        else:
            end = None
    if end is not None and end <= start:
        end = None
    zh = raw.get("zh") or nz.translate_title(title, glossary)
    summary = None
    if len(text) >= 20:  # shorter leftovers ("Registration") say nothing
        summary = LocalizedText(en=nz.summarize(text), zh=raw.get("zhSummary") or None)
    featured = bool(raw.get("featured")) or any(rx.search(title) for rx in featured_rx)
    recurring = raw.get("isRecurringProgram")
    if recurring is None:
        recurring = nz.looks_recurring(title, text)
    p = Price(isFree=bool(price.get("isFree")), minUSD=price.get("minUSD"), maxUSD=price.get("maxUSD"),
              text=LocalizedText(**price["text"]) if isinstance(price.get("text"), dict) else None)
    if p.isFree:
        p.minUSD = p.maxUSD = None
    return Event(
        id=event_id(cfg["id"], raw.get("guid") or url + start.isoformat()),
        sourceId=cfg["id"],
        title=LocalizedText(en=title, zh=zh or None),
        summary=summary,
        categories=categories,
        setting=setting if setting in ("indoor", "outdoor", "mixed") else "mixed",
        start=fmt(start),
        end=fmt(end) if end else None,
        allDay=all_day,
        venue=venue,
        price=p,
        ages=AgeRange(ages.get("minMonths"), ages.get("maxMonths")) if ages and (ages.get("minMonths") is not None or ages.get("maxMonths") is not None) else None,
        agesEstimated=estimated,
        registration=registration,
        url=url,
        isRecurringProgram=bool(recurring),
        featured=featured,
        tags=list(raw.get("tags", []) or []),
    )


def in_window(start_iso: str, now: dt.datetime, horizon_days: int = HORIZON_DAYS, end_iso: Optional[str] = None) -> bool:
    """Starts within the horizon and has not ended yet (12 h grace; multi-day events in progress stay)."""
    s = parse_iso(start_iso)
    last = parse_iso(end_iso) if end_iso else s
    return last >= now - PAST_GRACE and s <= now + dt.timedelta(days=horizon_days)


def _richness(e: Dict[str, Any]) -> int:
    return (len((e.get("summary") or {}).get("en", "")) // 40 + 3 * ("end" in e) + 3 * ("ages" in e) +
            2 * ("placeId" in e["venue"]) + 2 * ("zh" in e["title"]) + (e["sourceId"] != "recurring"))


def dedupe_events(events: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Same day, start within 30 min, title Jaccard ≥ 0.6, same venue (placeId / <300 m / name) → keep richer."""
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    removed = 0
    seen_ids = set()
    seen_urls = set()
    for e in sorted(events, key=lambda x: -_richness(x)):
        url_key = (e.get("url", ""), e["start"])
        if e["id"] in seen_ids or (url_key[0] and url_key in seen_urls):
            removed += 1
            continue
        day = e["start"][:10]
        dup = False
        for k in by_day.get(day, []):
            if abs((parse_iso(e["start"]) - parse_iso(k["start"])).total_seconds()) > 1800:
                continue
            if nz.jaccard(e["title"]["en"], k["title"]["en"]) < 0.6:
                continue
            ve, vk = e["venue"], k["venue"]
            same = (ve.get("placeId") and ve.get("placeId") == vk.get("placeId")) or \
                (" ".join(nz.norm_tokens(ve["name"])) == " ".join(nz.norm_tokens(vk["name"]))) or \
                ("geo" in ve and "geo" in vk and nz.haversine_m(ve["geo"]["lat"], ve["geo"]["lon"], vk["geo"]["lat"], vk["geo"]["lon"]) < 300)
            if same:
                dup = True
                break
        if dup:
            removed += 1
            continue
        seen_ids.add(e["id"])
        seen_urls.add(url_key)
        by_day.setdefault(day, []).append(e)
    kept = [e for lst in by_day.values() for e in lst]
    kept.sort(key=lambda x: (x["start"], x["title"]["en"]))
    return kept, removed


def _same_venue(a: Dict[str, Any], b: Dict[str, Any], metres: float = 500) -> bool:
    va, vb = a["venue"], b["venue"]
    if va.get("placeId") and va.get("placeId") == vb.get("placeId"):
        return True
    if nz.jaccard(va["name"], vb["name"]) >= 0.8:
        return True
    return "geo" in va and "geo" in vb and \
        nz.haversine_m(va["geo"]["lat"], va["geo"]["lon"], vb["geo"]["lat"], vb["geo"]["lon"]) < metres


def _minutes_apart(a: str, b: str) -> float:
    return abs((dt.datetime.fromisoformat(a) - dt.datetime.fromisoformat(b)).total_seconds()) / 60


def _same_show(a: str, b: str) -> bool:
    """One title contains the other's words ("Fortlandia" / "Fortlandia at the Wildflower Center")."""
    drop = {"the", "a", "an", "of", "at", "and", "in", "for", "on", "with", "to", "austin"}
    ta, tb = set(nz.norm_tokens(a)) - drop, set(nz.norm_tokens(b)) - drop
    return bool(ta and tb) and (ta <= tb or tb <= ta)


def merge_picks(events: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """A hand-checked pick and the organiser's own calendar often list the same show. The organiser's
    entries have exact times, the pick has the Chinese text, price and ages: keep the former, enriched."""
    drop = set()
    for p in events:
        if p["sourceId"] != "picks":
            continue
        first, last = p["start"][:10], (p.get("end") or p["start"])[:10]
        twins = [e for e in events if e["sourceId"] != "picks" and first <= e["start"][:10] <= last
                 and _same_show(p["title"]["en"], e["title"]["en"]) and _same_venue(p, e)
                 and (p["allDay"] or e["allDay"] or _minutes_apart(p["start"], e["start"]) <= 60)]
        if not twins:
            continue
        for e in twins:
            if p["title"].get("zh"):
                e["title"] = dict(p["title"])
            for key in ("summary", "price", "featured"):
                if p.get(key):
                    e[key] = json.loads(json.dumps(p[key]))
            if p.get("ages") and (not e.get("ages") or e.get("agesEstimated")):
                e["ages"] = dict(p["ages"])
                e.pop("agesEstimated", None)
                if p.get("agesEstimated"):
                    e["agesEstimated"] = True
        drop.add(p["id"])
    return [e for e in events if e["id"] not in drop], len(drop)


def annotate_events(events: List[Dict[str, Any]], address_geo: Dict[str, List[float]]) -> None:
    """Facts parents plan around, read from the listing's own words: days a run is closed, whether it only plays on some
    dates, whether anyone says how to get in. Also fills in coordinates for known street addresses."""
    for e in events:
        text = (e.get("summary") or {}).get("en", "")
        policy, stated = nz.registration_policy(e.get("registration", "none"), text)
        e["registration"] = policy
        e.pop("registrationUnstated", None)
        if not stated:
            e["registrationUnstated"] = True
        for k in ("closedDates", "selectDates", "dailyHours", "dayParts"):
            e.pop(k, None)
        first, last = e["start"][:10], (e.get("end") or e["start"])[:10]
        if e["allDay"] and last > first:
            closed = nz.closed_dates(text, dt.date.fromisoformat(first), dt.date.fromisoformat(last))
            if closed:
                e["closedDates"] = closed
            hours, parts = nz.daily_hours(text)
            if hours:
                e["dailyHours"] = hours
            if parts:
                e["dayParts"] = parts
            if nz.on_select_dates(text) or "performance" in e.get("categories", []):
                e["selectDates"] = True
        if e["sourceId"] == "long-center" and (e.get("end") or "")[11:16] == "23:59":
            del e["end"]  # the calendar's placeholder, not when the show ends
        v = e["venue"]
        a = v.get("address") or {}
        if not v.get("geo") and not v.get("placeId") and a.get("line1"):
            g = address_geo.get((a["line1"] + ", " + a["city"]).lower())
            if g:
                v["geo"] = {"lat": g[0], "lon": g[1]}


def apply_translations(events: List[Dict[str, Any]], prev: Optional[Dict[str, Any]], env: Dict[str, str],
                       report: BuildReport) -> None:
    cache: Dict[str, str] = {}
    if prev:
        for e in prev.get("events", []):
            if e["title"].get("zh") and not nz.has_transliteration(e["title"]["zh"]):
                cache[e["title"]["en"]] = e["title"]["zh"]
            s = e.get("summary") or {}
            if s.get("zh") and not nz.has_transliteration(s["zh"]):
                cache[s["en"]] = s["zh"]
    for e in events:
        if "zh" not in e["title"] and e["title"]["en"] in cache:
            e["title"]["zh"] = cache[e["title"]["en"]]
        s = e.get("summary")
        if s and "zh" not in s and s["en"] in cache:
            s["zh"] = cache[s["en"]]
    client = client_from_env(env)
    if client is None:
        return
    todo = [e for e in events if "zh" not in e["title"] or (e.get("summary") and "zh" not in e["summary"])]
    done = 0
    try:
        for i in range(0, len(todo), 50):
            batch = todo[i:i + 50]
            items = [{"i": n, "title": e["title"]["en"], "summary": (e.get("summary") or {}).get("en", "")} for n, e in enumerate(batch)]
            res = translate_batch(client, items)
            for n, e in enumerate(batch):
                t = res.get(n)
                if not t:
                    continue
                if t["title"] and "zh" not in e["title"]:
                    e["title"]["zh"] = t["title"]
                if t["summary"] and e.get("summary") and "zh" not in e["summary"]:
                    e["summary"]["zh"] = t["summary"]
                done += 1
    except LLMBudgetExceeded as ex:
        report.notes.append(str(ex))
    except Exception as ex:  # translation is best-effort
        report.notes.append(f"LLM translation stopped: {ex}")
    report.notes.append(f"LLM translated {done} events in {client.requests} request(s)")


# ------------------------------------------------------------------ main build

def run_event_source(cfg: Dict[str, Any], ctx: SourceContext) -> List[RawEvent]:
    mod = importlib.import_module(f".sources.{SOURCE_MODULES[cfg['type']]}", __package__)
    return mod.fetch(cfg, ctx)


def build_region(region_id: str, out_dir: str, previous_url: Optional[str] = None, offline: bool = False,
                 only: Optional[str] = None, fixtures: Optional[str] = None, now: Optional[dt.datetime] = None,
                 data_dir: str = DATA_DIR, cache_dir: str = CACHE_DIR, env: Optional[Dict[str, str]] = None,
                 refresh_osm: bool = False, verbose: bool = True, allow_regression: bool = False) -> BuildReport:
    env = dict(os.environ) if env is None else env
    now = now or now_local()
    today = now.date().isoformat()
    generated = fmt(now)
    report = BuildReport()
    log = print if verbose else (lambda *a, **k: None)

    data = load_region_data(region_id, data_dir)
    region = data["region"]
    prev = load_previous(previous_url)
    prev_events_by_source: Dict[str, List[Dict[str, Any]]] = {}
    prev_status: Dict[str, Dict[str, Any]] = {}
    prev_places_by_id: Dict[str, Dict[str, Any]] = {}
    if prev:
        for e in prev.get("events", []):
            e = reclean_previous(e)
            if e:
                prev_events_by_source.setdefault(e["sourceId"], []).append(e)
        prev_status = {s["id"]: s for s in prev.get("sources", [])}
        prev_places_by_id = {p["id"]: p for p in prev.get("places", [])}

    fetcher = Fetcher(fixture_dir=fixtures, no_network=offline)
    ctx = SourceContext(fetcher=fetcher, now=now, horizon_days=HORIZON_DAYS, env=env, data_dir=data["dir"])
    statuses: List[SourceStatus] = []

    # ---- places
    curated = data["places"]
    osm_places: List[Dict[str, Any]] = []
    for cfg in [s for s in data["sources"] if s.get("kind") == "places" and s.get("enabled", True)]:
        st = SourceStatus(id=cfg["id"], name=cfg["name"], ok=False, eventCount=0, fetchedAt=generated,
                          usedFallback=False, kind="places")
        prev_osm = [p for p in prev_places_by_id.values() if p.get("sourceId") == cfg["id"]]
        ps = prev_status.get(cfg["id"], {})
        fresh_enough = False
        if prev_osm and ps.get("ok") and not refresh_osm and not offline and not fixtures:
            try:
                age = now - parse_iso(ps["fetchedAt"])
                fresh_enough = age < dt.timedelta(days=cfg.get("refreshDays", 3))
            except (KeyError, ValueError):
                pass
        try:
            if only and only != cfg["id"] and prev_osm:
                raise SourceDisabled("skipped (--only)")
            if fresh_enough:
                osm_places = [p for p in prev_osm]
                st.ok, st.fetchedAt = True, ps["fetchedAt"]
                report.notes.append(f"{cfg['id']}: reused previous bundle (fetched {ps['fetchedAt']}, refresh every {cfg.get('refreshDays', 3)} d)")
            else:
                bootstrap = None
                if not prev_osm and not refresh_osm and not offline and not fixtures \
                        and not os.path.exists(osm_overpass.cache_path(cache_dir, region_id)):
                    bootstrap = osm_overpass.restore_snapshot(data["dir"], cache_dir, region_id)
                if bootstrap is not None:
                    # First run: start from the committed snapshot instead of waiting on a busy Overpass.
                    snap_ctx = SourceContext(fetcher=Fetcher(no_network=True), now=now, data_dir=data["dir"])
                    osm_places, report.osm_stats = osm_overpass.fetch_places(cfg, snap_ctx, region, region_id, cache_dir, today)
                    st.fetchedAt = fmt(parse_iso(bootstrap)) if bootstrap else generated
                    report.notes.append(f"{cfg['id']}: first run, used committed snapshot ({bootstrap})")
                else:
                    osm_places, report.osm_stats = osm_overpass.fetch_places(cfg, ctx, region, region_id, cache_dir, today)
                st.ok = True
        except Exception as ex:
            st.error = _short(ex)
            cache_file = osm_overpass.cache_path(cache_dir, region_id)
            recovered = False
            if not fetcher.offline and os.path.exists(cache_file):
                # Overpass down: re-process the last raw response with the current rules.
                try:
                    offline_ctx = SourceContext(fetcher=Fetcher(no_network=True), now=now, data_dir=data["dir"])
                    osm_places, report.osm_stats = osm_overpass.fetch_places(cfg, offline_ctx, region, region_id, cache_dir, today)
                    st.usedFallback = recovered = True
                    st.fetchedAt = fmt(dt.datetime.fromtimestamp(os.path.getmtime(cache_file)).astimezone())
                    report.notes.append(f"{cfg['id']}: Overpass failed, used local cache {cache_file}")
                except Exception as cache_ex:
                    report.notes.append(f"{cfg['id']}: local OSM cache unusable ({_short(cache_ex)})")
            if not recovered and prev_osm:
                osm_places = prev_osm
                st.usedFallback = True
                st.fetchedAt = ps.get("fetchedAt", generated)
        st.eventCount = len(osm_places)
        statuses.append(st)

    # Also when the previous bundle's places are reused, so a rule change applies at once.
    osm_places = [p for p in osm_places if not osm_filter.unsuitable_name(p["name"]["en"])]
    osm_filter.mark_indoor(osm_places)
    if data["pard"] and osm_places:
        enrich_austin(osm_places, data["pard"], report.osm_stats)
        osm_places = osm_filter.dedupe_places(osm_places, report.osm_stats)
    official: List[Dict[str, Any]] = []
    if data["cityParks"]:
        official = city_parks.load_places(data["cityParks"], region, today)
        official, dropped_official = merge_curated([json.loads(json.dumps(p)) for p in curated], official)
        official = official[len(curated):]
        by_city: Dict[str, int] = {}
        for p in official:
            by_city[p["sourceId"]] = by_city.get(p["sourceId"], 0) + 1
        for sid, n in sorted(by_city.items()):
            statuses.append(SourceStatus(id=sid, name=f"{sid.replace('-parks', '').replace('-', ' ').title()} park directory",
                                         ok=True, eventCount=n, fetchedAt=fmt(parse_iso(data["cityParks"]["fetchedAt"] + "T00:00:00")),
                                         usedFallback=False, kind="places"))
        report.notes.append(f"official city parks: {len(official)} (duplicates of curated dropped: {dropped_official})")
    places, dropped = merge_curated([json.loads(json.dumps(p)) for p in curated] + official, osm_places)
    report.notes.append(f"curated places: {len(curated)}; OSM duplicates of curated dropped: {dropped}")
    places = finalize_places(places, prev_places_by_id, data["featured"].get("places", []), today, data["photos"])
    report.place_count = len(places)

    # ---- events
    ctx.places = places
    matcher = VenueMatcher(region, data["venues"], places)
    featured_rx = [re.compile(p, re.I) for p in data["featured"].get("eventTitlePatterns", [])]
    all_events: List[Dict[str, Any]] = []
    for cfg in [s for s in data["sources"] if s.get("kind", "events") == "events"]:
        if not cfg.get("enabled", True):
            continue
        st = SourceStatus(id=cfg["id"], name=cfg["name"], ok=False, eventCount=0, fetchedAt=generated,
                          usedFallback=False, kind="events")
        events: List[Dict[str, Any]] = []
        if only and only != cfg["id"]:
            prev_list = prev_events_by_source.get(cfg["id"])
            if prev_list is None:
                continue
            events = _fallback_events(prev_list, now, matcher)
            st.ok = bool(prev_status.get(cfg["id"], {}).get("ok"))
            st.fetchedAt = prev_status.get(cfg["id"], {}).get("fetchedAt", generated)
        else:
            try:
                raws = run_event_source(cfg, ctx)
                skipped = 0
                for raw in raws:
                    try:
                        ev = to_event(raw, cfg, matcher, data["glossary"], featured_rx)
                    except Exception:
                        skipped += 1
                        continue
                    if ev is None:
                        continue
                    d = ev.to_json()
                    if in_window(d["start"], now, end_iso=d.get("end")):
                        events.append(d)
                st.ok = True
                if not events and raws and cfg.get("expectEvents"):
                    st.error = "no kid events in window"
                log(f"  {cfg['id']:<28} raw={len(raws):<4} kept={len(events):<4}" + (f" skipped={skipped}" if skipped else ""))
            except SourceDisabled as ex:
                st.error = str(ex)
                log(f"  {cfg['id']:<28} {ex}")
            except Exception as ex:
                st.error = _short(ex)
                log(f"  {cfg['id']:<28} FAILED: {st.error}")
                if verbose and env.get("KIDDOSCOUT_DEBUG"):
                    traceback.print_exc()
                prev_list = prev_events_by_source.get(cfg["id"])
                if prev_list is not None:
                    events = _fallback_events(prev_list, now, matcher)
                    st.usedFallback = True
                    st.fetchedAt = prev_status.get(cfg["id"], {}).get("fetchedAt", generated)
        st.eventCount = len(events)
        statuses.append(st)
        all_events.extend(events)

    events, removed = dedupe_events(all_events)
    events, merged = merge_picks(events)
    annotate_events(events, data["address_geo"])
    removed += merged
    picks_cfg = next((c for c in data["sources"] if c.get("id") == "picks" and c.get("enabled", True)), None)
    if picks_cfg:
        soon = [e for e in events if e["sourceId"] == "picks" and parse_iso(e["start"]) <= now + dt.timedelta(days=14)]
        if len(soon) < 5:
            msg = f"WARNING: only {len(soon)} KiddoScout Picks in the next 14 days — search for new events and update picks.json"
            report.notes.append(msg)
            log(msg)
    per_source: Dict[str, int] = {}
    for e in events:
        per_source[e["sourceId"]] = per_source.get(e["sourceId"], 0) + 1
    for st in statuses:
        if st.kind == "events":
            st.eventCount = per_source.get(st.id, 0)
    report.notes.append(f"cross-source duplicates removed: {removed}")
    apply_translations(events, prev, env, report)

    # ---- weather
    forecast = []
    if region.get("weather", True):
        st = SourceStatus(id="nws", name="National Weather Service", ok=False, eventCount=0, fetchedAt=generated,
                          usedFallback=False, kind="weather")
        try:
            home = region["defaultHome"]
            forecast = [f.to_json() for f in fetch_forecast(home["lat"], home["lon"], fetcher,
                                                            {"points": "nws-points.json", "forecast": "nws-forecast.json"})]
            st.ok = True
            st.eventCount = len(forecast)
        except Exception as ex:
            st.error = _short(ex)
            if prev and prev.get("forecast"):
                forecast = [f for f in prev["forecast"] if f["date"] >= today]
                st.usedFallback = bool(forecast)
                st.eventCount = len(forecast)
        statuses.append(st)

    bundle: Dict[str, Any] = {
        "schemaVersion": 1,
        "regionId": region_id,
        "generatedAt": generated,
        "region": public_region(region),
        "places": places,
        "events": events,
        "sources": [s.to_json() for s in statuses],
        "attributions": [OSM_ATTRIBUTION, NWS_ATTRIBUTION] + data["featured"].get("attributions", []),
    }
    if forecast:
        bundle["forecast"] = forecast

    report.city_mismatches = city_mismatches(bundle, region)
    errors = check_bundle(bundle)
    if not errors and not allow_regression and not offline:
        reg = regression_errors(bundle, prev, only)
        if reg:
            report.errors = reg
            raise BuildError("regression gate (use --allow-regression to override):\n  " + "\n  ".join(reg))
    if errors:
        report.errors = errors
        raise BuildError("bundle failed validation:\n  " + "\n  ".join(errors[:50]) +
                         (f"\n  … {len(errors) - 50} more" if len(errors) > 50 else ""))

    out_v1 = os.path.join(out_dir, "v1")
    os.makedirs(out_v1, exist_ok=True)
    out_path = os.path.join(out_v1, f"{region_id}.json")
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(bundle, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, out_path)
    with open(os.path.join(out_v1, "regions.json"), "w", encoding="utf-8") as f:
        json.dump({"schemaVersion": 1, "regions": [{"id": region_id, "name": region["name"], "url": f"{region_id}.json",
                                                    "generatedAt": generated}]}, f, ensure_ascii=False, indent=1)
    index = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index):
        shutil.copy(index, os.path.join(out_dir, "index.html"))
        os.makedirs(os.path.join(out_v1, "photos"), exist_ok=True)
        for ph in data["photos"].values():
            shutil.copy(os.path.join(STATIC_DIR, "photos", ph["file"]), os.path.join(out_v1, "photos", ph["file"]))
        with open(os.path.join(out_dir, ".nojekyll"), "w") as f:
            f.write("")

    cc_city: Dict[str, Dict[str, int]] = {c["id"]: {"places": 0, "curated": 0, "events": 0, "events7": 0}
                                           for a in region["areas"] for c in a["cities"]}
    for p in places:
        row = cc_city.setdefault(p["cityId"], {"places": 0, "curated": 0, "events": 0, "events7": 0})
        row["places"] += 1
        row["curated"] += p.get("sourceId") not in ("osm",)
    for e in events:
        cid = e["venue"].get("cityId")
        if cid in cc_city:
            cc_city[cid]["events"] += 1
            cc_city[cid]["events7"] += parse_iso(e["start"]) <= now + dt.timedelta(days=7)
    report.city_counts = cc_city
    report.out_path = out_path
    report.sources = bundle["sources"]
    report.event_count = len(events)
    week_end = now + dt.timedelta(days=7)
    report.events_next7 = sum(1 for e in events if parse_iso(e["start"]) <= week_end)
    cc: Dict[str, int] = {}
    for p in places:
        for c in p["categories"]:
            cc[c] = cc.get(c, 0) + 1
    report.category_counts = cc
    return report


def reclean_previous(e: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Entries kept from the last bundle may predate today's text rules: apply those again.
    None when the entry is a notice that is no longer listed."""
    title = e["title"]["en"]
    if CANCELLED.search(title) or nz.is_non_outing(title):
        return None
    old = (e.get("summary") or {}).get("en")
    if not old:
        return e
    new = nz.drop_past_years(nz.tidy_text(old), int(e["start"][:4])).strip(" \n…")
    if new == old.strip(" \n…"):
        return e
    e = dict(e)
    if len(new) < 20:
        e.pop("summary")
    else:
        e["summary"] = {"en": new + ("…" if old.rstrip().endswith("…") else "")}
    return e


def _fallback_events(prev_list: List[Dict[str, Any]], now: dt.datetime, matcher: VenueMatcher) -> List[Dict[str, Any]]:
    out = []
    for e in prev_list:
        if not in_window(e["start"], now, end_iso=e.get("end")):
            continue
        e = json.loads(json.dumps(e))
        v = e.get("venue", {})
        if v.get("placeId") and v["placeId"] not in matcher.place_by_id:
            del v["placeId"]
        if v.get("cityId") and v["cityId"] not in matcher.city_by_id:
            v.pop("cityId", None)
            v.pop("areaId", None)
        out.append(e)
    return out


def _short(ex: BaseException) -> str:
    s = f"{type(ex).__name__}: {ex}" if not isinstance(ex, (SourceDisabled,)) else str(ex)
    s = re.sub(r"\s+", " ", s)
    return s[:300]
