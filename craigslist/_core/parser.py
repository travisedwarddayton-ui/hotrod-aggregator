"""Deterministic Craigslist HTML → ListingSnapshot. The determinism boundary for this source.

Resilient by design: Craigslist's search markup shifts between a JS gallery and a static
(`cl-static-search-result`) list, so we anchor on the stable invariant — detail links of the form
`.../<post_id>.html` — and pull title/price from the nearest structures. When markup drifts past
this parser, the adapter returns PARSE_FAIL and the graph escalates to the agentic tier (self-heal),
rather than silently emitting garbage.
"""
from __future__ import annotations

import re
import time
from typing import Optional

from bs4 import BeautifulSoup

from core.schema import ListingSnapshot

_DETAIL_RE = re.compile(r"/(\d{6,})\.html(?:$|\?)")
_PRICE_RE = re.compile(r"\$\s?([\d,]{2,})")
_YEAR_RE = re.compile(r"\b(19[2-9]\d|20[0-2]\d)\b")


def _post_id(href: str) -> Optional[str]:
    m = _DETAIL_RE.search(href or "")
    return m.group(1) if m else None


def _price_from(text: str) -> Optional[int]:
    m = _PRICE_RE.search(text or "")
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _year_from(text: str) -> Optional[int]:
    m = _YEAR_RE.search(text or "")
    return int(m.group(1)) if m else None


def parse_index(html: str, source: str, city: str) -> list[ListingSnapshot]:
    soup = BeautifulSoup(html, "lxml")
    now = time.time()
    by_id: dict[str, ListingSnapshot] = {}

    for a in soup.find_all("a", href=True):
        pid = _post_id(a["href"])
        if not pid or pid in by_id:
            continue
        title = (a.get("title") or a.get_text(" ", strip=True) or "").strip()
        if not title:
            continue
        # price: look at the enclosing row for a price element / $ text
        price = None
        row = a.find_parent(["li", "div"])
        if row:
            pel = row.find(class_=re.compile("price"))
            price = _price_from(pel.get_text() if pel else row.get_text(" "))
        url = a["href"]
        if url.startswith("/"):
            url = f"https://{city}.craigslist.org{url}"
        by_id[pid] = ListingSnapshot(
            source=source, city=city, post_id=pid, url=url, title=title,
            price=price, year=_year_from(title), fetched_at=now,
        )
    return list(by_id.values())


def parse_detail(html: str, snap: ListingSnapshot) -> ListingSnapshot:
    soup = BeautifulSoup(html, "lxml")
    data = snap.model_dump()

    body = soup.select_one("#postingbody")
    if body:
        for rb in body.select(".print-information, .removed_button"):
            rb.extract()
        data["body_text"] = body.get_text(" ", strip=True)

    # images: gallery thumbs / og:image
    urls: list[str] = []
    for img in soup.select(".gallery img, .swipe img, .thumb img"):
        src = img.get("src") or img.get("data-src")
        if src and src.startswith("http"):
            urls.append(src)
    if not urls:
        og = soup.find("meta", property="og:image")
        if og and og.get("content"):
            urls.append(og["content"])
    data["image_urls"] = list(dict.fromkeys(urls))

    # attributes (engine/odometer/title status etc. live in attrgroup spans)
    attr_text = " ".join(s.get_text(" ", strip=True) for s in soup.select(".attrgroup span"))
    low = attr_text.lower()
    m = re.search(r"odometer[:\s]+([\d,]+)", low)
    if m:
        try:
            data["odometer"] = int(m.group(1).replace(",", ""))
        except ValueError:
            pass
    for status in ("clean", "salvage", "rebuilt", "parts only", "missing"):
        if f"title status: {status}" in low or f"{status} title" in low:
            data["title_status"] = status
            break

    t = soup.select_one("time.date, time[datetime], .postinginfo time")
    if t and t.get("datetime"):
        data["posted_at"] = t["datetime"]

    mp = soup.select_one("#map")
    if mp:
        if mp.get("data-latitude"):
            data["lat"] = float(mp["data-latitude"])
        if mp.get("data-longitude"):
            data["lon"] = float(mp["data-longitude"])

    if data.get("year") is None:
        data["year"] = _year_from(data.get("title", ""))
    return ListingSnapshot.model_validate(data)
