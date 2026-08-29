"""VpnPool — provider-agnostic pool of egress profiles each agent selects from.

Lifecycle per profile: untested → (health_check) → healthy | dead; healthy → (report_block) →
cooldown → healthy again after the window. Selection hands each agent a distinct profile (LRU,
skips cooldown/dead/in-use), so "each agent has its own VPN connection" holds. State is durable on
disk so cooldowns survive restarts.

This is the SELECTION + STATE machine (real). Actually bringing a tunnel up per agent (network
namespace + openvpn) lives in connect.py; the egress binding into a worker is the P3 wiring.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

POOL_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "vpn_profiles"
STATE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "vpn_state.json"
COOLDOWN_SECONDS = 1800  # 30 min after a BLOCK before a profile is reused
DEAD_AFTER_FAILS = 3


@dataclass
class ProfileState:
    name: str
    path: str
    status: str = "untested"          # untested | healthy | cooldown | dead
    egress_ip: Optional[str] = None
    last_assigned: float = 0.0
    cooldown_until: float = 0.0
    fails: int = 0
    last_checked: float = 0.0


class VpnPool:
    def __init__(self, pool_dir: Path = POOL_DIR, state_path: Path = STATE_PATH):
        self.pool_dir = Path(pool_dir)
        self.state_path = Path(state_path)
        self.profiles: dict[str, ProfileState] = {}
        self._in_use: set[str] = set()
        self.load()

    def load(self) -> None:
        persisted = {}
        if self.state_path.exists():
            persisted = {p["name"]: p for p in json.loads(self.state_path.read_text())}
        for ovpn in sorted(self.pool_dir.glob("*.ovpn")):
            name = ovpn.stem
            if name in persisted:
                self.profiles[name] = ProfileState(**persisted[name])
                self.profiles[name].path = str(ovpn)
            else:
                self.profiles[name] = ProfileState(name=name, path=str(ovpn))

    def persist(self) -> None:
        self.state_path.write_text(json.dumps([asdict(p) for p in self.profiles.values()], indent=2))

    def _usable(self, p: ProfileState, now: float) -> bool:
        if p.name in self._in_use or p.status == "dead":
            return False
        if p.status == "cooldown" and now < p.cooldown_until:
            return False
        return True

    def select(self, exclude: set[str] | None = None) -> Optional[ProfileState]:
        """Hand out a distinct profile (LRU among usable). None if pool exhausted."""
        now = time.time()
        exclude = exclude or set()
        candidates = [p for p in self.profiles.values()
                      if self._usable(p, now) and p.name not in exclude]
        if not candidates:
            return None
        # prefer healthy, then untested; within group least-recently-assigned first
        candidates.sort(key=lambda p: (0 if p.status == "healthy" else 1, p.last_assigned))
        chosen = candidates[0]
        chosen.last_assigned = now
        self._in_use.add(chosen.name)
        self.persist()
        return chosen

    def release(self, name: str) -> None:
        self._in_use.discard(name)

    def report_block(self, name: str) -> None:
        p = self.profiles.get(name)
        if not p:
            return
        p.status = "cooldown"
        p.cooldown_until = time.time() + COOLDOWN_SECONDS
        self.release(name)
        self.persist()

    def report_healthy(self, name: str, egress_ip: str) -> None:
        p = self.profiles.get(name)
        if not p:
            return
        p.status = "healthy"
        p.egress_ip = egress_ip
        p.fails = 0
        p.last_checked = time.time()
        self.release(name)
        self.persist()

    def report_dead_or_fail(self, name: str) -> None:
        p = self.profiles.get(name)
        if not p:
            return
        p.fails += 1
        p.status = "dead" if p.fails >= DEAD_AFTER_FAILS else p.status
        p.last_checked = time.time()
        self.release(name)
        self.persist()

    def counts(self) -> dict:
        now = time.time()
        out = {"total": len(self.profiles), "healthy": 0, "untested": 0,
               "cooldown": 0, "dead": 0}
        for p in self.profiles.values():
            if p.status == "cooldown" and now >= p.cooldown_until:
                out["healthy" if p.egress_ip else "untested"] += 1
            else:
                out[p.status] = out.get(p.status, 0) + 1
        return out
