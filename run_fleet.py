"""Fleet runner — drive the collection graph across MANY (source, city) pairs in one sweep.

Same deterministic LangGraph spine as run_portland.py, fanned out over every configured city
(default: the whole West Coast — all CA/OR/WA Craigslist sites). City-as-data: the cities come
from craigslist/cities/*/city.yaml, so "expand coverage" = add a config, never touch this file.

Usage:
  python run_fleet.py                          # all configured cities, config-driven limits
  python run_fleet.py --state CA,OR            # only those states
  python run_fleet.py --cities seattle,sfbay   # explicit subset
  python run_fleet.py --max-pages 1 --max-detail 5   # bounded smoke across the fleet
  python run_fleet.py --store mongo            # production persistence

Design notes (honest):
- ONE HttpTransport instance is shared across all cities, so its throttle is a GLOBAL rate limit on
  our single egress IP — the polite, low-block path. Concurrency is intentionally NOT the default:
  hammering 48 cities in parallel from one datacenter IP is the fast way to get range-blocked.
- Anti-block escalation (http -> OpenClaw real browser) is a P3 deliverable and currently fails
  closed. So at fleet scale some cities WILL likely be BLOCKED on the http tier; that is recorded
  honestly per city and the sweep continues — it never fakes results and never aborts the fleet.
- Idempotent: the store keys on (source, post_id, content_hash), so re-running the whole sweep
  writes nothing new for unchanged posts — safe to re-run / cron on a cadence.
- 2nd-4090 / VPN-pool unlock (deferred): a pool of egress IPs (one per worker) would let this fan
  out concurrently and safely — turning a ~minutes-per-pass single-IP sweep into a parallel one.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import yaml
from langgraph.checkpoint.memory import MemorySaver

from core.config import REPO
from core.graph import build_collection_graph
from core.store import LocalStore, MongoStore
from perception.client import EnrichmentQueue
from registry import get_adapter
from transports.http_transport import HttpTransport
from transports.openclaw_transport import OpenClawTransport


def discover_cities(source: str) -> list[dict]:
    """Every configured city for a source = craigslist/cities/<city>/city.yaml (city-as-data)."""
    out = []
    for f in sorted((REPO / source / "cities").glob("*/city.yaml")):
        cfg = yaml.safe_load(f.read_text()) or {}
        out.append({"city": f.parent.name, "state": cfg.get("state"),
                    "subdomain": cfg.get("subdomain", f.parent.name)})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="craigslist")
    ap.add_argument("--cities", default=None, help="comma list of city dir names; default = all")
    ap.add_argument("--state", default=None, help="comma list of states e.g. CA,OR,WA")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--max-detail", type=int, default=None)
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--interval", type=float, default=3.0,
                    help="global min seconds between http fetches (single-IP politeness)")
    ap.add_argument("--store", choices=["local", "mongo"], default="local")
    ap.add_argument("--mongo-uri", default="mongodb://localhost:27017")
    args = ap.parse_args()

    cities = discover_cities(args.source)
    if args.state:
        want = {s.strip().upper() for s in args.state.split(",")}
        cities = [c for c in cities if (c["state"] or "").upper() in want]
    if args.cities:
        want = {c.strip() for c in args.cities.split(",")}
        cities = [c for c in cities if c["city"] in want]
    if not cities:
        raise SystemExit("no cities matched the filter")

    adapter = get_adapter(args.source)
    # shared transports → the http throttle is a GLOBAL single-IP rate limit across the whole sweep
    transports = {"http": HttpTransport(min_interval=args.interval),
                  "openclaw_transport": OpenClawTransport()}
    store = MongoStore(uri=args.mongo_uri) if args.store == "mongo" else LocalStore()
    queue = EnrichmentQueue()
    graph = build_collection_graph(adapter=adapter, transports=transports, store=store,
                                   queue=queue, download_images=not args.no_images).compile(
        checkpointer=MemorySaver())

    overrides = {}
    if args.max_pages is not None:
        overrides["max_pages"] = args.max_pages
    if args.max_detail is not None:
        overrides["max_detail"] = args.max_detail

    print(f"FLEET: {len(cities)} cities · source={args.source} · store={type(store).__name__} "
          f"· interval={args.interval}s · limits={overrides or 'config-driven'}")
    print("=" * 78)
    t0 = time.time()
    results = []
    for i, c in enumerate(cities, 1):
        initial = {"source": args.source, "city": c["city"], "cfg_overrides": dict(overrides)}
        cfg = {"configurable": {"thread_id": f"{args.source}:{c['city']}"}}
        row = {"city": c["city"], "state": c["state"]}
        try:
            final = graph.invoke(initial, cfg)
            deltas = final.get("deltas", [])
            new = sum(1 for d in deltas if (getattr(d, "kind", None) and d.kind.value == "new"))
            errs = final.get("errors", [])
            blocked = any("block" in e.lower() or "not connected" in e.lower() for e in errs)
            row.update(snaps=len(final.get("index_snapshots", [])), new=new,
                       detailed=len(final.get("detailed", [])),
                       jobs=len(final.get("enrichment_jobs", [])),
                       status="BLOCKED" if blocked else "ok", err=errs[0] if errs else "")
        except Exception as e:  # noqa - one city must never kill the fleet
            row.update(snaps=0, new=0, detailed=0, jobs=0, status="ERROR", err=str(e)[:80])
        results.append(row)
        print(f"[{i:>2}/{len(cities)}] {c['city']:<14} {c['state'] or '--':<3} "
              f"snaps={row['snaps']:<4} new={row['new']:<4} detail={row['detailed']:<4} "
              f"{row['status']}{('  '+row['err'][:50]) if row['err'] else ''}")

    ok = [r for r in results if r["status"] == "ok"]
    blk = [r for r in results if r["status"] == "BLOCKED"]
    err = [r for r in results if r["status"] == "ERROR"]
    print("=" * 78)
    print(f"DONE in {time.time()-t0:.0f}s · cities ok={len(ok)} blocked={len(blk)} error={len(err)}")
    print(f"total: snaps={sum(r['snaps'] for r in results)} "
          f"new={sum(r['new'] for r in results)} detailed={sum(r['detailed'] for r in results)} "
          f"enrichment_jobs={sum(r['jobs'] for r in results)}")
    if blk:
        print(f"blocked cities (http tier; need P3 OpenClaw/VPN): {[r['city'] for r in blk]}")
    if err:
        print(f"errored cities: {[(r['city'], r['err']) for r in err]}")
    Path("data").mkdir(exist_ok=True)
    Path("data/fleet_last_run.json").write_text(json.dumps(results, indent=2, default=str))


if __name__ == "__main__":
    main()
