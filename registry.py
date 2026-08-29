"""Source registry — maps a source name to its adapter. Adding a source = one line here + its module."""
from __future__ import annotations

from core.contracts import SourceAdapter
from craigslist._core.adapter import CraigslistAdapter

_ADAPTERS = {
    "craigslist": CraigslistAdapter,
    # "facebook_marketplace": FacebookMarketplaceAdapter,   # P6
}


def get_adapter(source: str) -> SourceAdapter:
    if source not in _ADAPTERS:
        raise KeyError(f"No adapter registered for source '{source}'. Known: {list(_ADAPTERS)}")
    return _ADAPTERS[source]()
