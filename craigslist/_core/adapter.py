"""Craigslist source adapter. One engine, shared across all CL cities (inherit & override).

Builds search URLs from city config (subdomain, categories, criteria), delegates HTML→snapshot to
the deterministic parser, and reports PARSE_FAIL when an OK page yields nothing parseable (markup
drift → graph escalates to agentic self-heal).
"""
from __future__ import annotations

from urllib.parse import urlencode

from core.contracts import SourceAdapter
from core.schema import FetchResult, FetchStatus, ListingSnapshot
from . import parser


class CraigslistAdapter(SourceAdapter):
    source = "craigslist"

    def search_urls(self, city_cfg: dict, page_offset: int) -> list[str]:
        sub = city_cfg["subdomain"]
        urls = []
        for category in city_cfg.get("categories", ["cto"]):
            params = {"s": page_offset}
            if city_cfg.get("query"):
                params["query"] = city_cfg["query"]
            if city_cfg.get("has_image", True):
                params["hasPic"] = 1
            if city_cfg.get("min_price") is not None:
                params["min_price"] = city_cfg["min_price"]
            if city_cfg.get("max_price") is not None:
                params["max_price"] = city_cfg["max_price"]
            urls.append(f"https://{sub}.craigslist.org/search/{category}?{urlencode(params)}")
        return urls

    def parse_index(self, result: FetchResult, city: str) -> list[ListingSnapshot]:
        if result.status != FetchStatus.OK or not result.raw:
            return []
        return parser.parse_index(result.raw, self.source, city)

    def detail_url(self, snapshot: ListingSnapshot) -> str:
        return snapshot.url

    def parse_detail(self, result: FetchResult, snapshot: ListingSnapshot) -> ListingSnapshot:
        if result.status != FetchStatus.OK or not result.raw:
            return snapshot
        return parser.parse_detail(result.raw, snapshot)
