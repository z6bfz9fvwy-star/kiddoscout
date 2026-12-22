"""OpenStreetMap → KiddoScout places: categorisation, quality filtering and merging.

Pure functions; ``process(elements, region, today)`` is the entry point used by the
``osm_overpass`` source. See PLAN §5.1 for the rules implemented here.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .normalize import haversine_m, name_similar, norm_tokens

LatLon = Tuple[float, float]

BIG_PARK_M2 = 40000.0
MIN_PARK_M2 = 20000.0  # named parks with no playground/splash pad must be at least this big
DUP_DISTANCE_M = 80.0
NEAR_PARK_M = 60.0  # unnamed playground this close to a named park's outline belongs to it

# Names / operators that mark private, residential, school, church or commercial-chain spaces.
_EXCLUDE_NAME = re.compile(
    r"\b(apartments?|apts|hoa|homeowners?|home owners|condo(minium)?s?|townhomes?|town homes|residences|"
    r"village at|villas|senior living|retirement|assisted living|daycare|day care|child ?care|learning cent(er|re)|"
    r"montessori|academy|kindercare|primrose|goddard|preschool|elementary|middle school|high school|\bisd\b|"
    r"school|church|baptist|methodist|lutheran|catholic|presbyterian|episcopal|parish|chapel|fellowship|ministr(y|ies)|"
    r"country club|golf club|athletic club|swim club|hotel|motel|inn\b|resort|mcdonald'?s|chick-fil-a|chuck e|"
    r"rv park|mobile home|trailer park|cemetery|university|college|seminary|law library|little free library|"
    r"medical|hospital|clinic|jail|correctional|amenity cent(er|re)|clubhouse|leasing|"
    r"(at|of) the (preserve|park|lakes?|reserve)$|\bprivate\b|residents? only)", re.I)
# Not for children, whatever the map calls it: Hippie Hollow is a clothing-optional, 18+ park.
_ADULT_NAME = re.compile(r"\b(hippie hollow|nudist|naturist|clothing[- ]optional|adults? only|gentlemen'?s club|casino|brewery|saloon|"
                         r"tavern|shooting range|gun range)\b", re.I)
# Second map entry of a place listed under another name.
_KNOWN_DUPLICATE = re.compile(r"^laguna gloria art museum$", re.I)


def unsuitable_name(name: str) -> bool:
    return bool(_ADULT_NAME.search(name) or _KNOWN_DUPLICATE.match(name))


_EXCLUDE_OPERATOR = re.compile(r"\b(isd|school|elementary|hoa|homeowners?|association|apartments?|church|"
                               r"management|property|properties|llc|inc\.?|university|college)\b", re.I)
_PUBLIC_OPERATOR = re.compile(r"\b(city|county|parks?|recreation|pard|state|national|municipal|public|ymca|lcra|"
                              r"district|travis|williamson|hays)\b", re.I)
_ACADEMIC_LIBRARY = re.compile(r"universit|college|collection|archive|deposit|life science|tiny|library box|perry-casta|"
                               r"alkek|stitt|harrison library|munday|law library|eugene clark|history center|high ?school|isd", re.I)
_EQUIPMENT = {"swing", "slide", "climbingframe", "sandpit", "seesaw", "springy", "roundabout", "playhouse",
              "structure", "balancebeam", "basketswing", "zipwire", "climbing_wall", "trampoline", "horizontal_bar",
              "activitypanel", "bench", "map", "funnel_ball", "tunnel_tube", "spinner", "spinning_disk", "rope_traverse"}

FEATURE_EN = {"playground": "a playground", "splashPad": "a splash pad", "pool": "a pool", "trail": "trails",
              "garden": "gardens"}
FEATURE_ZH = {"playground": "游乐场", "splashPad": "戏水区", "pool": "泳池", "trail": "步道", "garden": "花园"}
CATEGORY_EN = {
    "playground": "Playground", "splashPad": "Splash pad", "pool": "Public pool", "waterPark": "Water park",
    "park": "Park", "nature": "Nature preserve", "garden": "Garden", "farm": "Farm", "zoo": "Zoo",
    "aquarium": "Aquarium", "museum": "Museum", "library": "Library", "indoorPlay": "Indoor play space",
    "attraction": "Attraction", "sports": "Mini golf", "trail": "Trail",
}
CATEGORY_ZH = {
    "playground": "游乐场", "splashPad": "戏水区", "pool": "公共泳池", "waterPark": "水上乐园", "park": "公园",
    "nature": "自然保护区", "garden": "花园", "farm": "农场", "zoo": "动物园", "aquarium": "水族馆",
    "museum": "博物馆", "library": "图书馆", "indoorPlay": "室内游乐场", "attraction": "景点", "sports": "迷你高尔夫",
    "trail": "步道",
}
INDOOR = {"library", "museum", "aquarium", "indoorPlay"}
# Mapped as an attraction, pool or playground, but the name says it is under a roof.
INDOOR_NAMES = re.compile(r"\bindoor\b|\burban air\b|\bplay gym\b|\btrampoline\b", re.I)


def mark_indoor(places: List[Dict[str, Any]]) -> None:
    for p in places:
        if INDOOR_NAMES.search(p["name"]["en"]):
            p["setting"], p["rainyDayOK"] = "indoor", True



# ------------------------------------------------------------------ tags → category

def categorize(tags: Dict[str, str]) -> Optional[str]:
    leisure, amenity, tourism = tags.get("leisure", ""), tags.get("amenity", ""), tags.get("tourism", "")
    name = tags.get("name", "")
    if leisure == "splash_pad" or tags.get("playground") == "splash_pad":
        return "splashPad"
    if leisure == "playground":
        return "playground"
    if leisure == "water_park":
        if tags.get("fee") == "no" or re.search(r"splash|spray", name, re.I):
            return "splashPad"
        return "waterPark"
    if leisure == "park":
        return "park"
    if leisure == "nature_reserve":
        return "nature"
    if amenity == "library":
        return "library"
    if tourism in ("museum", "zoo", "aquarium"):
        return tourism
    if tourism == "theme_park":
        return "attraction"
    if leisure in ("indoor_play", "trampoline_park"):
        return "indoorPlay"
    if leisure == "swimming_pool":
        return "pool"
    if leisure == "garden":
        return "garden"
    if leisure == "miniature_golf":
        return "sports"
    if tourism == "attraction":
        if re.search(r"farm|petting|ranch", name, re.I):
            return "farm"
        return "attraction"
    return None


def exclusion_reason(tags: Dict[str, str], category: str) -> Optional[str]:
    access = tags.get("access", "")
    if access in ("private", "no", "customers"):
        return "access=" + access
    if access == "permissive" and category in ("playground", "splashPad", "pool"):
        return "access=permissive"
    if any(k.startswith(("disused:", "abandoned:", "was:", "demolished:")) for k in tags) or \
            tags.get("disused") == "yes" or tags.get("abandoned") == "yes":
        return "disused"
    if category == "playground" and tags.get("playground") in _EQUIPMENT and tags.get("leisure") != "playground":
        return "equipment"
    name = tags.get("name", "")
    min_age = re.match(r"\d+", tags.get("min_age", ""))
    if _ADULT_NAME.search(name) or tags.get("nudism") in ("yes", "designated", "permissive", "obligatory", "customary") or \
            (min_age and int(min_age.group()) >= 16):
        return "adults"
    if _KNOWN_DUPLICATE.match(name):
        return "known duplicate"
    # Austin "School Park"s are public PARD parks next to schools.
    if name and _EXCLUDE_NAME.search(re.sub(r"\bschool park\b", "park", name, flags=re.I)):
        return "name"
    operator = tags.get("operator", "")
    if operator and _EXCLUDE_OPERATOR.search(operator) and not _PUBLIC_OPERATOR.search(operator):
        return "operator"
    if category == "library" and _ACADEMIC_LIBRARY.search(name + " " + operator):
        return "academic library"
    if category == "pool":
        if not name:
            return "unnamed pool"
        if not _PUBLIC_OPERATOR.search(operator) and re.search(
                r"\b(club|swim team|community pool|amenit(y|ies)|residents?)\b", name, re.I):
            return "pool club"
    if category == "park" and re.search(r"\bamenit(y|ies)\b|community pool", name, re.I) and not _PUBLIC_OPERATOR.search(operator):
        return "amenity center"
    if category in ("park", "nature", "garden") and not name:
        return "unnamed"
    if category == "garden" and not (tags.get("garden:type") == "botanical" or tags.get("website") or tags.get("contact:website")):
        return "minor garden"
    if category in ("library", "museum", "zoo", "aquarium", "indoorPlay", "attraction", "farm", "waterPark", "sports") and not name:
        return "unnamed"
    if tags.get("school") or tags.get("amenity") in ("school", "kindergarten", "childcare"):
        return "school"
    return None


# ------------------------------------------------------------------ geometry

def ring_area_m2(ring: Sequence[LatLon]) -> float:
    if len(ring) < 3:
        return 0.0
    lat0 = math.radians(sum(p[0] for p in ring) / len(ring))
    k = 111320.0
    pts = [(p[1] * k * math.cos(lat0), p[0] * 110540.0) for p in ring]
    s = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def point_in_ring(lat: float, lon: float, ring: Sequence[LatLon]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        yi, xi = ring[i]
        yj, xj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _geom(g: Iterable[Dict[str, float]]) -> List[LatLon]:
    return [(p["lat"], p["lon"]) for p in g if p]


def assemble_rings(ways: List[List[LatLon]]) -> List[List[LatLon]]:
    """Join open way segments into closed rings by matching endpoints."""
    rings: List[List[LatLon]] = []
    pending = [w[:] for w in ways if len(w) >= 2]
    while pending:
        cur = pending.pop(0)
        changed = True
        while cur[0] != cur[-1] and changed:
            changed = False
            for i, w in enumerate(pending):
                if w[0] == cur[-1]:
                    cur += w[1:]
                elif w[-1] == cur[-1]:
                    cur += list(reversed(w))[1:]
                elif w[-1] == cur[0]:
                    cur = w[:-1] + cur
                elif w[0] == cur[0]:
                    cur = list(reversed(w))[:-1] + cur
                else:
                    continue
                pending.pop(i)
                changed = True
                break
        if len(cur) >= 4:
            rings.append(cur)
    return rings


def element_rings(el: Dict[str, Any]) -> List[List[LatLon]]:
    if el["type"] == "way" and el.get("geometry"):
        ring = _geom(el["geometry"])
        return [ring] if len(ring) >= 4 else []
    if el["type"] == "relation":
        outers = [_geom(m.get("geometry") or []) for m in el.get("members", [])
                  if m.get("type") == "way" and m.get("role", "outer") in ("outer", "")]
        return assemble_rings(outers)
    return []


def centroid(rings: List[List[LatLon]]) -> Optional[LatLon]:
    pts = [p for r in rings for p in r]
    if not pts:
        return None
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


class AreaIndex:
    """Grid index of polygons for fast point-in-polygon lookups."""

    CELL = 0.02

    def __init__(self) -> None:
        self.items: List[Tuple[Dict[str, Any], List[List[LatLon]], float]] = []
        self.grid: Dict[Tuple[int, int], List[int]] = {}

    def add(self, el: Dict[str, Any], rings: List[List[LatLon]]) -> None:
        if not rings:
            return
        area = sum(ring_area_m2(r) for r in rings)
        idx = len(self.items)
        self.items.append((el, rings, area))
        lats = [p[0] for r in rings for p in r]
        lons = [p[1] for r in rings for p in r]
        for gx in range(math.floor(min(lats) / self.CELL), math.floor(max(lats) / self.CELL) + 1):
            for gy in range(math.floor(min(lons) / self.CELL), math.floor(max(lons) / self.CELL) + 1):
                self.grid.setdefault((gx, gy), []).append(idx)

    def containing(self, lat: float, lon: float) -> List[Tuple[Dict[str, Any], float]]:
        key = (math.floor(lat / self.CELL), math.floor(lon / self.CELL))
        hits = []
        for idx in self.grid.get(key, []):
            el, rings, area = self.items[idx]
            if any(point_in_ring(lat, lon, r) for r in rings):
                hits.append((el, area))
        hits.sort(key=lambda x: x[1])  # smallest (most specific) first
        return hits

    def nearby(self, lat: float, lon: float, max_m: float) -> List[Tuple[Dict[str, Any], float]]:
        """Polygons with a boundary vertex within ``max_m`` metres (playgrounds mapped just outside
        a park outline still belong to that park)."""
        key = (math.floor(lat / self.CELL), math.floor(lon / self.CELL))
        best: Dict[int, float] = {}
        for gx in (key[0] - 1, key[0], key[0] + 1):
            for gy in (key[1] - 1, key[1], key[1] + 1):
                for idx in self.grid.get((gx, gy), []):
                    if idx in best:
                        continue
                    _, rings, _ = self.items[idx]
                    best[idx] = min(haversine_m(lat, lon, a, b) for r in rings for a, b in r)
        hits = [(self.items[i][0], self.items[i][2]) for i, d in sorted(best.items(), key=lambda kv: kv[1]) if d <= max_m]
        return hits


# ------------------------------------------------------------------ tags → fields

def amenities_from_tags(tags: Dict[str, str]) -> Dict[str, bool]:
    a: Dict[str, bool] = {}
    if tags.get("wheelchair") in ("yes", "designated"):
        a["wheelchairAccessible"] = True
    elif tags.get("wheelchair") == "no":
        a["wheelchairAccessible"] = False
    if tags.get("toilets") == "yes":
        a["restrooms"] = True
    elif tags.get("toilets") == "no":
        a["restrooms"] = False
    if tags.get("changing_table") == "yes":
        a["changingTable"] = True
    if tags.get("covered") == "yes" or tags.get("shade") == "yes":
        a["shade"] = True
    if tags.get("barrier") == "fence" or tags.get("fenced") == "yes" or tags.get("fence") == "yes":
        a["fencedPlayArea"] = True
    if tags.get("drinking_water") == "yes":
        pass
    return a


def quality(tags: Dict[str, str], in_big_park: bool, extra_features: int = 0) -> int:
    q = 30
    if tags.get("name"):
        q += 10
    if tags.get("website") or tags.get("contact:website"):
        q += 15
    if tags.get("opening_hours"):
        q += 10
    if in_big_park:
        q += 10
    facility_keys = ["wheelchair", "surface", "shade", "covered", "toilets", "changing_table", "fenced", "barrier",
                     "lit", "playground:theme", "min_age", "max_age"]
    q += min(15, 3 * sum(1 for k in facility_keys if k in tags))
    q += min(10, 5 * extra_features)
    return max(0, min(90, q))


_DAY = {"Mo": 1, "Tu": 2, "We": 3, "Th": 4, "Fr": 5, "Sa": 6, "Su": 7}


def _hhmm(s: str) -> Optional[str]:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s.strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h == 24 and mi == 0:
        return "23:59"
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


def parse_opening_hours(s: str) -> Optional[List[Dict[str, Any]]]:
    """Parse simple OSM opening_hours (e.g. ``Mo-Fr 09:00-17:00; Sa 10:00-17:00``). None if unsure."""
    if not s:
        return None
    s = s.strip()
    if s == "24/7":
        return [{"weekday": d, "open": "00:00", "close": "23:59"} for d in range(1, 8)]
    week: Dict[int, Tuple[str, str]] = {}
    for rule in [r.strip() for r in s.split(";") if r.strip()]:
        m = re.fullmatch(r"((?:Mo|Tu|We|Th|Fr|Sa|Su)(?:\s*-\s*(?:Mo|Tu|We|Th|Fr|Sa|Su))?(?:\s*,\s*(?:Mo|Tu|We|Th|Fr|Sa|Su)(?:\s*-\s*(?:Mo|Tu|We|Th|Fr|Sa|Su))?)*)?\s*(.*)", rule)
        if not m:
            return None
        days_part, time_part = m.group(1), m.group(2).strip()
        days: List[int] = []
        for chunk in (days_part or "Mo-Su").split(","):
            chunk = chunk.strip()
            if "-" in chunk:
                a, b = [x.strip() for x in chunk.split("-")]
                da, db = _DAY[a], _DAY[b]
                rng = list(range(da, db + 1)) if da <= db else list(range(da, 8)) + list(range(1, db + 1))
                days.extend(rng)
            else:
                days.append(_DAY[chunk])
        if time_part in ("off", "closed"):
            for d in days:
                week.pop(d, None)
            continue
        tm = re.fullmatch(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", time_part)
        if not tm:
            return None
        o, c = _hhmm(tm.group(1)), _hhmm(tm.group(2))
        if not o or not c or c <= o:
            return None
        for d in days:
            week[d] = (o, c)
    if not week:
        return None
    return [{"weekday": d, "open": week[d][0], "close": week[d][1]} for d in sorted(week)]


# ------------------------------------------------------------------ region helpers

def city_lookup(region: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for area in region["areas"]:
        for c in area["cities"]:
            out.append({"id": c["id"], "areaId": area["id"], "en": c["name"]["en"], "zh": c["name"]["en"],  # place/city names stay English (user request)
                        "lat": c["center"]["lat"], "lon": c["center"]["lon"], "radiusMiles": c.get("radiusMiles", 6),
                        "aliases": [a.lower() for a in c.get("aliases", [])],
                        "postalCities": [a.lower() for a in c.get("postalCities", [])]})
    return out


def city_by_name(name: str, cities: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Region city whose name or alias (nearby community / postal name) equals ``name``."""
    n = (name or "").strip().lower()
    if not n:
        return None
    for c in cities:
        if c["en"].lower() == n:
            return c
    for c in cities:
        if n in c["aliases"]:
            return c
    return None


def assign_city(lat: float, lon: float, cities: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Best city by geometry; never None (used for event venues). See ``resolve_city`` for places."""
    return within_radius(lat, lon, cities) or min(
        cities, key=lambda c: haversine_m(lat, lon, c["lat"], c["lon"]))


def within_radius(lat: float, lon: float, cities: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    # Among the cities whose radius contains the point, the one where it is relatively most central
    # wins (so Wells Branch keeps its points despite Austin's large radius).
    best, best_score = None, float("inf")
    for c in cities:
        d = haversine_m(lat, lon, c["lat"], c["lon"]) / 1609.34
        radius = c.get("radiusMiles", 6)
        if d <= radius and d / radius < best_score:
            best, best_score = c, d / radius
    return best


def resolve_city(lat: float, lon: float, addr_city: str, cities: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], str]:
    """City for an OSM place: ``addr:city`` if it names a region city (or alias); a different
    city name means the place lies outside the region → None. Without ``addr:city`` the point
    must fall inside some city's ``radiusMiles``."""
    if addr_city and addr_city.strip():
        c = city_by_name(addr_city, cities)
        return (c, "addr") if c else (None, "outside:" + addr_city.strip())
    c = within_radius(lat, lon, cities)
    return (c, "geo") if c else (None, "outside:radius")


def in_bbox(lat: float, lon: float, bbox: Sequence[float]) -> bool:
    return bbox[0] <= lat <= bbox[2] and bbox[1] <= lon <= bbox[3]


# ------------------------------------------------------------------ assembling places

def _summary(cat: str, features: List[str], park_name: str, city: Dict[str, Any]) -> Dict[str, str]:
    feats = [f for f in features if f != cat]
    if cat in ("playground", "splashPad") and park_name:
        en = f"{CATEGORY_EN[cat]} in {park_name}, {city['en']}."
        zh = f"{city['zh']} {park_name} 里的{CATEGORY_ZH[cat]}。"
    elif feats:
        fe = [FEATURE_EN[f] for f in feats if f in FEATURE_EN]
        fz = [FEATURE_ZH[f] for f in feats if f in FEATURE_ZH]
        en_list = fe[0] if len(fe) == 1 else ", ".join(fe[:-1]) + " and " + fe[-1]
        en = f"{CATEGORY_EN[cat]} in {city['en']} with {en_list}."
        zh = f"{city['zh']} 的{CATEGORY_ZH[cat]}，有{'、'.join(fz)}。"
    else:
        en = f"{CATEGORY_EN[cat]} in {city['en']}."
        zh = f"位于 {city['zh']} 的{CATEGORY_ZH[cat]}。"
    return {"en": en, "zh": zh}


def _address(tags: Dict[str, str], city: Dict[str, Any]) -> Dict[str, Any]:
    addr: Dict[str, Any] = {"city": (tags.get("addr:city") or "").strip() or city["en"], "state": "TX"}
    hn, street = tags.get("addr:housenumber"), tags.get("addr:street")
    if hn and street:
        addr["line1"] = f"{hn} {street}"
    pc = tags.get("addr:postcode", "")[:5]
    if re.fullmatch(r"\d{5}", pc):
        addr["zip"] = pc
    return addr


def _phone(tags: Dict[str, str]) -> Optional[str]:
    raw = tags.get("phone") or tags.get("contact:phone") or ""
    digits = re.sub(r"\D", "", raw.split(";")[0])
    if len(digits) == 10:
        digits = "1" + digits
    return "+" + digits if len(digits) == 11 and digits.startswith("1") else None


def _website(tags: Dict[str, str]) -> Optional[str]:
    w = (tags.get("website") or tags.get("contact:website") or "").split(";")[0].strip()
    if w and not w.startswith("http"):
        w = "https://" + w
    return w if re.match(r"^https?://[^\s]+\.[^\s]+$", w) else None


def _price(cat: str, tags: Dict[str, str]) -> Dict[str, Any]:
    fee = tags.get("fee", "")
    if fee == "no":
        return {"isFree": True}
    if fee == "yes" or fee.startswith(("$", "USD")):
        return {"isFree": False}
    # Public playgrounds, parks, splash pads, nature preserves and libraries are free to enter.
    return {"isFree": cat in ("playground", "splashPad", "park", "nature", "library", "trail")}


def _point(el: Dict[str, Any]) -> Optional[LatLon]:
    if "lat" in el and "lon" in el:
        return el["lat"], el["lon"]
    c = el.get("center")
    if c:
        return c["lat"], c["lon"]
    return None


def make_place(el: Dict[str, Any], cat: str, lat: float, lon: float, city: Dict[str, Any], today: str,
               features: List[str], park_name: str = "", in_big_park: bool = False, extra_tags: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    tags = dict(el.get("tags", {}))
    for k, v in (extra_tags or {}).items():
        tags.setdefault(k, v)
    name_en = tags.get("name") or (f"{park_name} Playground" if cat == "playground" and park_name else
                                   f"{park_name} Splash Pad" if cat == "splashPad" and park_name else CATEGORY_EN[cat])
    name: Dict[str, str] = {"en": name_en}
    cats = [cat] + [f for f in features if f != cat]
    amen = amenities_from_tags(tags)
    if "splashPad" in cats or "pool" in cats or "waterPark" in cats:
        amen["waterPlay"] = True
    if cat in ("park",) and tags.get("leisure") == "park" and tags.get("picnic_table") == "yes":
        amen["picnicFriendly"] = True
    setting = "indoor" if cat in INDOOR else "outdoor"
    if cat in ("waterPark", "pool") and tags.get("indoor") == "yes":
        setting = "indoor"
    if cat == "attraction" and re.search(r"cave|cavern", name_en, re.I):
        setting = "indoor"
    place: Dict[str, Any] = {
        "id": f"osm-{el['type']}-{el['id']}",
        "name": name,
        "summary": _summary(cat, cats, park_name, city),
        "categories": cats,
        "setting": setting,
        "address": _address(tags, city),
        "geo": {"lat": round(lat, 6), "lon": round(lon, 6)},
        "cityId": city["id"],
        "areaId": city["areaId"],
        "price": _price(cat, tags),
        "amenities": amen,
        "reservation": "none",
        "rainyDayOK": setting == "indoor",
        "tips": [],
        "tags": [],
        "featured": False,
        "quality": quality(tags, in_big_park, len(features) - 1 if features else 0),
        "sourceId": "osm",
        "addedAt": today,
        "lastVerified": today,
    }
    hours = parse_opening_hours(tags.get("opening_hours", ""))
    if hours:
        place["hours"] = {"weekly": hours}
    web = _website(tags)
    if web:
        place["website"] = web
    ph = _phone(tags)
    if ph:
        place["phone"] = ph
    return place


def process(elements: List[Dict[str, Any]], region: Dict[str, Any], today: str,
            bbox: Optional[Sequence[float]] = None, stats: Optional[Dict[str, int]] = None) -> List[Dict[str, Any]]:
    """Filter, merge and convert Overpass elements into place dicts."""
    stats = stats if stats is not None else {}

    def bump(key: str) -> None:
        stats[key] = stats.get(key, 0) + 1

    cities = city_lookup(region)
    parks = AreaIndex()
    schools = AreaIndex()
    park_els: Dict[str, Dict[str, Any]] = {}
    pois: List[Dict[str, Any]] = []
    for el in elements:
        tags = el.get("tags", {})
        if el["type"] in ("way", "relation") and "geometry" in el or el["type"] == "relation" and el.get("members"):
            if tags.get("amenity") in ("school", "kindergarten") or tags.get("amenity") == "university":
                schools.add(el, element_rings(el))
                continue
            if tags.get("leisure") == "park" and tags.get("name"):
                if exclusion_reason(tags, "park"):
                    bump("excluded:park")
                    continue
                rings = element_rings(el)
                parks.add(el, rings)
                park_els[f"{el['type']}/{el['id']}"] = el
                continue
        pois.append(el)

    # park key -> {"features": set, "extra_tags": {}}
    park_features: Dict[str, Dict[str, Any]] = {}
    places: List[Dict[str, Any]] = []
    for el in pois:
        tags = el.get("tags", {})
        cat = categorize(tags)
        if not cat or cat == "park":
            continue
        pt = _point(el)
        if not pt:
            continue
        lat, lon = pt
        if bbox and not in_bbox(lat, lon, bbox):
            continue
        reason = exclusion_reason(tags, cat)
        if reason:
            bump("excluded:" + reason)
            continue
        if schools.containing(lat, lon):
            bump("excluded:in school")
            continue
        containing = parks.containing(lat, lon)
        if not containing and cat in ("playground", "splashPad") and not tags.get("name"):
            containing = parks.nearby(lat, lon, NEAR_PARK_M)
        if cat == "pool" and not containing and not _PUBLIC_OPERATOR.search(tags.get("operator", "")):
            bump("dropped:pool not in public park")
            continue
        if cat in ("playground", "splashPad"):
            if containing:
                park_el, area = containing[0]
                key = f"{park_el['type']}/{park_el['id']}"
                pf = park_features.setdefault(key, {"features": [], "extra_tags": {}})
                if cat not in pf["features"]:
                    pf["features"].append(cat)
                for k in ("wheelchair", "surface", "shade", "covered", "toilets", "changing_table", "fenced", "barrier"):
                    if k in tags:
                        pf["extra_tags"].setdefault(k, tags[k])
                bump("merged into park")
                continue
            if not tags.get("name"):
                bump("dropped:unnamed playground outside park")
                continue
        city, why = resolve_city(lat, lon, tags.get("addr:city", ""), cities)
        if city is None:
            bump("dropped:" + why.split(":")[0] + " region")
            continue
        park_name = containing[0][0]["tags"]["name"] if containing else ""
        in_big = bool(containing) and containing[0][1] >= BIG_PARK_M2
        places.append(make_place(el, cat, lat, lon, city, today, [cat], park_name=park_name, in_big_park=in_big))
        bump("kept:" + cat)

    for key, el in park_els.items():
        found = next((it for it in parks.items if it[0] is el), None)
        if not found:
            continue
        _, rings, area = found
        pf = park_features.get(key)
        tags = el.get("tags", {})
        has_web = bool(tags.get("website") or tags.get("contact:website"))
        if not pf and area < MIN_PARK_M2 and not has_web:
            bump("dropped:small park without playground")
            continue
        c = el.get("center") and (el["center"]["lat"], el["center"]["lon"]) or centroid(rings)
        if not c:
            continue
        lat, lon = c
        if not any(point_in_ring(lat, lon, r) for r in rings):
            # centroid of a concave park can fall outside; use the first vertex-nearest interior proxy
            lat, lon = rings[0][0]
        if bbox and not in_bbox(lat, lon, bbox):
            continue
        city, why = resolve_city(lat, lon, tags.get("addr:city", ""), cities)
        if city is None:
            bump("dropped:" + why.split(":")[0] + " region")
            continue
        features = ["park"] + (pf["features"] if pf else [])
        place = make_place(el, "park", lat, lon, city, today, features, in_big_park=area >= BIG_PARK_M2,
                           extra_tags=pf["extra_tags"] if pf else None)
        place["_rings"] = simplify_rings(rings)
        places.append(place)
        bump("kept:park")
    return dedupe_places(places, stats)


SAME_NAME_AREA_M = 1500.0
AREA_CATEGORIES = {"park", "nature", "trail", "garden"}


def norm_line1(addr: Dict[str, Any]) -> Optional[str]:
    """Normalised street line ('1100 Kingsbury St.' == '1100 kingsbury street') or None."""
    line = addr.get("line1") if addr else None
    if not line:
        return None
    toks = norm_tokens(line)
    abbrev = {"street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd", "drive": "dr", "parkway": "pkwy",
              "lane": "ln", "highway": "hwy", "north": "n", "south": "s", "east": "e", "west": "w", "trail": "trl",
              "ranch": "rr", "rm": "rr"}
    return " ".join(abbrev.get(t, t) for t in toks)


def simplify_rings(rings: List[List[LatLon]], max_points: int = 60) -> List[List[LatLon]]:
    out = []
    for r in rings[:4]:
        step = max(1, len(r) // max_points)
        pts = [(round(a, 5), round(b, 5)) for a, b in r[::step]]
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        out.append(pts)
    return out


def point_in_place(lat: float, lon: float, place: Dict[str, Any]) -> bool:
    return any(point_in_ring(lat, lon, [tuple(x) for x in r]) for r in place.get("_rings", []))


_GENERIC_NAME = {"park", "parks", "preserve", "greenbelt", "nature", "natural", "neighborhood", "district", "metropolitan",
                 "metro", "municipal", "community", "pocket", "pool", "swimming", "splash", "pad", "recreation", "center",
                 "area", "the", "at", "of", "and", "in", "a", "playground", "trail", "trails", "garden", "gardens"}


def core_name(name: str) -> set:
    return set(norm_tokens(name)) - _GENERIC_NAME


def core_similarity(a: str, b: str) -> float:
    ca, cb = core_name(a), core_name(b)
    if not ca or not cb:
        return 0.0
    return len(ca & cb) / len(ca | cb)


POINT_CATEGORIES = {"waterPark", "museum", "library", "zoo", "aquarium", "attraction", "indoorPlay", "farm", "sports",
                    "landmark", "recCenter"}
FACILITY_CATEGORIES = {"pool", "waterPark"}


def _primary(p: Dict[str, Any]) -> str:
    return p["categories"][0] if p.get("categories") else ""


def same_place(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """True when two place records describe the same site.

    A park and a pool / water park inside it are different places (Govalle Park vs Govalle
    Pool, Old Settlers Park vs Rock'N River) and are never merged. Otherwise any of:
    * same street line or < 50 m apart, with core names ≥ 0.8 similar (any categories);
    * < 50 m with some core-name overlap (French Legation Museum / State Historic Site);
    * < 300 m where one core name contains the other and the two share a category or are both
      point-like venues (museum, water park, …) — e.g. "Brushy Creek Splash Pad" in Brushy Creek Lake Park;
    * same street line + shared category + some name overlap;
    * a point inside the other's park polygon with a similar core name;
    * < 80 m, shared category, similar core name;
    * two park/nature areas with ≥ 0.75 similar core names within 1.5 km.
    """
    pa, pb = _primary(a), _primary(b)
    if (pa in FACILITY_CATEGORIES and pb in AREA_CATEGORIES) or (pb in FACILITY_CATEGORIES and pa in AREA_CATEGORIES):
        return False
    sim = core_similarity(a["name"]["en"], b["name"]["en"])
    la, lb = norm_line1(a.get("address", {})), norm_line1(b.get("address", {}))
    d = haversine_m(a["geo"]["lat"], a["geo"]["lon"], b["geo"]["lat"], b["geo"]["lon"])
    if sim >= 0.8 and ((la and la == lb) or d < 50):
        return True
    shared = set(a["categories"]) & set(b["categories"])
    if d < 50 and sim >= 0.3:
        return True
    ca, cb = core_name(a["name"]["en"]), core_name(b["name"]["en"])
    contained = bool(ca and cb and (ca <= cb or cb <= ca))
    both_points = bool(set(a["categories"]) & POINT_CATEGORIES) and bool(set(b["categories"]) & POINT_CATEGORIES)
    if contained and d <= 300 and (both_points or shared):
        return True
    both_areas = bool(set(a["categories"]) & AREA_CATEGORIES) and bool(set(b["categories"]) & AREA_CATEGORIES)
    if not shared and not both_areas:
        return False
    # One official address can cover neighbouring parks (PARD lists several at "3918 S Mopac"),
    # so a shared street line also needs some name overlap.
    if la and la == lb and sim >= 0.3:
        return True
    if sim >= 0.5 and (point_in_place(a["geo"]["lat"], a["geo"]["lon"], b) or point_in_place(b["geo"]["lat"], b["geo"]["lon"], a)):
        return True
    if d <= DUP_DISTANCE_M and sim >= 0.5:
        return True
    return both_areas and sim >= 0.75 and d <= SAME_NAME_AREA_M


def absorb(into: Dict[str, Any], other: Dict[str, Any]) -> None:
    for c in other["categories"]:
        if c not in into["categories"]:
            into["categories"].append(c)
    for a, v in other.get("amenities", {}).items():
        into.setdefault("amenities", {}).setdefault(a, v)
    if "_rings" in other and "_rings" not in into:
        into["_rings"] = other["_rings"]


def dedupe_places(places: List[Dict[str, Any]], stats: Optional[Dict[str, int]] = None) -> List[Dict[str, Any]]:
    """Merge duplicate OSM records of one site; the higher-quality record is kept."""
    places = sorted(places, key=lambda p: -p.get("quality", 0))
    kept: List[Dict[str, Any]] = []
    for p in places:
        dup = next((k for k in kept if same_place(k, p)), None)
        if dup:
            absorb(dup, p)
            if stats is not None:
                stats["merged:duplicate"] = stats.get("merged:duplicate", 0) + 1
            continue
        kept.append(p)
    return kept
