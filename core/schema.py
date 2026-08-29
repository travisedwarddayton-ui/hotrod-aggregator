"""Canonical data models — the determinism boundary's contract.

Every result from any source/transport is validated into these models, content-hashed,
and only then allowed to touch the store. Stochastic in, deterministic out.
"""
from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


# ─────────────────────────── transport contract ───────────────────────────

class FetchMode(str, Enum):
    TRANSPORT = "transport"   # render/return raw; deterministic parser extracts graph-side
    AGENTIC = "agentic"       # OpenClaw LLM reads contextually, returns schema-valid fields


class FetchStatus(str, Enum):
    OK = "ok"
    BLOCKED = "blocked"       # anti-bot / rate-limit → graph escalates transport tier
    PARSE_FAIL = "parse_fail" # site redesign → graph escalates to agentic + flags repair
    EMPTY = "empty"           # no results (pagination exhausted)
    ERROR = "error"


class FetchTask(BaseModel):
    """LangGraph → transport worker. Idempotency key = task_id."""
    task_id: str
    source: str
    city: str
    url: str
    mode: FetchMode = FetchMode.TRANSPORT
    page_offset: int = 0
    worker_hint: Optional[str] = None      # pin to a city's identity pool (OpenClaw)
    vpn_profile: Optional[str] = None      # egress-IP binding; transport applies it (P3 pool/cooldown)
    max_seconds: int = 30


class FetchResult(BaseModel):
    """Transport worker → LangGraph."""
    task_id: str
    status: FetchStatus
    final_url: Optional[str] = None
    raw: Optional[str] = None              # rendered HTML (transport mode)
    listings: list["ListingSnapshot"] = Field(default_factory=list)  # agentic mode / parsed
    fetched_at: float = 0.0
    worker_id: Optional[str] = None
    note: Optional[str] = None


# ─────────────────────────── canonical listing ───────────────────────────

class ListingSnapshot(BaseModel):
    """One observation of one listing at one poll. The unit the snapshot/delta node diffs.

    Build-state fields are first-class because that is what the comps engine prices and what
    the buyer's deal-score keys on. Most are filled from text now; enriched by the VLM later.
    """
    source: str
    city: str
    post_id: str
    url: str
    title: str = ""
    price: Optional[int] = None

    # vehicle identity
    year: Optional[int] = None
    make: Optional[str] = None
    model: Optional[str] = None
    trim: Optional[str] = None
    odometer: Optional[int] = None
    vin: Optional[str] = None
    title_status: Optional[str] = None

    # build state (VLM-enriched downstream)
    engine: Optional[str] = None
    drivetrain: Optional[str] = None
    suspension: Optional[str] = None
    wheels: Optional[str] = None
    paint_condition: Optional[str] = None
    completion_pct: Optional[int] = None

    body_text: str = ""
    image_urls: list[str] = Field(default_factory=list)
    neighborhood: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    posted_at: Optional[str] = None
    fetched_at: float = 0.0

    def identity(self) -> str:
        return f"{self.source}:{self.city}:{self.post_id}"

    def index_hash(self) -> str:
        """Change-detection hash over INDEX-level fields only (title, price). Stable whether the
        snapshot is index-level or detail-level → re-observing an unchanged post is idempotent.
        This is what snapshot_delta compares; price changes still surface (price is included)."""
        payload = {"title": self.title, "price": self.price}
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def content_hash(self) -> str:
        """Full hash incl. detail fields (body, images, odometer) — versioning/history granularity."""
        payload = {
            "title": self.title, "price": self.price, "body_text": self.body_text,
            "image_urls": sorted(self.image_urls), "odometer": self.odometer,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


class DeltaKind(str, Enum):
    NEW = "new"
    PRICE_CHANGED = "price_changed"
    UPDATED = "updated"               # other content changed
    DISAPPEARED = "disappeared"       # gone since last poll → sold/withdrawn inference


class Delta(BaseModel):
    kind: DeltaKind
    identity: str
    snapshot: Optional[ListingSnapshot] = None
    prev_price: Optional[int] = None
    new_price: Optional[int] = None
    note: Optional[str] = None


FetchResult.model_rebuild()
