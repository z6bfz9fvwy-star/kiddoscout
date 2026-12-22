#!/usr/bin/env python3
"""Find freely licensed place photos on Wikimedia (Wikidata image property) and save small copies.

    python3 tools/fetch_photos.py <bundle.json> [region]

A photo is used only when the Wikidata item is the same place: its label or alias
matches the place name and its coordinates are close (all items of the area come from one query).
Only public-domain, CC0, CC BY and CC BY-SA files are kept; author, licence and file page are stored
in ``data/<region>/photos.json`` and shown in the app. Images go to ``static/photos/<placeId>.jpg``.
``data/<region>/photos-manual.json`` holds decisions made by looking at the pictures: ``skip`` (place ids whose
automatic match was wrong) and ``use`` (place id → Commons file name).
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kiddoscout_pipeline import normalize as nz  # noqa: E402

UA = {"User-Agent": "KiddoScoutPhotoTool/1.0 (family places app; one-off batch)"}
OK_LICENSE = re.compile(r"^(cc0|public domain|pd\b|cc by(-sa)? \d)", re.I)
WIDTH = 960


def get(url: str) -> bytes:
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == 3:
                raise
            time.sleep(min(20, int(e.headers.get("Retry-After") or 5 * (i + 1))))
    raise RuntimeError(url)


def api(host: str, **params) -> dict:
    params["format"] = "json"
    return json.loads(get(f"https://{host}/w/api.php?" + urllib.parse.urlencode(params)))


def chunks(xs, n):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


SPARQL = """SELECT ?i ?name ?img ?c WHERE {
  SERVICE wikibase:box { ?i wdt:P625 ?c .
    bd:serviceParam wikibase:cornerSouthWest "Point(%(west)s %(south)s)"^^geo:wktLiteral .
    bd:serviceParam wikibase:cornerNorthEast "Point(%(east)s %(north)s)"^^geo:wktLiteral . }
  ?i wdt:P18 ?img . ?i rdfs:label|skos:altLabel ?name . FILTER(LANG(?name) = "en") }"""


def wikidata_photos(places):
    """Every Wikidata item with coordinates and an image inside the places' bounding box (one request)."""
    lats, lons = [p["geo"]["lat"] for p in places], [p["geo"]["lon"] for p in places]
    q = SPARQL % {"west": min(lons) - .01, "east": max(lons) + .01, "south": min(lats) - .01, "north": max(lats) + .01}
    r = json.loads(get("https://query.wikidata.org/sparql?" + urllib.parse.urlencode({"format": "json", "query": q})))
    items = {}
    for b in r["results"]["bindings"]:
        lon, lat = map(float, re.findall(r"-?[\d.]+", b["c"]["value"]))
        it = items.setdefault(b["i"]["value"].rsplit("/", 1)[1], {
            "lat": lat, "lon": lon, "names": set(),
            "img": urllib.parse.unquote(b["img"]["value"].rsplit("/", 1)[1])})
        it["names"].add(b["name"]["value"])
    return items


def main() -> None:
    bundle = json.load(open(sys.argv[1], encoding="utf-8"))
    region = sys.argv[2] if len(sys.argv) > 2 else "austin-tx"
    data = os.path.join(ROOT, "data", region)
    photos_dir = os.path.join(ROOT, "static", "photos")
    os.makedirs(photos_dir, exist_ok=True)
    manual = json.load(open(os.path.join(data, "photos-manual.json"), encoding="utf-8"))
    skip = set(manual["skip"])

    items = wikidata_photos(bundle["places"])
    print(len(items), "Wikidata items with a photo in the area")
    files = {}
    for p in bundle["places"]:
        if p["id"] in skip:
            continue
        name = re.sub(r"\s*\(.*?\)", "", p["name"]["en"])
        best = None
        for it in items.values():
            d = nz.haversine_m(p["geo"]["lat"], p["geo"]["lon"], it["lat"], it["lon"])
            if d > 1500:
                continue
            score = max(nz.jaccard(n, name) for n in it["names"])
            if score >= (0.5 if d < 300 else 0.75) and (best is None or (score, -d) > best[0]):
                best = ((score, -d), it["img"])
        if best:
            files[p["id"]] = best[1]

    files.update({k: v.replace("_", " ") for k, v in manual["use"].items()})

    out = {}
    titles = sorted(set("File:" + f for f in files.values()))
    info = {}
    for c in chunks(titles, 40):
        r = api("commons.wikimedia.org", action="query", titles="|".join(c), prop="imageinfo",
                iiprop="url|extmetadata|mime", iiurlwidth=WIDTH, iiextmetadatafilter="Artist|LicenseShortName|LicenseUrl")
        norm = {n["to"]: n["from"] for n in r["query"].get("normalized", [])}
        for pg in r["query"]["pages"].values():
            if pg.get("imageinfo"):
                info[norm.get(pg["title"], pg["title"])] = pg["imageinfo"][0]
    for pid, f in sorted(files.items()):
        i = info.get("File:" + f)
        if not i:
            continue
        m = i.get("extmetadata", {})
        lic = m.get("LicenseShortName", {}).get("value", "")
        if not OK_LICENSE.match(lic) or not i.get("mime", "").startswith("image/"):
            print("skip licence", pid, lic)
            continue
        author = nz.one_line(html.unescape(re.sub(r"<[^>]+>", " ", m.get("Artist", {}).get("value", "")))) or "Wikimedia Commons"
        dest = os.path.join(photos_dir, pid + ".jpg")
        if not os.path.exists(dest):
            with open(dest, "wb") as fh:
                fh.write(get(i.get("thumburl") or i["url"]))
            # Phones need no more than this; keeps the repository and downloads small (macOS sips).
            subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "60", "--resampleWidth", "720", dest],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.2)
        out[pid] = {"file": pid + ".jpg", "author": author[:80], "license": lic, "sourceUrl": i["descriptionurl"]}
    with open(os.path.join(data, "photos.json"), "w", encoding="utf-8") as fh:
        json.dump({"photos": out}, fh, ensure_ascii=False, indent=1, sort_keys=True)
    print(len(out), "photos")


if __name__ == "__main__":
    main()
