"""Deterministic HTTP transport — default tier for structurally-stable sources.

Real httpx GET with polite headers + jitter. Detects blocking (403/429/challenge) and reports
FetchStatus.BLOCKED so the graph can escalate to the OpenClaw real-browser tier. Does NOT parse —
returns raw HTML; the source adapter's deterministic parser extracts graph-side.
"""
from __future__ import annotations

import time

import httpx

from core.contracts import Transport
from core.schema import FetchResult, FetchStatus, FetchTask

_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


class HttpTransport(Transport):
    name = "http"

    def __init__(self, min_interval: float = 2.0):
        self.min_interval = min_interval
        self._last = 0.0

    def _throttle(self):
        wait = self.min_interval - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def fetch(self, task: FetchTask) -> FetchResult:
        self._throttle()
        # task.vpn_profile binds this request's egress IP. The profile *pool* + per-profile
        # cooldown-on-BLOCKED is a P3 deliverable; the seam is here so the graph can already
        # route a profile per worker. Not silently applied = no false sense of IP diversity.
        if task.vpn_profile:
            pass  # P3: bind egress to task.vpn_profile (wg/openvpn namespace or per-worker netns)
        headers = {"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9",
                   "Accept": "text/html,application/xhtml+xml"}
        try:
            with httpx.Client(follow_redirects=True, timeout=task.max_seconds, headers=headers) as c:
                r = c.get(task.url)
        except httpx.HTTPError as e:
            return FetchResult(task_id=task.task_id, status=FetchStatus.ERROR,
                               fetched_at=time.time(), note=f"http error: {e}")

        if r.status_code in (403, 429) or "captcha" in r.text.lower()[:5000]:
            return FetchResult(task_id=task.task_id, status=FetchStatus.BLOCKED,
                               final_url=str(r.url), fetched_at=time.time(),
                               note=f"blocked: status={r.status_code}")
        if r.status_code != 200:
            return FetchResult(task_id=task.task_id, status=FetchStatus.ERROR,
                               final_url=str(r.url), fetched_at=time.time(),
                               note=f"status={r.status_code}")
        return FetchResult(task_id=task.task_id, status=FetchStatus.OK, final_url=str(r.url),
                           raw=r.text, fetched_at=time.time(), worker_id="http")
