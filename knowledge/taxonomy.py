"""Loader + helpers over hotrod_taxonomy.yaml.

Turns the master list into (a) search terms — what the agents scan for — and (b) an explainable,
heuristic match signal over a ListingSnapshot. This is a PRE-FILTER / coarse signal, not the final
deal-score: the real ranking is the semantic + comps intelligence phase (LanceDB + VLM). Kept
explainable on purpose (returns which terms hit), never a black box.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import yaml

TAXONOMY_PATH = Path(__file__).resolve().parent / "hotrod_taxonomy.yaml"
_VALUE_RANK = {"s": 4, "a": 3, "b": 2, "c": 1}

# Strong keywords alone signal a hot-rod/build regardless of model name; weak keywords are
# only supporting evidence (they appear on modern performance cars too, so can't make a target).
_STRONG_POSITIVE = {
    "restomod", "resto mod", "resto-mod", "pro touring", "pro-touring", "numbers matching",
    "matching numbers", "frame off", "frame-off", "rotisserie", "ls swap", "ls swapped",
    "lt4", "coyote swap", "hemi", "cobra jet", "build sheet",
}

# Model names that are also generic trim tokens (e.g. Ford "GT"): only count when the MAKE is
# adjacent ("ford gt"), else "Mustang GT"/"Civic GT" would falsely hit the supercar model.
_GENERIC_VARIANTS = {"gt", "ss", "rs", "gs", "sc", "se", "rt", "gl", "xl", "z"}

# A car whose MODEL YEAR is at/after this is "modern": a bare build keyword (LS swap, Hemi) on a
# modern-year vehicle is a daily driver, not a collectable (a 2004 Ram with a Hemi). Genuine modern
# collectibles qualify through their own model+trim entries (explicit modern windows), never via a
# loose keyword. Pre-1989 ≈ the classic / muscle era.
_MODERN_CUTOFF = 1989


class Taxonomy:
    def __init__(self, path: Path = TAXONOMY_PATH):
        self.data = yaml.safe_load(Path(path).read_text())
        self._models = self._index_models()

    # ---- structure accessors ----
    @property
    def positive_keywords(self) -> list[str]:
        return [k.lower() for k in self.data.get("positive_keywords", [])]

    @property
    def deal_signals(self) -> list[str]:
        return [k.lower() for k in self.data.get("deal_signals", [])]

    @property
    def caution_keywords(self) -> list[str]:
        return [k.lower() for k in self.data.get("caution_keywords", [])]

    def _index_models(self) -> list[dict]:
        out = []
        for make, blk in (self.data.get("makes") or {}).items():
            for m in blk.get("models", []):
                out.append({**m, "make": make})
        return out

    # ---- (a) what to find: search terms for query generation ----
    def search_terms(self, archetype: Optional[str] = None) -> list[str]:
        """High-signal terms to seed source searches (model names + key value keywords)."""
        terms: set[str] = set()
        for m in self._models:
            if archetype and archetype not in m.get("archetypes", []):
                continue
            terms.add(m["model"].split(" / ")[0].split(" (")[0].lower())
        # value/intent keywords that cut across models
        terms.update(["restomod", "pro touring", "ls swap", "lt4", "numbers matching",
                      "hot rod", "muscle car"])
        return sorted(terms)

    # Variant fragments that must never match alone: descriptor words (from catch-all entries like
    # Ferrari "Vintage/Classic (...)") and 'C/K' noise. Without this, "classic"/"vintage" hit
    # everything ("Jeep cherokee classic" → Ferrari). Real models keep multi-word stems
    # ("classic mini cooper", "series 62") so only the bare descriptor is dropped.
    _DROP_VARIANTS = {"c", "k", "ck", "classic", "vintage", "modern", "series", "custom"}

    @staticmethod
    def _name_variants(name: str) -> list[str]:
        """All matchable forms of a model name: slash-variants, paren-stripped, apostrophe-stripped.
        'Barracuda / ʼCuda' -> ['barracuda', 'cuda']; 'C10 / C/K Pickup' -> ['c10', 'c/k pickup'].
        Drops descriptor noise and 1-2 digit fragments (e.g. '4','6' from 'TR3/4/6')."""
        variants = []
        for part in re.split(r"\s*/\s*", name):
            stem = re.split(r"\s*\(", part)[0].strip().lower().replace("'", "")
            if not stem or stem in Taxonomy._DROP_VARIANTS:
                continue
            if stem.isdigit() and len(stem) <= 2:  # bare '4'/'6' would collide with everything
                continue
            variants.append(stem)
        return variants

    @staticmethod
    def _variant_hit(v: str, make: str, text: str) -> bool:
        """Is model-name variant `v` genuinely present in `text`?
        - generic trim words (gt/ss/rs…): require the MAKE adjacent ("ford gt"), else every
          "Mustang GT" hits the Ford GT supercar.
        - purely-numeric names (BMW 2002, Datsun 510, Chevy 210): must be a STANDALONE number, not a
          fragment of a mileage/price ("210,000 miles", "$1500") — those are the classic false hits.
        - otherwise: plain word-boundary match."""
        if v in _GENERIC_VARIANTS:
            return re.search(rf"\b{re.escape(make)}\s+{re.escape(v)}\b", text) is not None
        if v.isdigit():
            return re.search(rf"(?<![\d.,$]){re.escape(v)}(?![\d.,])", text) is not None
        return re.search(rf"\b{re.escape(v)}\b", text) is not None

    def _best_model_hit(self, text: str, year: Optional[int]) -> Optional[dict]:
        """Best model whose NAME appears in `text`. Prefers a hit that actually *qualifies*
        (year in its desirable window, and — for modern collectibles — its performance trim named),
        tie-broken by value tier. Falls back to the top-tier hit so a name-only match can still be
        reported as a modern namesake. `text` is normally the TITLE (the authoritative field)."""
        best = None
        for m in self._models:
            make = m["make"].lower()
            if not any(self._variant_hit(v, make, text) for v in self._name_variants(m["model"])):
                continue
            year_ok = self._year_in_ranges(year, m.get("desirable_years", [])) if year else None
            modern = "modern_collectible" in (m.get("archetypes") or [])
            trim_hit = self._trim_hit(m.get("top_trims", []), text)
            qualifies = (year_ok is True) and (not modern or trim_hit)
            tier = _VALUE_RANK.get(m.get("value_tier", "c"), 1)
            cand = {"make": m["make"], "model": m["model"], "value_tier": m.get("value_tier"),
                    "year_in_window": year_ok, "modern_collectible": modern,
                    "trim_hit": trim_hit, "qualifies": qualifies, "_tier": tier}
            # rank: qualifying beats non-qualifying; then by value tier
            key = (1 if qualifies else 0, tier)
            if best is None or key > (1 if best["qualifies"] else 0, best["_tier"]):
                best = cand
        if best:
            best.pop("_tier", None)
        return best

    @staticmethod
    def _trim_hit(trims: list, title: str) -> bool:
        """Is a specific performance trim (Boss 302, GT500, GNX, Terminator…) named in the title?
        Used to gate modern collectibles: a base 2010 Mustang GT is a used car; only the named
        high-performance trims are collectable. Ignores trims too short/generic to be decisive."""
        for t in trims or []:
            tl = str(t).lower().replace("'", "").strip()
            if len(tl) >= 3 and tl not in _GENERIC_VARIANTS and tl in title:
                return True
        return False

    # ---- (b) explainable heuristic match over a listing ----
    def match(self, title: str, body: str = "", year: Optional[int] = None) -> dict:
        title_l = title.lower().replace("'", "")
        full = f"{title_l} {body.lower()}".replace("'", "")

        pos = [k for k in self.positive_keywords if k in full]
        strong = [k for k in pos if k in _STRONG_POSITIVE]
        strong_title = [k for k in _STRONG_POSITIVE if k in title_l]
        deal = [k for k in self.deal_signals if k in full]
        caution = [k for k in self.caution_keywords if k in full]

        # Model identity comes from the TITLE — Craigslist car titles lead with "year make model".
        # A model name found only in the body ("phone charger", "210,000 miles", "town car 2002") is
        # NOT evidence the car IS that model; it only pollutes. body hit is kept for explainability.
        title_hit = self._best_model_hit(title_l, year)
        model_hit = title_hit or self._best_model_hit(full, year)

        model_qualifies = bool(title_hit) and title_hit["qualifies"]
        modern_namesake = bool(title_hit) and title_hit["year_in_window"] is False

        # A bare build keyword makes a target only in the TITLE and only on a non-modern-year car:
        # "RESTOMOD" / "LS swap" on a '69 shell, not "Hemi" on a 2004 Ram 2500.
        strong_target = bool(strong_title) and (year is None or year < _MODERN_CUTOFF)

        is_target = model_qualifies or strong_target

        score = 0
        if model_qualifies:
            score += 50 + 10 * _VALUE_RANK.get(title_hit.get("value_tier", "c"), 1)
        score += 15 * len(strong_title)          # restomod / numbers-matching / LS swap / Hemi …
        score += min(10, 3 * len(set(pos) - _STRONG_POSITIVE))   # weak keywords: supporting only
        if is_target:
            score += min(15, 5 * len(deal))      # deal signals matter only on an actual target
        score -= 10 * len(caution)
        score = max(0, min(100, score)) if is_target else 0

        return {"is_target": is_target, "score": score, "model_hit": model_hit,
                "modern_namesake": modern_namesake, "strong": strong,
                "positive": pos, "deal_signals": deal, "caution": caution}

    @staticmethod
    def _year_in_ranges(year: int, ranges: list[str]) -> bool:
        for r in ranges:
            m = re.match(r"(\d{4})-(\d{4})", str(r))
            if m and int(m.group(1)) <= year <= int(m.group(2)):
                return True
            if str(r).strip() == str(year):
                return True
        return False


_DEFAULT: Optional[Taxonomy] = None


def get_taxonomy() -> Taxonomy:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Taxonomy()
    return _DEFAULT
