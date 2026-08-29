"""Entrypoint: run the collection graph for one (source, city). Defaults to craigslist/portland.

Usage:
  python run_portland.py                      # full run (config-driven limits)
  python run_portland.py --max-pages 1 --max-detail 3   # bounded smoke run
  python run_portland.py --no-images          # skip image byte download

This drives REAL collection against live Craigslist via the http transport and persists REAL
scraped data to data/store (LocalStore). No mocks. If Craigslist blocks the http tier, the graph
escalates to the OpenClaw transport, which is an honest not-connected stop until P3.
"""
from __future__ import annotations

import argparse
import json

from langgraph.checkpoint.memory import MemorySaver

from core.graph import build_collection_graph
from core.store import LocalStore, MongoStore
from perception.client import EnrichmentQueue
from registry import get_adapter
from transports.http_transport import HttpTransport
from transports.openclaw_transport import OpenClawTransport


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="craigslist")
    ap.add_argument("--city", default="portland")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--max-detail", type=int, default=None)
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--store", choices=["local", "mongo"], default="local")
    ap.add_argument("--mongo-uri", default="mongodb://localhost:27017")
    args = ap.parse_args()

    adapter = get_adapter(args.source)
    transports = {"http": HttpTransport(), "openclaw_transport": OpenClawTransport()}
    store = MongoStore(uri=args.mongo_uri) if args.store == "mongo" else LocalStore()
    print(f"store: {type(store).__name__}")
    queue = EnrichmentQueue()

    graph = build_collection_graph(adapter=adapter, transports=transports, store=store,
                                   queue=queue, download_images=not args.no_images).compile(
        checkpointer=MemorySaver())

    cfg_overrides = {}
    if args.max_pages is not None:
        cfg_overrides["max_pages"] = args.max_pages
    if args.max_detail is not None:
        cfg_overrides["max_detail"] = args.max_detail

    initial = {"source": args.source, "city": args.city, "cfg_overrides": cfg_overrides}
    cfg = {"configurable": {"thread_id": f"{args.source}:{args.city}"}}
    final = graph.invoke(initial, cfg)

    deltas = final.get("deltas", [])
    kinds: dict[str, int] = {}
    for d in deltas:
        k = d.kind.value if hasattr(d.kind, "value") else d["kind"]
        kinds[k] = kinds.get(k, 0) + 1

    print("\n========== RUN SUMMARY ==========")
    print(f"source/city      : {args.source}/{args.city}")
    print(f"index snapshots  : {len(final.get('index_snapshots', []))}")
    print(f"deltas           : {len(deltas)}  {json.dumps(kinds)}")
    print(f"detailed fetched : {len(final.get('detailed', []))}")
    print(f"enrichment jobs  : {len(final.get('enrichment_jobs', []))}")
    print(f"pending queue    : {json.dumps(queue.pending_counts())}")
    errs = final.get("errors", [])
    print(f"errors           : {len(errs)}")
    for e in errs[:8]:
        print(f"   - {e}")
    sample = final.get("detailed", [])[:3]
    if sample:
        print("\n--- sample detailed listings ---")
        for s in sample:
            print(f"   [{s.post_id}] {s.year or '----'} {s.title[:60]!r} "
                  f"${s.price}  imgs={len(s.image_urls)}")
    print("=================================\n")


if __name__ == "__main__":
    main()
