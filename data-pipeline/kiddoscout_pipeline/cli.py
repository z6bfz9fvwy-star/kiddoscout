"""Command line: ``python3 -m kiddoscout_pipeline build|validate ...``."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

from .build import BuildError, build_region
from .schema_check import check_bundle
from .timeutil import parse_iso


def _print_report(rep) -> None:
    print("\nSources:")
    for s in rep.sources:
        flag = "ok " if s["ok"] else ("FB " if s["usedFallback"] else "-- ")
        err = f"  ({s['error']})" if s.get("error") else ""
        print(f"  {flag} {s['id']:<28} {s.get('kind', 'events'):<7} {s['eventCount']:>5}{err}")
    ok_events = sum(1 for s in rep.sources if s.get("kind") == "events" and s["ok"] and s["eventCount"] > 0)
    print(f"\nPlaces: {rep.place_count}  " + ", ".join(f"{k}={v}" for k, v in sorted(rep.category_counts.items(), key=lambda x: -x[1])))
    if rep.osm_stats:
        print("OSM filter: " + ", ".join(f"{k}={v}" for k, v in sorted(rep.osm_stats.items(), key=lambda x: -x[1])))
    print(f"Events: {rep.event_count} (next 7 days: {rep.events_next7}); event sources ok with events: {ok_events}")
    print("\nPer city (places / non-OSM places / events 45 d / events 7 d):")
    zero = []
    for cid, row in sorted(rep.city_counts.items(), key=lambda kv: -kv[1]["places"]):
        print(f"  {cid:<18} {row['places']:>4} {row['curated']:>4} {row['events']:>5} {row['events7']:>4}")
        if row["events"] == 0:
            zero.append(cid)
    if zero:
        print(f"WARNING: no events for {len(zero)} cities: {', '.join(zero)}")
    print(f"cityId/address.city mismatches: {len(rep.city_mismatches)}")
    for m in rep.city_mismatches[:20]:
        print("  " + m)
    for n in rep.notes:
        print("note: " + n)
    print(f"Wrote {rep.out_path}")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="kiddoscout_pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build a region bundle")
    b.add_argument("--region", default="austin-tx")
    b.add_argument("--out", default="../site")
    b.add_argument("--previous", help="URL or path of the currently published bundle (per-source fallback)")
    b.add_argument("--offline", action="store_true", help="no network: cached OSM + curated places + recurring")
    b.add_argument("--only", help="fetch only this source id; others reuse --previous")
    b.add_argument("--fixtures", help="read every source from sample files in this directory")
    b.add_argument("--now", help="override the build time (ISO-8601), for tests")
    b.add_argument("--allow-regression", action="store_true",
                   help="publish even if places/events dropped sharply or < 4 event sources are ok")
    b.add_argument("--data-dir", help="alternate data directory (tests)")
    b.add_argument("--cache-dir", help="alternate cache directory (tests)")
    b.add_argument("--refresh-osm", action="store_true", help="query Overpass even if the previous OSM data is fresh")
    v = sub.add_parser("validate", help="validate a bundle file against the schema + business rules")
    v.add_argument("path")
    cp = sub.add_parser("check-picks", help="offline check of picks.json / recurring.json entries")
    cp.add_argument("--file", default=None, help="default: data/austin-tx/picks.json")
    args = ap.parse_args(argv)

    if args.cmd == "check-picks":
        from .build import DATA_DIR
        from .picks_check import run
        return run(args.file or os.path.join(DATA_DIR, "austin-tx", "picks.json"), DATA_DIR)

    if args.cmd == "validate":
        with open(args.path, encoding="utf-8") as f:
            errors = check_bundle(json.load(f))
        for e in errors:
            print(e)
        print("valid" if not errors else f"{len(errors)} error(s)")
        return 0 if not errors else 1

    extra = {}
    if args.data_dir:
        extra["data_dir"] = args.data_dir
    if args.cache_dir:
        extra["cache_dir"] = args.cache_dir
    try:
        rep = build_region(args.region, args.out, previous_url=args.previous, offline=args.offline, only=args.only,
                           fixtures=args.fixtures, now=parse_iso(args.now) if args.now else None,
                           refresh_osm=args.refresh_osm, allow_regression=args.allow_regression, **extra)
    except BuildError as e:
        print(f"BUILD FAILED: {e}", file=sys.stderr)
        return 2
    _print_report(rep)
    return 0
