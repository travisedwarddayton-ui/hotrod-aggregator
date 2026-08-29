"""Persistence implementations behind the Store contract.

- LocalStore: REAL durable persistence to disk (JSONL snapshots/deltas + image bytes on the
  filesystem). Not a mock — it stores real scraped data. Used for dev / P1 verification.
- MongoStore: production target (Mongo + GridFS). Honest NotConnected until P2 wires it; it does
  NOT fake success.

Both honor the same principle: bytes are truth and durable; LanceDB (later) is a derived index.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .contracts import NotConnected, Store
from .schema import Delta, ListingSnapshot

REPO = Path(__file__).resolve().parent.parent


class LocalStore(Store):
    """Real disk-backed store. Durable, inspectable, honest. System of record for dev."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else REPO / "data" / "store"
        self.snap_dir = self.root / "snapshots"
        self.delta_dir = self.root / "deltas"
        self.img_dir = self.root / "images"
        for d in (self.snap_dir, self.delta_dir, self.img_dir):
            d.mkdir(parents=True, exist_ok=True)

    # --- index used for delta detection (head cache of latest snapshot per identity) ---
    def _head_path(self, source: str, city: str) -> Path:
        p = self.snap_dir / source / city
        p.mkdir(parents=True, exist_ok=True)
        return p / "_head.json"

    def _load_head(self, source: str, city: str) -> dict:
        p = self._head_path(source, city)
        return json.loads(p.read_text()) if p.exists() else {}

    def _save_head(self, source: str, city: str, head: dict) -> None:
        self._head_path(source, city).write_text(json.dumps(head, default=str))

    def last_snapshot(self, identity: str) -> Optional[ListingSnapshot]:
        source, city, _ = identity.split(":", 2)
        head = self._load_head(source, city)
        rec = head.get(identity)
        if not rec:
            return None
        return ListingSnapshot.model_validate(rec["snapshot"])

    def active_identities(self, source: str, city: str) -> set[str]:
        head = self._load_head(source, city)
        return {k for k, v in head.items() if v.get("active", True)}

    def write_snapshot(self, snap: ListingSnapshot, content_hash: str) -> None:
        # append-only history (time-series) ...
        hist = self.snap_dir / snap.source / snap.city / "history.jsonl"
        hist.parent.mkdir(parents=True, exist_ok=True)
        with hist.open("a") as f:
            f.write(json.dumps({"hash": content_hash, "snapshot": snap.model_dump()}, default=str) + "\n")
        # ... and update head cache
        head = self._load_head(snap.source, snap.city)
        head[snap.identity()] = {"hash": content_hash, "active": True,
                                 "snapshot": snap.model_dump(),
                                 "last_seen": snap.fetched_at}
        self._save_head(snap.source, snap.city, head)

    def record_delta(self, delta: Delta) -> None:
        ident = delta.identity
        source, city, _ = ident.split(":", 2)
        path = self.delta_dir / source / city
        path.mkdir(parents=True, exist_ok=True)
        with (path / "deltas.jsonl").open("a") as f:
            f.write(json.dumps(delta.model_dump(), default=str) + "\n")

    def mark_inactive(self, identity: str, fetched_at: float) -> None:
        source, city, _ = identity.split(":", 2)
        head = self._load_head(source, city)
        if identity in head:
            head[identity]["active"] = False
            head[identity]["inactive_at"] = fetched_at
            self._save_head(source, city, head)

    def store_image_bytes(self, identity: str, url: str, data: bytes) -> str:
        import hashlib
        key = hashlib.sha256(f"{identity}|{url}".encode()).hexdigest()[:24]
        out = self.img_dir / f"{key}.bin"
        out.write_bytes(data)
        return f"local://{out.relative_to(self.root)}"


class MongoStore(Store):
    """Production store: MongoDB system-of-record + GridFS for image bytes (P2).

    Collections:
      listings_head     _id=identity, head cache {source,city,hash,active,snapshot,last_seen}
      listings_history  append-only time-series {identity,hash,snapshot,ts}
      deltas            {kind,identity,...}  the new/price_changed/disappeared log
      images (GridFS)   raw image bytes (durable; CL posts expire in 7 days)

    Fails closed: if pymongo is missing or Mongo is unreachable, raises NotConnected — never fakes.
    """

    def __init__(self, uri: str = "mongodb://localhost:27017", db: str = "hotrod"):
        try:
            import pymongo
            import gridfs
        except ImportError as e:
            raise NotConnected("MongoStore requires pymongo. `pip install pymongo`.") from e
        try:
            self._client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=4000)
            self._client.admin.command("ping")          # verify reachable, else fail closed
        except Exception as e:  # noqa
            raise NotConnected(f"MongoDB not reachable at {uri}: {e}") from e
        self.db = self._client[db]
        self.head = self.db["listings_head"]
        self.history = self.db["listings_history"]
        self.deltas_c = self.db["deltas"]
        self.fs = gridfs.GridFS(self.db, collection="images")
        self.head.create_index([("source", 1), ("city", 1), ("active", 1)])
        self.history.create_index([("identity", 1)])
        self.deltas_c.create_index([("identity", 1)])

    def last_snapshot(self, identity: str) -> Optional[ListingSnapshot]:
        doc = self.head.find_one({"_id": identity})
        return ListingSnapshot.model_validate(doc["snapshot"]) if doc else None

    def active_identities(self, source: str, city: str) -> set[str]:
        return set(self.head.distinct("_id", {"source": source, "city": city, "active": True}))

    def write_snapshot(self, snap: ListingSnapshot, content_hash: str) -> None:
        payload = snap.model_dump()
        self.history.insert_one({"identity": snap.identity(), "hash": content_hash,
                                 "snapshot": payload, "ts": snap.fetched_at})
        self.head.update_one(
            {"_id": snap.identity()},
            {"$set": {"source": snap.source, "city": snap.city, "hash": content_hash,
                      "active": True, "snapshot": payload, "last_seen": snap.fetched_at}},
            upsert=True)

    def record_delta(self, delta: Delta) -> None:
        self.deltas_c.insert_one(delta.model_dump())

    def mark_inactive(self, identity: str, fetched_at: float) -> None:
        self.head.update_one({"_id": identity},
                             {"$set": {"active": False, "inactive_at": fetched_at}})

    def store_image_bytes(self, identity: str, url: str, data: bytes) -> str:
        fid = self.fs.put(data, identity=identity, url=url)
        return f"gridfs://{fid}"
