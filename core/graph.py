"""The collection LangGraph — the deterministic spine.

load_config → search_index ⇄ (paginate / escalate) → snapshot_delta → fetch_detail
            → persist → enqueue_enrichment → END

Owns ALL control flow, gates, idempotency, and convergence. Transports/adapters/store/queue are
injected via contracts, so the spine is source- and city-agnostic. Resumable via a checkpointer.
"""
from __future__ import annotations

import time

from langgraph.graph import END, START, StateGraph

from .contracts import NotConnected, SourceAdapter, Store, Transport
from .config import load_city_config
from .schema import (Delta, DeltaKind, FetchMode, FetchStatus, FetchTask, ListingSnapshot)
from .state import CollectionState
from perception.client import EnrichmentQueue, enqueue_listing_enrichment

# escalation order for the transport tier when BLOCKED
_ESCALATION = {"http": "openclaw_transport", "openclaw_transport": None}


def build_collection_graph(
    *,
    adapter: SourceAdapter,
    transports: dict[str, Transport],
    store: Store,
    queue: EnrichmentQueue,
    download_images: bool = True,
):
    def _fetch(tier: str, task: FetchTask):
        t = transports.get(tier)
        if t is None:
            raise NotConnected(f"No transport registered for tier '{tier}'")
        return t.fetch(task)

    # ── load_config ──────────────────────────────────────────────────────
    def load_config(state: CollectionState) -> dict:
        cfg = load_city_config(state["source"], state["city"])
        cfg.update(state.get("cfg_overrides") or {})   # runtime smoke/limit overrides
        return {
            "city_cfg": cfg,
            "page_offset": 0,
            "empty_pages": 0,
            "blocked": False,
            "done_paginating": False,
            "transport_tier": cfg.get("transport_tier", "http"),
            "seen_active": set(),
        }

    # ── search_index (paginates; gates on empty pages / max pages / blocked) ──
    def search_index(state: CollectionState) -> dict:
        cfg = state["city_cfg"]
        offset = state["page_offset"]
        tier = state["transport_tier"]
        page_size = cfg.get("page_size", 120)
        max_pages = cfg.get("max_pages", 5)
        empty_threshold = cfg.get("empty_page_threshold", 1)

        urls = adapter.search_urls(cfg, offset)
        page_snaps: dict[str, ListingSnapshot] = {}
        errors: list[str] = []
        blocked = False
        for url in urls:
            task = FetchTask(task_id=f"{state['source']}-{state['city']}-{offset}",
                             source=state["source"], city=state["city"], url=url,
                             mode=FetchMode.TRANSPORT, page_offset=offset)
            try:
                result = _fetch(tier, task)
            except NotConnected as e:
                errors.append(f"transport '{tier}' not connected: {e}")
                blocked = True
                break
            if result.status == FetchStatus.BLOCKED:
                blocked = True
                errors.append(result.note or "blocked")
                break
            for s in adapter.parse_index(result, state["city"]):
                page_snaps[s.identity()] = s

        seen = set(state.get("seen_active", set())) | set(page_snaps.keys())

        # routing decision computed here; the edge fn just reads done_paginating/blocked
        done = False
        new_offset = offset
        empty = state["empty_pages"]
        if blocked:
            done = True  # router will try escalation before accepting this
        elif len(page_snaps) == 0:
            empty += 1
            if empty >= empty_threshold:
                done = True
        else:
            empty = 0
            new_offset = offset + page_size
            if (new_offset // page_size) >= max_pages:
                done = True

        return {
            "index_snapshots": list(page_snaps.values()),
            "seen_active": seen,
            "page_offset": new_offset,
            "empty_pages": empty,
            "blocked": blocked,
            "done_paginating": done,
            "errors": errors,
        }

    def route_after_search(state: CollectionState) -> str:
        if state.get("blocked"):
            nxt = _ESCALATION.get(state["transport_tier"])
            return "escalate" if nxt else "snapshot_delta"
        return "snapshot_delta" if state.get("done_paginating") else "search_index"

    # ── escalate transport tier (http → openclaw real browser), retry same offset ──
    def escalate(state: CollectionState) -> dict:
        nxt = _ESCALATION.get(state["transport_tier"])
        return {"transport_tier": nxt, "blocked": False, "done_paginating": False}

    # ── snapshot_delta — the historian: new / price_changed / updated / disappeared ──
    def snapshot_delta(state: CollectionState) -> dict:
        snaps = {s.identity(): s for s in state.get("index_snapshots", [])}
        deltas: list[Delta] = []
        to_detail: list[ListingSnapshot] = []
        for ident, snap in snaps.items():
            prev = store.last_snapshot(ident)
            if prev is None:
                deltas.append(Delta(kind=DeltaKind.NEW, identity=ident, snapshot=snap))
                to_detail.append(snap)
            elif snap.index_hash() != prev.index_hash():
                if snap.price != prev.price:
                    deltas.append(Delta(kind=DeltaKind.PRICE_CHANGED, identity=ident, snapshot=snap,
                                        prev_price=prev.price, new_price=snap.price))
                else:
                    deltas.append(Delta(kind=DeltaKind.UPDATED, identity=ident, snapshot=snap))
                to_detail.append(snap)
            # else: unchanged → idempotent no-op, never re-fetched

        # disappearance: was active, not seen this run → sold/withdrawn inference
        prev_active = store.active_identities(state["source"], state["city"])
        gone = prev_active - set(state.get("seen_active", set()))
        now = time.time()
        for ident in gone:
            deltas.append(Delta(kind=DeltaKind.DISAPPEARED, identity=ident,
                                note="not seen this run → sold/withdrawn"))
            store.mark_inactive(ident, now)

        return {"deltas": deltas, "detailed": [], "_to_detail": to_detail}  # _to_detail handed via state

    # snapshot_delta returns _to_detail in state for fetch_detail; declare it loosely
    def fetch_detail(state: CollectionState) -> dict:
        cfg = state["city_cfg"]
        tier = state["transport_tier"]
        to_detail = state.get("_to_detail", [])
        max_detail = cfg.get("max_detail")  # None = all
        # Prioritize the (expensive) detail-fetch budget toward likely hot-rod targets — the
        # cars that match Benny's criteria get detailed + persisted first (title-based taxonomy
        # score). Full system details everything; under a budget this surfaces the buy-list.
        try:
            from knowledge.taxonomy import get_taxonomy
            tax = get_taxonomy()
            to_detail = sorted(to_detail,
                               key=lambda s: tax.match(s.title or "", "", s.year)["score"],
                               reverse=True)
        except Exception:  # noqa - prioritization is best-effort, never blocks collection
            pass
        if max_detail is not None:
            to_detail = to_detail[:max_detail]
        detailed: list[ListingSnapshot] = []
        errors: list[str] = []
        for snap in to_detail:
            task = FetchTask(task_id=f"detail-{snap.identity()}", source=snap.source,
                             city=snap.city, url=adapter.detail_url(snap), mode=FetchMode.TRANSPORT)
            try:
                result = _fetch(tier, task)
            except NotConnected as e:
                errors.append(f"detail transport not connected: {e}")
                break
            if result.status != FetchStatus.OK:
                errors.append(f"detail {snap.identity()} status={result.status}")
                continue
            full = adapter.parse_detail(result, snap)
            detailed.append(full)
        return {"detailed": detailed, "errors": errors}

    # ── persist — bytes are truth (images downloaded + stored); snapshots + deltas written ──
    def persist(state: CollectionState) -> dict:
        for delta in state.get("deltas", []):
            store.record_delta(delta)
        image_refs: dict[str, list[tuple[str, str]]] = {}
        errors: list[str] = []
        for snap in state.get("detailed", []):
            refs: list[tuple[str, str]] = []
            if download_images and snap.image_urls:
                import httpx
                for url in snap.image_urls[: state["city_cfg"].get("max_images_per_listing", 8)]:
                    try:
                        data = httpx.get(url, timeout=20).content
                        ref = store.store_image_bytes(snap.identity(), url, data)
                        refs.append((url, ref))
                    except Exception as e:  # noqa
                        errors.append(f"image {url}: {e}")
            image_refs[snap.identity()] = refs
            store.write_snapshot(snap, snap.content_hash())
        return {"_image_refs": image_refs, "errors": errors}

    # ── enqueue_enrichment — hand off to the 4090 perception queue (async, never blocks) ──
    def enqueue_enrichment(state: CollectionState) -> dict:
        jobs: list[str] = []
        refs = state.get("_image_refs", {})
        for snap in state.get("detailed", []):
            jobs += enqueue_listing_enrichment(queue, snap, refs.get(snap.identity(), []))
        return {"enrichment_jobs": jobs}

    g = StateGraph(CollectionState)
    g.add_node("load_config", load_config)
    g.add_node("search_index", search_index)
    g.add_node("escalate", escalate)
    g.add_node("snapshot_delta", snapshot_delta)
    g.add_node("fetch_detail", fetch_detail)
    g.add_node("persist", persist)
    g.add_node("enqueue_enrichment", enqueue_enrichment)

    g.add_edge(START, "load_config")
    g.add_edge("load_config", "search_index")
    g.add_conditional_edges("search_index", route_after_search,
                            {"search_index": "search_index", "escalate": "escalate",
                             "snapshot_delta": "snapshot_delta"})
    g.add_edge("escalate", "search_index")
    g.add_edge("snapshot_delta", "fetch_detail")
    g.add_edge("fetch_detail", "persist")
    g.add_edge("persist", "enqueue_enrichment")
    g.add_edge("enqueue_enrichment", END)
    return g
