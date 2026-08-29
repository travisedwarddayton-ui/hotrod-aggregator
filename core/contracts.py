"""Abstract contracts — the modularity seams.

The spine depends only on these interfaces. Source modules implement SourceAdapter;
transport tiers implement Transport; persistence implements Store. Swapping any
implementation never touches the graph.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from .schema import Delta, FetchResult, FetchTask, ListingSnapshot


class NotConnected(RuntimeError):
    """Raised by an honest boundary that is not yet wired (no fake fallback).
    The graph treats this as a hard, visible stop — never as a silent success."""


class Transport(ABC):
    """Gets a page past the network/anti-bot layer. Knows nothing about the source's HTML."""

    name: str = "transport"

    @abstractmethod
    def fetch(self, task: FetchTask) -> FetchResult:
        ...


class SourceAdapter(ABC):
    """One per source. Builds search URLs, parses raw → ListingSnapshot, fetches detail.
    Deterministic: same input → same output (the determinism boundary lives here + the hash)."""

    source: str = "source"

    @abstractmethod
    def search_urls(self, city_cfg: dict, page_offset: int) -> list[str]:
        ...

    @abstractmethod
    def parse_index(self, result: FetchResult, city: str) -> list[ListingSnapshot]:
        """Raw search-page HTML → light snapshots (id, url, title, price)."""

    @abstractmethod
    def detail_url(self, snapshot: ListingSnapshot) -> str:
        ...

    @abstractmethod
    def parse_detail(self, result: FetchResult, snapshot: ListingSnapshot) -> ListingSnapshot:
        """Merge full detail (body, images, attrs) into the snapshot."""


class Store(ABC):
    """System of record. MongoStore (production) and LocalStore (dev, real disk) both implement this."""

    @abstractmethod
    def last_snapshot(self, identity: str) -> Optional[ListingSnapshot]:
        ...

    @abstractmethod
    def active_identities(self, source: str, city: str) -> set[str]:
        ...

    @abstractmethod
    def write_snapshot(self, snap: ListingSnapshot, content_hash: str) -> None:
        ...

    @abstractmethod
    def record_delta(self, delta: Delta) -> None:
        ...

    @abstractmethod
    def mark_inactive(self, identity: str, fetched_at: float) -> None:
        ...

    @abstractmethod
    def store_image_bytes(self, identity: str, url: str, data: bytes) -> str:
        """Persist image bytes (GridFS in prod). Returns a storage id. Source expires → keep bytes."""
