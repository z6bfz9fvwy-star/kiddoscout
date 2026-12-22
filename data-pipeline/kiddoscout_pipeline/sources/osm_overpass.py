"""OpenStreetMap places via the Overpass API (kind = "places").

One query per build fetches POIs (``out center tags``) plus named park and school polygons
(``out tags geom``) for point-in-polygon checks. The raw response is cached in
``.cache/osm-<region>.json``; ``--offline`` builds reuse that cache.
"""
from __future__ import annotations

import gzip
import json
import os
import urllib.parse
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import osm_filter
from ..http import FetchError
from .base import SourceContext

ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]


# Worst case 2 endpoints × 2 attempts × 200 s ≈ 13.5 min (< 15 min CI budget). The query's
# own [timeout:180] makes the server give up first.
OVERPASS_TIMEOUT = 200


def build_query(bbox: Sequence[float]) -> str:
    b = ",".join(f"{x:.4f}" for x in bbox)
    return f"""[out:json][timeout:180][bbox:{b}];
(
  nwr["leisure"="playground"];
  nwr["leisure"="splash_pad"];
  nwr["playground"="splash_pad"];
  nwr["leisure"="water_park"];
  nwr["amenity"="library"];
  nwr["tourism"~"^(museum|zoo|aquarium|theme_park)$"];
  nwr["leisure"~"^(indoor_play|trampoline_park|nature_reserve)$"];
  nwr["leisure"="swimming_pool"]["access"!~"private|customers|no"]["name"];
  nwr["leisure"="garden"]["name"];
  nwr["tourism"="attraction"]["name"~"farm|petting|train|railroad|ranch|cave|cavern",i];
  nwr["leisure"="miniature_golf"]["name"];
)->.pois;
.pois out center tags;
(
  way["leisure"="park"]["name"];
  relation["leisure"="park"]["name"];
  way["amenity"="school"];
  relation["amenity"="school"];
)->.areas;
.areas out tags geom qt;
"""


def cache_path(cache_dir: str, region_id: str) -> str:
    return os.path.join(cache_dir, f"osm-{region_id}.json")


def snapshot_path(data_dir: str) -> str:
    """Committed raw Overpass response, so a first run (no previous bundle, no cache) never publishes without OSM."""
    return os.path.join(data_dir, "osm-snapshot.json.gz")


def restore_snapshot(data_dir: str, cache_dir: str, region_id: str) -> Optional[str]:
    """Unpack the snapshot into the cache; returns its OSM timestamp, or None when there is no snapshot."""
    src = snapshot_path(data_dir)
    if not os.path.exists(src):
        return None
    with gzip.open(src, "rb") as f:
        raw = f.read()
    stamp = json.loads(raw).get("osm3s", {}).get("timestamp_osm_base", "")
    os.makedirs(cache_dir, exist_ok=True)
    with open(cache_path(cache_dir, region_id), "wb") as f:
        f.write(raw)
    return stamp


def download(ctx: SourceContext, bbox: Sequence[float], endpoints: Optional[List[str]] = None) -> bytes:
    body = urllib.parse.urlencode({"data": build_query(bbox)}).encode()
    errors = []
    for ep in endpoints or ENDPOINTS:
        try:
            data = ctx.fetcher.get(ep, timeout=OVERPASS_TIMEOUT, retries=1, data=body, robots=False,
                                   headers={"Content-Type": "application/x-www-form-urlencoded"})
            if data.lstrip()[:1] != b"{":
                raise FetchError("non-JSON response: " + data[:120].decode("utf-8", "replace"))
            parsed = json.loads(data)
            if parsed.get("remark") and "error" in parsed["remark"].lower():
                raise FetchError(parsed["remark"][:200])
            return data
        except Exception as e:
            errors.append(f"{ep}: {e}")
    raise FetchError("; ".join(errors))


def fetch_places(cfg: Dict[str, Any], ctx: SourceContext, region: Dict[str, Any], region_id: str, cache_dir: str,
                 today: str) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    bbox = cfg["bbox"]
    path = cache_path(cache_dir, region_id)
    if ctx.fetcher.offline:
        fixture = cfg.get("fixture")
        if fixture and ctx.fetcher.fixture_dir and os.path.exists(os.path.join(ctx.fetcher.fixture_dir, fixture)):
            raw = ctx.fetcher.get("overpass", fixture)
        elif os.path.exists(path):
            with open(path, "rb") as f:
                raw = f.read()
        else:
            raise FetchError("offline and no OSM cache")
    else:
        raw = download(ctx, bbox, cfg.get("endpoints"))
        os.makedirs(cache_dir, exist_ok=True)
        with open(path, "wb") as f:
            f.write(raw)
    elements = json.loads(raw)["elements"]
    stats: Dict[str, int] = {"elements": len(elements)}
    places = osm_filter.process(elements, region, today, bbox=bbox, stats=stats)
    return places, stats
