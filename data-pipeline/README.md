# KiddoScout data pipeline

Builds `site/v1/austin-tx.json` (contract: `schema/bundle.schema.json`) from OpenStreetMap,
hand-curated places and public event calendars. Python **standard library only**, works on
Python 3.9+ (CI uses 3.12).

```bash
cd data-pipeline
python3 -m unittest discover -s tests                     # all tests, offline
python3 -m kiddoscout_pipeline build --region austin-tx --out ../site            # live build
python3 -m kiddoscout_pipeline build --region austin-tx --out ../site \
        --fixtures tests/fixtures --now 2026-12-21T08:00:00-06:00                # offline, from samples
python3 -m kiddoscout_pipeline build --region austin-tx --out ../site --offline  # cached OSM + curated + recurring
python3 -m kiddoscout_pipeline validate ../site/v1/austin-tx.json
python3 -m kiddoscout_pipeline check-picks                                      # offline check of picks.json
python3 -m kiddoscout_pipeline check-picks --file data/austin-tx/recurring.json
```

Build options: `--previous URL|PATH` (published bundle; any source that fails keeps its previous
events/places and is marked `usedFallback`), `--only SOURCE_ID`, `--refresh-osm`, `--now ISO`,
`--allow-regression`.

**Regression gate** (online builds): the build fails — so CI keeps the currently published site —
when places drop > 30 % or events drop > 60 % versus `--previous`, or fewer than 4 event sources
are ok. `--allow-regression` overrides it. A previous bundle that cannot be downloaded (other than
404 on the first deploy) prints a loud warning because fallback is then disabled.
The build exits non-zero and prints JSON paths (e.g. `$.places[3].setting: 'inside' not in [...]`)
if the bundle fails schema or business-rule validation; nothing is written in that case.

## Layout

| Path | What |
|---|---|
| `kiddoscout_pipeline/build.py` | orchestration: places → events → dedupe → translations → weather → validate → write |
| `kiddoscout_pipeline/sources/*.py` | one adapter per platform: `apl_html`, `apl_rss`, `libcal`, `assabet_rss`, `ical`, `tribe_json`, `jsonld_events`, `wp_event_slug`, `recurring`, `reddit_llm` (disabled), `osm_overpass` |
| `kiddoscout_pipeline/osm_filter.py` | OSM categorisation, "decent playground" filter, park merging, quality score, hours parsing |
| `kiddoscout_pipeline/enrich.py` | City of Austin park addresses / splash pads / pool fees |
| `kiddoscout_pipeline/normalize.py` | kid relevance, ages, price, setting, registration, categories, glossary translation |
| `kiddoscout_pipeline/http.py` | fetch with retries, strict robots.txt, per-host delay, fixture/offline modes |
| `kiddoscout_pipeline/schema_check.py` | minimal JSON-Schema validator + business rules |
| `data/austin-tx/` | `region.json`, `sources.json`, `places.json` (curated), `venues.json`, `recurring.json`, `featured.json`, `glossary.zh.json`, `austin-pard.json` |
| `tools/geocode.py` | Nominatim check of curated coordinates (manual) |
| `tools/fetch_austin_pard.py` | refresh `austin-pard.json` (manual) |
| `SOURCES.md` | every candidate source, test result and reason |
| `static/index.html` | bilingual privacy / support page (copied to the site root) |

## Places

* **OSM** (`osm` source): one Overpass query for playgrounds, splash pads, water parks, named parks,
  nature reserves, libraries, museums, zoos, aquariums, indoor play, public pools, gardens,
  mini-golf and farm attractions, plus park and school polygons. Rules (`osm_filter.py`):
  private/customers access, HOA/apartment/church/school names or operators, disused features and
  playgrounds inside school grounds are dropped; unnamed playgrounds count only inside a named
  park; playgrounds / splash pads inside a park are merged into that park; near-duplicates
  (< 80 m, similar name) are merged; small named parks without a playground (< 2 ha) are dropped.
  Quality 30–90 from name, website, hours, park size and facility tags.
  City: `addr:city` wins when it names a region city (or an alias in `region.json`, e.g. Del Valle →
  Austin); any other `addr:city` (Lockhart, Bastrop, Wimberley, Marble Falls…) is outside the
  region and dropped. Without `addr:city` the point must lie within a city's `radiusMiles`.
  Duplicates of one site (same street line, a point inside the other's park polygon, or two
  park/nature areas with the same core name within 1.5 km) are merged. Raw response cached in
  `.cache/osm-<region>.json`; CI re-queries at most every 3 days (`refreshDays`) and otherwise
  reuses the published places.
* **Curated** (`places.json`, `sourceId: "curated"`, quality 95–98) win over OSM: an OSM record of
  the same site (same rules as above) is dropped and its amenity tags fill gaps.
* After each build the report prints places whose `address.city` disagrees with `cityId`
  (target 0; `postalCities` in `region.json` lists legitimate postal names, e.g. Wells Branch and
  West Lake Hills addresses use "Austin").
* `addedAt` of OSM places is inherited from the previous bundle.

## Events

Each source is isolated (timeout 20 s, 2 retries). Kid relevance: per-source audience lists
(LibCal / Assabet / APL listings), APL category slugs, then global include/exclude keyword lists
(`normalize.py`). Cancelled/"library closed" entries are dropped. Window: start ≥ now − 12 h and
≤ now + 45 days. Event id = `evt-` + sha1(sourceId | guid)[:12] (stable across builds).
Cross-source duplicates (same day, ±30 min, title Jaccard ≥ 0.6, same venue) keep the richer
record. Venues are matched to places (aliases in `venues.json`, then name containment, then
< 150 m), so the map can group events by place.

Chinese titles come from `glossary.zh.json` (exact titles + a few full-title patterns).

### Optional: Claude (only if `ANTHROPIC_API_KEY` is set)

* Translation of titles + summaries without Chinese, 50 events per request, model
  `claude-haiku-5-5`, hard cap 40 requests per build. Results are inherited from the previous
  bundle by English text, so normally only new events are sent. Estimate: ~50 new events/build →
  1 request of ~6k input + ~4k output tokens ≈ $0.003; two builds a day ≈ **$0.20/month**.
* `reddit_llm` source (disabled in `sources.json`): reddit.com robots.txt disallows crawlers, see
  `SOURCES.md`.

No key → these steps are skipped and the source reports `disabled: no API key`.

## Adding a source

1. Test the URL (robots.txt, ToS) and record it in `SOURCES.md`.
2. Add an entry to `data/<region>/sources.json` (`type` = adapter, `kid` rules, default `venue`).
3. Save a real sample to `tests/fixtures/` and reference it as `fixture(s)`.
4. `python3 -m unittest discover -s tests` and a live build.

## KiddoScout Picks (`data/austin-tx/picks.json`)

Hand-verified third-party family events. `{"events": [ ... ]}`, one object per event:

| field | required | meaning |
|---|---|---|
| `id` | ✔ | slug, unique |
| `title` | ✔ | `{"en": …, "zh"?: …}` — venue/show/brand names stay English in `zh` |
| `summary` | | `{"en", "zh"}` written by us (no copied text); put opening hours here for long runs |
| exactly one of `span` / `dates` / `rule.weekdays` | ✔ | `span: {"from","to"}` (inclusive dates) → **one** all-day card ending 23:59:59 on `to`; `dates: [..]` + `rule: {"start","end"}` or `rule.times: [{start,end}…]` → dated sessions; `rule: {"weekdays":[1..7], "nth"?, "start","end"}` + `validFrom`/`validTo`/`excludeDates` → weekly series |
| `placeId` or `venueName` | ✔ | `placeId` from places.json; otherwise `venueName` + optional `venueAddress` (street, city, TX zip), `city` (region city or alias), `geo {lat,lon}` |
| `url`, `sourceUrl` | ✔ | organiser page / page used to verify |
| `verifiedAt` | ✔ | YYYY-MM-DD |
| `verifiedBy` | | when the organiser page was unavailable: the two independent sources used |
| `eventCategories`, `price`, `ages`, `setting`, `registration`, `featured`, `isRecurringProgram`, `tags` | | as in the bundle schema |

Expired entries (span `to` / last date in the past) are dropped automatically. The build warns when fewer
than 5 picks fall in the next 14 days. Duplicates of events from other sources merge in the normal
cross-source dedupe.
