"""The LangGraph state object. Plain TypedDict — the graph threads this through nodes."""
from __future__ import annotations

from typing import Annotated, Optional, TypedDict

from .schema import Delta, ListingSnapshot


def _extend(a: list, b: list) -> list:
    return (a or []) + (b or [])


class CollectionState(TypedDict, total=False):
    # inputs
    source: str
    city: str
    city_cfg: dict
    cfg_overrides: dict        # optional runtime overrides merged into city_cfg (smoke/limits)

    # pagination loop
    page_offset: int
    empty_pages: int
    blocked: bool
    transport_tier: str            # "http" | "openclaw_transport" | "openclaw_agentic"

    # accumulators (reducers append across pagination loop)
    index_snapshots: Annotated[list[ListingSnapshot], _extend]
    deltas: Annotated[list[Delta], _extend]
    detailed: Annotated[list[ListingSnapshot], _extend]
    enrichment_jobs: Annotated[list[str], _extend]

    # bookkeeping
    seen_active: set            # identities seen this run (for disappearance detection)
    errors: Annotated[list[str], _extend]
    done_paginating: bool

    # intra-graph handoffs (overwrite semantics)
    _to_detail: list[ListingSnapshot]   # snapshot_delta → fetch_detail
    _image_refs: dict                   # persist → enqueue_enrichment
