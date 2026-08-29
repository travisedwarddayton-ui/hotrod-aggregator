"""Perception-service client (the 4090 seam).

The graph never blocks on the GPU. It ENQUEUES enrichment jobs (real, durable on disk) onto a
model-aware queue; the perception microservice (P4) drains them batched-by-model with on-demand
model swaps. Here we implement the enqueue side honestly. The consumer (embed/VLM on the 4090)
is a separate microservice, not part of this build — calling it now fails closed.
"""
from __future__ import annotations

import json
import time
from enum import Enum
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


class JobKind(str, Enum):
    VLM_EXTRACT = "vlm_extract"     # photo → structured build spec  → Mongo entity
    EMBED_IMAGE = "embed_image"     # car photo → vector             → LanceDB
    EMBED_TEXT = "embed_text"       # spec-text/criteria → vector    → LanceDB


class EnrichmentQueue:
    """Real, durable, model-aware queue. One file per JobKind so the perception service can drain
    grouped by model → one swap per drain (not per listing)."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else REPO / "data" / "queue"
        self.root.mkdir(parents=True, exist_ok=True)

    def enqueue(self, kind: JobKind, identity: str, payload: dict) -> str:
        job_id = f"{kind.value}:{identity}:{int(time.time()*1000)}"
        rec = {"job_id": job_id, "kind": kind.value, "identity": identity,
               "payload": payload, "enqueued_at": time.time(), "status": "pending"}
        with (self.root / f"{kind.value}.jsonl").open("a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        return job_id

    def pending_counts(self) -> dict:
        counts = {}
        for kind in JobKind:
            p = self.root / f"{kind.value}.jsonl"
            counts[kind.value] = sum(1 for _ in p.open()) if p.exists() else 0
        return counts


def enqueue_listing_enrichment(queue: EnrichmentQueue, snapshot, image_ref_pairs: list[tuple[str, str]]) -> list[str]:
    """Enqueue the enrichment a freshly-persisted listing needs. Returns job ids."""
    jobs = []
    ident = snapshot.identity()
    # text embed of the spec/body (for fuzzy-criteria semantic match)
    jobs.append(queue.enqueue(JobKind.EMBED_TEXT, ident,
                              {"text": f"{snapshot.title}\n{snapshot.body_text}"}))
    for url, ref in image_ref_pairs:
        # VLM build-spec extraction + image embedding per photo
        jobs.append(queue.enqueue(JobKind.VLM_EXTRACT, ident, {"image_ref": ref, "url": url}))
        jobs.append(queue.enqueue(JobKind.EMBED_IMAGE, ident, {"image_ref": ref, "url": url}))
    return jobs
