# Historical sold-price data sources for collector-car comps

> Deep-research output (2026-06-23). Purpose: contextualize a Craigslist **asking** price against
> **sold** comps so the operator can judge a deal. Focus = programmatic ingestion, full taxonomy.
> Honest status: many "scraper returns X fields" claims are vendor-doc assertions that did NOT
> survive adversarial verification — see Refuted + Blockers. Treat tiers accordingly.

## Ranked shortlist (by ingestion viability × verification confidence)

### Tier 1 — verified, normalized aggregators (build here first)
- **classic.com** — the strongest cross-auction **aggregator**; ~1M listings, normalizes sold
  results across BaT/Mecum/B-J/RM/etc into one schema, publishes the **CMB (Classic Market
  Benchmark)** index. Comps already deduped/normalized by make/model/generation. *Confidence: high
  (3-0).* No documented public API surfaced — ingestion path is structured pages; treat ToS as a
  blocker to confirm (see below).
- **Hagerty** — quarterly **Price Guide** with explicit **condition grading (#1 Concours → #4
  Driver)** and the **Hagerty Market Rating**; authoritative on condition→value adjustment and
  on the *widening gap between best-condition and the rest* (directly relevant to scoring a CL car).
  *Confidence: high (3-0).* Valuation Tools have historically had partner API access; not confirmed
  open/self-serve here — verify access tier before depending on it.

### Tier 2 — auction-specific, scraper-dependent (use with caution)
- **eBay Motors** — the one with an **official API**: Buy **Marketplace Insights API**
  (`item_sales/search`) returns *actual sold* records. **Gated** — requires a special application/
  approval beyond standard eBay dev keys. If granted, it's the cleanest legal sold-price feed for
  the mass-market/parts-and-drivers segment. *Confidence: medium.*
- **Bring a Trailer (BaT)** — no official API. Third-party Apify actors exist
  (`parseforge/bringatrailer-auctions-scraper` *confirmed to exist, 3-0*). BaT is the key source for
  enthusiast/restomod/grail comps with rich photos + commentary.
- **Cars & Bids** — no official API; third-party Apify actor (`ivanvs/cars-and-bids-scraper`)
  exists. Best for modern-collectible / 1980s-2000s segment.

## ⚠️ Refuted by adversarial verification (do NOT design against these as stated)
- ❌ `lulzasaur/bringatrailer-scraper` returns sale price + mileage + VIN + seller location + bids +
  photos as clean structured fields — **refuted 1-2** (vendor-doc claim, unverified field set).
- ❌ Apify eBay Sold-Listings scraper returns **only** true completed *sales* (excludes unsold
  "completed") — **refuted 1-2**. Don't assume it filters to real sales.
- ❌ Cars & Bids is accessible *only* via third-party scraper with full multi-path SDK/CLI/REST/MCP
  integration — **refuted 1-2** (overstated).

## Blockers / caveats (read before building)
- **ToS + legal:** classic.com, BaT, Cars & Bids, eBay all prohibit harvesting in their terms.
  Scraping them is a legal/anti-bot risk, not a clean integration. The eBay **API** is the only
  sanctioned programmatic path found, and it's gated.
- **Anti-bot:** direct scraping returns 403s; third-party actors exist precisely because the sites
  fight scrapers — reliability is not guaranteed and can break without notice.
- **Vendor docs ≠ truth:** the scraper field lists come from Apify listing pages, several of which
  failed verification. Validate the *actual* returned schema on a live sample before trusting it.

## Methodology — turning comps into a fair-price band (for the scoring layer)
- **Condition is the dominant axis.** Use Hagerty's #1–#4 grading as the adjustment spine; the
  best-vs-rest spread is widening, so a comp must be condition-matched, not just model-matched.
- **Match key:** make → model → **generation/year-window** → condition grade → mileage/options.
  (Our taxonomy already carries generation-accurate year windows — reuse them as the comp join key.)
- **Asking-vs-sold spread:** CL is an *asking* price; sold comps run below ask. Derive a per-segment
  ask→sold discount and a regional + time-decay adjustment to produce a fair-price *band*, then score
  the CL listing's position in that band (below band = candidate deal).

## Recommendation for the pipeline (P-comps, when we get there)
1. **Start with classic.com + Hagerty** as the normalized backbone (Tier 1) — pending a ToS/access
   check; they already do the cross-auction normalization we'd otherwise have to build.
2. **Apply for the eBay Marketplace Insights API** for sanctioned mass-market sold data.
3. Treat BaT / Cars & Bids scrapers as **best-effort enrichment**, validated live, behind the same
   "stochastic in → schema-validated, content-hashed → deterministic out" boundary the collection
   spine already uses. Fail closed (honest not-connected) when an actor breaks.
4. Build the comp-join on the existing taxonomy generation windows + a Hagerty condition grade.

## Research provenance
5 angles · 18 sources fetched · 48 claims extracted · 25 verified · 22 confirmed · 3 killed.
Primary sources: classic.com/data, Hagerty market-rating & price-guide methodology, eBay
Marketplace Insights API docs. Secondary (unverified field claims): Apify actor pages.
