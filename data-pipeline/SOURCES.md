# Data sources — test log

All tests run from a residential connection on **2026-12-21** with User-Agent
`KiddoScoutDataBot/1.0 (+https://z6bfz9fvwy-star.github.io/kiddoscout/)`. The pipeline checks
robots.txt before every host (merging all `User-agent: *` groups as RFC 9309 requires), honours
`Crawl-delay` (capped at 10 s) and waits ≥1 s between requests to the same host. Nothing behind a
login, CAPTCHA or Cloudflare challenge is fetched.

"7-day" = kid events kept in the next 7 days on 2026-12-21 (Christmas week; most libraries are on
winter break, so a normal January week is ~2.5× larger — see the end of this file).

## Places

| Source | URL / platform | Result 2026-12-21 | Used | Notes |
|---|---|---|---|---|
| Official park directories (Pflugerville, Georgetown) | `pflugervilletx.gov/city-parks` (embedded content JSON), `georgetowntexas.gov/parks/parks_and_trails/park_directory.php` | 200; 31 + 53 parks with address and amenities | ✅ `pflugerville-parks`, `georgetown-parks` | `tools/fetch_city_parks.py` → `city-parks.json`; parks need a playground, splash pad, pool or loop trail; "Coming in 2026" parks skipped. Coordinates from the OSM park or Nominatim on the official address. |
| OpenStreetMap (Overpass) | `overpass-api.de/api/interpreter`, one POST per build | 200, 3,405 elements, 2.6 MB → 731 places after filtering/merging (56 outside the region dropped) | ✅ `osm` | ODbL, attribution in bundle + site. Endpoint asks automated users to be light → CI reuses the published OSM places for 3 days (`refreshDays`), so ≤1 Overpass query / 3 days. Mirrors `overpass.kumi.systems` / `private.coffee` returned DB errors (kept as fallback endpoint). |
| City of Austin PARD park directory + pools/splash pads | `austintexas.gov/parks/locations/park-directory`, `/pools-and-splash-pads` | 200; 442 parks, 35 pools, 11 splash pads | ✅ enrichment | `tools/fetch_austin_pard.py` → `data/austin-tx/austin-pard.json` (manual refresh). Adds street addresses, official splash pads and pool fee status to OSM places in Austin. |
| Hand-curated `places.json` | official sites | 66 places verified | ✅ | Each address checked on the official page (or the PARD directory / TDLR / city pages); see `website`. Dropped because they could not be verified: Lake Pflugerville & Pfluger Park street addresses (both still come from OSM), Dell Diamond, Congress Bridge bats, Elizabeth Milburn Park, Devine Lake Park, Lake Kyle Park, Buda City Park, Mueller Lake Park, Hutto Public Library (moved into City Hall, address unconfirmed). Corrections found while verifying: Mayfield Park is **3805** W 35th St; Walnut Creek is 78758; Buda library moved to 405 E Loop St; Cedar Park library is 425 S Parkwest Dr; Ramsey Park has a pool, not a splash pad; the Zilker Zephyr was replaced by the **Zilker Eagle**; Typhoon Texas is 18500 SH-130. |
| City of Austin Open Data (Socrata) | `data.austintexas.gov` | not needed | — | The PARD pages above were more direct and carry addresses. |

## Events — enabled

| id | Source | Platform / URL | Result | Raw → kept (45 d) | 7-day |
|---|---|---|---|---|---|
| `apl-events` | Austin Public Library listings | Drupal `/events?aud[…]` pages (babies…teens filter) | 200, ~20/page, ~15 pages | 293 → 279 | — (holiday break) |
| `apl-rss` | Austin Public Library RSS | `events-feed.xml` (+ `?page=0`, the plain URL is a stale cache) | 200 | 106 → 28 | ✔ |
| `round-rock-library` | Round Rock Public Library | LibCal `roundrocktexas.libcal.com/ajax/calendar/list?c=19825` | 200 JSON, audiences | 111 → 102 | ✔ |
| `westbank-library` | Westbank (+ Laura Bush) Libraries | LibCal `c=21635` | 200 | 109 → 83 | ✔ |
| `dripping-springs-library` | Dripping Springs Community Library | LibCal `dscl.libcal.com` `c=22214` | 200 | 143 → 78 | ✔ |
| `buda-library` | Buda Public Library | LibCal `budalibrary.libcal.com` `c=17294` | 200 | 75 → 69 | ✔ |
| `lake-travis-library` | Lake Travis Community Library | Assabet `/calendar/upcoming-events.rss` | 200 (Crawl-delay 20 → 10) | 58 → 52 | ✔ |
| `taylor-library` | Taylor Public Library | CivicPlus iCal `catID=15` | 200 VCALENDAR | 101 → 19 | ✔ |
| `lago-vista-library` | Lago Vista Public Library | CivicPlus iCal `catID=25` | 200 | 621 → 13 | ✔ |
| `round-rock-city` | City of Round Rock | The Events Calendar REST | 200; server 301s away any query string → only the first 16 events | 16 → 2 | |
| `wildflower-center` | Lady Bird Johnson Wildflower Center | Events Calendar REST | 200 | 27 → 12 | ✔ |
| `contemporary-austin` | The Contemporary Austin (Laguna Gloria) | Events Calendar REST | 200 | 7 → 2 | |
| `bullock-museum` | Bullock Museum | `wp-json/wp/v2/event` (all-day, date from slug) | 200; robots disallows `/*?*`, so no `per_page` → newest 10 posts | 6 → 4 | |
| `long-center` | Long Center | schema.org JSON-LD on `/upcoming-calendar/` | 200 | 3 → 3 | |
| `austin-parks-foundation` | Austin Parks Foundation | JSON-LD on `/events/` | 200 (currently only volunteer events → 0 kept) | 12 → 0 | |
| `san-marcos-city` | City of San Marcos | CivicPlus iCal `catID=14,37` | 200 | 204 → 2 | |
| `lakeway-city` | City of Lakeway | CivicPlus iCal `catID=14` | 200 | 210 → 14 | ✔ |
| `taylor-city` | City of Taylor | CivicPlus iCal `catID=16` | 200 | 12 → 1 | |
| `georgetown-city` | City of Georgetown (library + parks calendars) | Revize `calendar_data_handler.php?webspace=georgetowntx` JSON (iCal-style RRULE blocks expanded, incl. MONTHLY BYSETPOS) | 200, 1,316 items (all calendars) | 268 → 13 (fixture) | |
| `bee-cave-city` | City of Bee Cave (library calendar) | Revize JSON `webspace=beecavetx` | 200 | 51 → 5 (fixture) | |
| `elgin-library` | Elgin Public Library | CivicPlus iCal `catID=26` | 200, ~600 events/yr | 148 → 27 (fixture) | ✔ |
| `elgin-parks` | Elgin Parks & Recreation | CivicPlus iCal `catID=27` (mostly adult fitness → kid filter) | 200 | 140 → 7 (fixture) | |
| `hutto-connect` | City of Hutto (Hutto Connect) | withapps listing `/site/communities/groups?cid=24` + event detail pages (only single-day items from library/parks organisers) | 200, no robots.txt | ~35 → library storytimes etc. | ✔ |
| `wimberley-library` | Wimberley Village Library | Assabet RSS (Crawl-delay 20 → 10) | 200, 65 items | | |
| `picks` | KiddoScout Picks — third-party family events (holiday lights, theatre, markets, concerts, sports, festivals) found by search and confirmed on the organiser / venue / official ticket page | `data/austin-tx/picks.json` (same format as recurring.json; `span` = one multi-day card) | hand-verified 2026-12-21 | expands to ≥1 card per entry | ✔ |
| `recurring` | Hand-verified programs | `data/austin-tx/recurring.json` | 2 programs (Thinkery Baby Bloomers, UMLAUF Sculpture Garden Storytime) | 11 → 11 | ✔ |
| `nws` | National Weather Service | `api.weather.gov/points` → forecast | 200 | 7 days | |

## Events — tested and not used

| Candidate | Finding | Why not used |
|---|---|---|
| Pflugerville Public Library | LibraryMarket `pflugerville.librarycalendar.com` | robots.txt: second `User-agent: *` group `Disallow: /` (only named search engines allowed). Respecting it. The city's own event calendar (`/event-calendar`, CivicPlus HCMS) renders empty without a feed. Used instead: official park directory (31 parks, `tools/fetch_city_parks.py`), library hours/program pages, and dated city events copied into `recurring.json` (Pfreeze Pflop Jan 1, Winter Pfest Jan 9). Library storytime *times* are only on the disallowed calendar, so they are not listed. |
| Cedar Park Public Library | `cedarparkpl.librarycalendar.com` | Same LibraryMarket robots policy → disallowed. |
| Pflugerville city / parks | CivicPlus HCMS (new platform), events rendered client-side, legacy iCal 404 | No public feed found. |
| Cedar Park, Leander, Hutto, Liberty Hill, Bee Cave (city sites) | 403 (Cloudflare / WAF) | Not bypassed. |
| Kyle library / city | `events.cityofkyle.gov` 403 "blocked for security reasons" | Not bypassed. The library's own "Youth and Teen Programs" page states the weekly storytime schedule → 7 entries in `recurring.json` (from Jan 4, 2027; holiday weeks not stated). |
| Georgetown legacy hosts (`library.georgetown.org`, `georgetown.org`, `parks.georgetown.org`) | Server presents an Azure wildcard certificate (`*.msha-slice-6-dm1-*.p.azurewebsites.net`) — a hostname mismatch, not a missing intermediate, so it cannot be fixed by adding a CA file. | Not bypassed. The city moved to **georgetowntexas.gov** (valid TLS), which is now used (`georgetown-city` + park directory). |
| San Marcos library | moved events to `mysmpl.org` (Innovative Vega) in 2025; LibCal now rooms only | No documented public feed. |
| Wells Branch library | events only via Eventbrite (ToS) | — |
| Cedar Park, Leander (city + library) | cedarparktexas.gov / leandertx.gov incl. CivicPlus iCal URLs → Cloudflare 403; libraries on LibraryMarket (robots disallow) | Not bypassed; places come from OSM + curated libraries. No events. |
| Manor, Liberty Hill, Jarrell, Lockhart, Bastrop | Manor/Lockhart CivicPlus calendars only hold meetings/holidays (Lockhart: "First Friday Downtown" only); Liberty Hill 403; Jarrell site unreachable; Bastrop library page has no feed | No kid events found. |
| Hutto Chamber (tribe) | 200 but 0 events | — |
| Texas Parks & Wildlife calendar | Plone `ics_view` returns empty VCALENDAR | Would need one request per event. |
| Austin PARD department events | `/department/parks-and-recreation/events` 404 | — |
| Thinkery, Pioneer Farms, Zilker Botanical Garden, Mueller | no Events-Calendar REST, no JSON-LD events | Thinkery's fixed program goes into `recurring.json`. |
| Austin Children's Theatre, Domain, Hill Country Galleria, Mexic-Arte, Blanton, ~40 more WordPress sites | tribe endpoint 404 / 0 events | — |
| **Reddit** (r/Austin, r/RoundRock, …) | `reddit.com/robots.txt`: `User-agent: *` → `Disallow: /` | Adapter `reddit_llm.py` exists (needs `ANTHROPIC_API_KEY`, ≤40 requests/build) but is **disabled** and the fetcher would refuse it anyway. Reddit's Data API requires OAuth + separate terms. |
| **Facebook**, Instagram, Nextdoor | login required; ToS forbid automated collection | Not done. |
| Eventbrite, Meetup, AllEvents, Do512 | robots allow some pages, but Terms of Service prohibit scraping / commercial aggregation | Not done. |

## Volume

| Window (from 2026-12-21 build) | Events |
|---|---|
| Dec 21–27 (Christmas week) | 59 |
| Jan 4–10 | 148 |
| Jan 11–17 | 141 |
| Jan 18–24 | 118 |
| 45-day total | 739 |

The PLAN target of ≥150 kid events in the next 7 days is reached in normal school weeks; it cannot
be reached during the winter break with compliant sources (APL storytimes are on intersession and
most other libraries are closed Dec 24 – Jan 1).

## Not yet used

| Candidate | Finding |
|---|---|
| Visit Georgetown (CVB) Revize calendar `webspace=georgetownvisit` | 200, 748 items but only 4 in the next 45 days (Palace Theatre sing-along etc.). Could be added as a `revize_calendar` source with keyword kid filter. |
| Texas Stars (AHL) / Austin Spurs (G League) home games at H-E-B Center, Cedar Park | Team announcement confirms Texas Stars home dates (Jan 2, 16, 17, 29/30); start times only on resale listings and Spurs times conflict across sources → candidates for picks once confirmed on the team sites. |
| Cedar Park chamber (ChamberMaster), H-E-B Center calendar | 403 / calendar rendered client-side with no dated entries |
