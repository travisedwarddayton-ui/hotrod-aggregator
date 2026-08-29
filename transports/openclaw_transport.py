"""OpenClaw real-browser transport — the anti-block escalation tier (P3).

Per the hard rules, OpenClaw operates a real browser ONLY to fetch data — it is the residential-
looking transport that beats datacenter-IP blocking. In `transport` mode it renders the page and
returns raw HTML for the deterministic parser; in `agentic` mode (Facebook Marketplace, self-heal)
its LLM returns schema-valid fields.

OpenClaw is cloned at /mnt/projects/dev/OpenClaw. Wiring the programmatic control surface
(CLI vs local API vs MCP — verify against its docs) is a P3 deliverable. Until then this fails
closed: it raises NotConnected. It NEVER returns fake listings.
"""
from __future__ import annotations

from core.contracts import NotConnected, Transport
from core.schema import FetchResult, FetchTask


class OpenClawTransport(Transport):
    name = "openclaw_transport"

    def __init__(self, openclaw_root: str = "/mnt/projects/dev/OpenClaw"):
        self.openclaw_root = openclaw_root

    def fetch(self, task: FetchTask) -> FetchResult:
        raise NotConnected(
            "OpenClawTransport is a P3 deliverable. The OpenClaw control surface is not yet wired "
            f"(repo present at {self.openclaw_root}). The graph reaches here only when the http tier "
            "is BLOCKED; until P3 that is an explicit, visible stop — not a fake fallback."
        )
