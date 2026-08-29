"""FastAPI read-model seam — the contract between the Mongo backend and the Flutter client.

Serves ONLY read-models the spine produces (stats, listings + taxonomy match, image bytes). The
client never touches Mongo/the graph directly, so the LangGraph-first / OpenClaw-browser-only rules
are unaffected. Images are proxied from GridFS so the app shows photos even after CL posts expire.

Run: uvicorn api.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import gridfs
import pymongo
from bson import ObjectId
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from knowledge.taxonomy import get_taxonomy  # noqa: E402

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017")
app = FastAPI(title="Hotrod Aggregator API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_db = pymongo.MongoClient(MONGO_URI, serverSelectionTimeoutMS=4000)["hotrod"]
_fs = gridfs.GridFS(_db, collection="images")
_tax = get_taxonomy()

# ---- read-model TTL cache ----------------------------------------------------------------------
# /stats and /listings recompute the taxonomy match over the whole collection on every call. The
# Flutter dashboard polls every ~20s, so without a cache a single worker spends most of its time
# re-deriving an answer that hasn't changed (the collector only writes in batches). A short TTL
# cache makes repeated polls instant and frees the worker to serve image bytes — which is what was
# pushing /listings past the client's timeout and surfacing "cannot reach API".
_CACHE_TTL = float(os.environ.get("READMODEL_TTL", "30"))
_cache: dict = {}
_cache_lock = threading.Lock()


def _cached(key, producer):
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]
    val = producer()  # computed outside the lock so a slow rebuild never serializes all requests
    with _cache_lock:
        _cache[key] = (time.monotonic(), val)
    return val


def _ident(s: dict) -> str:
    return f"{s.get('source')}:{s.get('city')}:{s.get('post_id')}"


def _image_map(idents: list[str]) -> dict[str, list[str]]:
    """One batched GridFS-files query for all identities (replaces the per-listing N+1 lookup)."""
    out: dict[str, list[str]] = {}
    if not idents:
        return out
    for f in _db["images.files"].find({"identity": {"$in": idents}}, {"_id": 1, "identity": 1}):
        bucket = out.setdefault(f["identity"], [])
        if len(bucket) < 12:
            bucket.append(str(f["_id"]))
    return out


def _gridfs_id(ref: str | None) -> str | None:
    """A persist-time image ref is 'gridfs://<oid>'. Return the bare oid for the image route."""
    if ref and ref.startswith("gridfs://"):
        return ref.split("://", 1)[1]
    return None


def _enrich(doc: dict, img_map: dict[str, list[str]] | None = None) -> dict:
    """Attach the explainable taxonomy match so the UI can show target/score per listing."""
    s = doc.get("snapshot", {})
    m = _tax.match(s.get("title", ""), s.get("body_text", "") or "", s.get("year"))
    # image refs: head stores image_urls; the GridFS oids live on images.files by identity
    ident = _ident(s)
    if img_map is not None:
        img_oids = img_map.get(ident, [])
    else:
        img_oids = [str(f["_id"]) for f in _db["images.files"].find({"identity": ident}, {"_id": 1}).limit(12)]
    return {
        "identity": ident,
        "post_id": s.get("post_id"),
        "title": s.get("title"),
        "price": s.get("price"),
        "year": s.get("year"),
        "odometer": s.get("odometer"),
        "title_status": s.get("title_status"),
        "url": s.get("url"),
        "source": s.get("source"),
        "neighborhood": s.get("neighborhood"),
        "city": s.get("city"),
        "posted_at": s.get("posted_at"),
        "active": doc.get("active", True),
        "image_oids": img_oids,
        "image_url_count": len(s.get("image_urls", []) or []),
        "match": {"is_target": m["is_target"], "score": m["score"],
                  "model_hit": m["model_hit"], "modern_namesake": m["modern_namesake"],
                  "strong": m["strong"], "deal_signals": m["deal_signals"]},
    }


@app.get("/stats")
def stats():
    def _build():
        deltas = {d["_id"]: d["n"] for d in _db.deltas.aggregate(
            [{"$group": {"_id": "$kind", "n": {"$sum": 1}}}])}
        files = list(_db["images.files"].find({}, {"length": 1}))
        heads = list(_db.listings_head.find({}, {"snapshot.title": 1, "snapshot.body_text": 1,
                                                 "snapshot.year": 1}))
        targets = sum(1 for h in heads
                      if _tax.match(h.get("snapshot", {}).get("title", ""),
                                    h.get("snapshot", {}).get("body_text", "") or "",
                                    h.get("snapshot", {}).get("year"))["is_target"])
        return {
            "listings": _db.listings_head.count_documents({}),
            "active": _db.listings_head.count_documents({"active": True}),
            "history_rows": _db.listings_history.count_documents({}),
            "deltas": deltas,
            "images": len(files),
            "image_mb": round(sum(f.get("length", 0) for f in files) / 1024 / 1024, 2),
            "targets": targets,
        }

    return _cached("stats", _build)


@app.get("/listings")
def listings(limit: int = Query(120, le=500), offset: int = 0, targets_only: bool = False,
             status: str = Query("active"), sort: str = Query("score")):
    """status: active (For Sale) | inactive (Sold/withdrawn comps) | all.
    sort: score (hot-rod targets first — the buy-list view) | price_desc | price_asc | recent."""
    def _build():
        q = {} if status == "all" else {"active": status == "active"}
        docs = list(_db.listings_head.find(q).sort("last_seen", -1).skip(offset).limit(1000))
        img_map = _image_map([_ident(d.get("snapshot", {})) for d in docs])  # one query, not N
        out = []
        for doc in docs:
            e = _enrich(doc, img_map)
            if targets_only and not e["match"]["is_target"]:
                continue
            out.append(e)
        if sort == "score":
            out.sort(key=lambda e: (e["match"]["score"], e["price"] or 0), reverse=True)
        elif sort in ("price_desc", "price_asc"):
            # priced listings sorted; those with no price always sink to the bottom (not treated as $0)
            priced = sorted((e for e in out if e["price"] is not None),
                            key=lambda e: e["price"], reverse=(sort == "price_desc"))
            out = priced + [e for e in out if e["price"] is None]
        return {"count": len(out[:limit]), "listings": out[:limit]}

    return _cached(("listings", status, sort, targets_only, limit, offset), _build)


@app.get("/image/{oid}")
def image(oid: str):
    try:
        data = _fs.get(ObjectId(oid)).read()
    except Exception:  # noqa
        raise HTTPException(404, "image not found")
    return Response(content=data, media_type="image/jpeg")


@app.on_event("startup")
def _warm_cache():
    """Fill the read-model cache in the background so the first dashboard poll is already warm
    (the cold stats build is ~6s; we never want a real user request to pay that)."""
    def go():
        try:
            stats()
            listings(limit=300, status="active", sort="score", targets_only=False)
            listings(limit=200, status="active", sort="score", targets_only=True)
        except Exception:  # noqa - warmup is best-effort; never block startup
            pass
    threading.Thread(target=go, daemon=True).start()


@app.get("/health")
def health():
    try:
        _db.command("ping")
        return {"ok": True, "mongo": True}
    except Exception as e:  # noqa
        return {"ok": False, "mongo": False, "error": str(e)}
