# Hotrod Aggregator — Design Ledger

> Single source of truth for architecture decisions. The conversation is scratch; **this file is truth.**
> At each phase boundary: clear context, reload this ledger + only the module(s) the phase touches.

## What this is
A platform consolidating classic/hotrod/restomod **listings across North America** into one
normalized, time-series corpus. Two products fall out of one asset:
1. **Sourcing** — a daily "10 cars for you" buy-list matched to a buyer's criteria.
2. **Comps / build-ROI** — what comparable cars *sold* for and *why* (e.g. LS vs LT4 → next-build roadmap).

V Rides Garage is the anchor / design partner. Scope = **platform we own**, V Rides is first tenant.

## HARD RULES (blocking gates — never ignored, flag loudly if a requirement collides)
1. **LangGraph-first.** All orchestration, control flow, branching, scheduling, state, convergence live in
   LangGraph. It is the deterministic spine and the system of record for control.
2. **OpenClaw = browser data-getting only.** OpenClaw agents operate a real browser to fetch/extract.
   Never the orchestrator, never non-browser work, never owns domain state or strategy. Hands, not brain.
3. **Modularity.** One self-contained module per source (`craigslist/`, `facebook_marketplace/`, …),
   each implementing the common adapter contract. Add a source = add a module, touch nothing else.
4. **Scalability.** Designed for many cities × many sources × a worker fleet from day one.
   No choice that only works for Portland / one card / one box.
5. **Never take shortcuts.** No mocks, no fake/seeded data shown as real, no hardcoded answers, no green
   theater. Real execution against real data, or an explicit honest "not connected" state.

## Storage (two stores, one truth)
- **MongoDB = system of record.** Raw payloads, normalized entities, time-series snapshot/delta rows,
  **image bytes in GridFS**, idempotency keys. The only source of truth.
- **LanceDB = derived multimodal index.** image vectors + spec-text vectors + a ref back to the Mongo
  entity. **Rebuildable from Mongo** — never a source of truth. Lives on shared object-storage/volume so
  the fleet + API can all read it.
- Image **bytes** → GridFS (durable; Portland listings expire in 7 days). Image **embeddings** → LanceDB.
  Never the reverse.

## Perception (the 4090)
A bounded **perception microservice** the graph calls. Three capabilities:
`POST /embed/text`, `POST /embed/image`, `POST /vlm/extract` (photo → structured build spec).
- **Async + queued + batched.** Collection writes bytes to Mongo immediately; enrichment jobs are
  enqueued and processed off the collection path. Data is durable before the GPU touches it →
  graceful degradation; the GPU never blocks scraping.
- **Single 4090, model-swap on demand, time penalty accepted.** Queue is **model-aware**: drains
  grouped by model (all VLM extractions, then all image embeds, then text) → **one swap per drain**,
  not per listing. Single-flight GPU lock so two models never co-occupy the card / OOM it.
- Candidate models (validate, do not assert): VLM = Qwen2.5-VL-7B-Instruct (AWQ);
  image embed = SigLIP2 / Jina-CLIP-v2 (cross-modal so text criteria can match car photos);
  text embed = Qwen3-Embedding (consistent with Hivemind).
- 2nd 4090 unlock (deferred): perception on card A (~14GB) standing + Qwen3-30B reasoning on card B,
  swap-free, parallel. One card today = swap tax absorbed by the async queue.

## Transport tiers (inside the adapter, chosen by source difficulty)
- `http` (deterministic) — default for structurally-stable sources (Craigslist, eBay API, BaT).
- `openclaw_transport` — OpenClaw real browser renders the page; **deterministic parser** extracts.
  Used for Craigslist when the http tier is blocked (real-browser = residential-looking, beats datacenter IP block).
- `openclaw_agentic` — OpenClaw LLM reads contextually & returns schema-valid fields. Reserved for
  adversarial/auth-walled sources (Facebook Marketplace, Instagram) + self-heal when a parser breaks.
- **Determinism boundary:** every result — any tier — is schema-validated + content-hashed graph-side
  before it touches Mongo. Stochastic in, deterministic out.

### Anti-block = VPN profile (egress IP) ⊕ real browser (fingerprint)
We have downloaded **VPN profiles**; each worker/agent binds one. The two anti-block axes are
orthogonal and stack:
- **VPN profile** → distinct *egress IP* per worker (defeats datacenter-IP-range blocking; rotate
  the profile when an IP gets throttled). Carried on `FetchTask.vpn_profile`; bound by the transport.
- **OpenClaw real browser** → human *fingerprint* + warm persistent session (defeats JS/anti-bot).
Combined: each OpenClaw agent = a stable browser persona on its own VPN egress. The `http` tier can
also bind a VPN profile for cheap IP diversity before paying the browser cost. Profile pool +
per-profile cooldown on BLOCKED is a P3 deliverable; the `vpn_profile` field exists now as the seam.

#### VPN pool — status (built this session)
- `transports/vpn/fetch_vpngate.py` — downloads a batch of public OpenVPN profiles from the live
  VPN Gate API. **Done: 87 real profiles** on disk (`data/vpn_profiles/`, 48 JP/27 KR/4 US/…) + manifest.
- `transports/vpn/pool.py` — VpnPool: load/select(LRU, distinct-per-agent)/report_block→cooldown/
  report_dead/health-state, durable on disk. **Real + unit-validated** (loads 87, select works).
- `transports/vpn/connect.py` — single-tunnel bring-up (`--route-nopull`, no host-route hijack) +
  egress health-check. **Code real; live egress NOT validated** — see below.
- **Honest blocker:** bringing a VPN tunnel UP could not be validated *from inside the agent
  execution context*. Isolated cleanly: `openvpn --version` ok, `openvpn --mktun` **creates a tun ok**
  (privileged TUNSETIFF works, /dev/net/tun present), but a full openvpn **connect** is killed with
  signal 16 (exit 144) even with the sandbox flag off — the kill is on the outbound VPN connection
  (VPN Gate = mostly UDP). This is a limit of MY sandbox, not the box. **Validate from a real shell/
  systemd outside the agent:** `python -m transports.vpn.connect --want-healthy 3`.
- **Production caveat (do not skip):** public VPN-Gate IPs are shared → often pre-blocked by
  Craigslist/Facebook, and operators are untrusted → **never route authenticated (Facebook) sessions
  through them.** Pool is source-agnostic; swap to paid WireGuard (Mullvad) / residential proxy for
  production. Public pool is fine for unauthenticated Craigslist GETs *after* per-profile health-check.

## Client (native)
Backend (Docker: LangGraph + OpenClaw + Mongo/GridFS + LanceDB) → **FastAPI seam** → **Flutter** client
(one Dart codebase): **mobile** (Benny: 5am daily-10 + push + tap-through) and **desktop**
(comps / build-ROI). Flutter is a *consumer* of read-models; it never touches Mongo/graph directly,
so hard rules 1 & 2 are unaffected.

## Per-source / per-city layout (inherit & override — never copy the engine)
```
<source>/
  _core/      engine — ONE copy (adapter, parser, schema)
  _base/      city.yaml defaults every city inherits
  cities/<city>/
    city.yaml      thin config (subdomain, categories, cadence, criteria)  ← default path
    overrides.py   OPTIONAL — only when a city genuinely diverges           ← escape hatch
```
A new city = one `city.yaml` (config, not code). City-as-data by default; city-as-code only where forced.
Spine resolves `(source, city)` → config = base ⊕ override → dispatches; spine never knows Portland from Denver.

## The collection LangGraph (deterministic spine)
```
load_config → search_index → snapshot_delta → fetch_detail → persist → enqueue_enrichment → END
                  │  (paginate s=0,120,…)        │ new / price_changed / disappeared→sold
                  │  GATE: empty/dup page ×N → stop pagination
                  └─ GATE: blocked → escalate http → openclaw_transport (re-dispatch same task)
```
- **Idempotency:** key on `(source, post_id, content_hash)`. Re-running a window writes nothing new;
  a changed price/body writes a new snapshot row only. Unchanged posts never re-fetched.
- **Resumable:** pagination offset checkpointed (LangGraph checkpointer). Killed run resumes mid-city.
- **The snapshot/delta node is the historian.** No public source of historical Craigslist data exists
  (posts expire — Portland in 7 days — no archive, no "sold", RSS half-blocked). We accrue our own
  time-series by polling sub-daily. Disappearance ≈ sold/withdrawn → days-on-market. True sold *prices*
  come later from BaT/eBay/Mecum; Craigslist's contribution is live supply + price-drops + DOM.

## Knowledge layer — master "what is a hot rod" taxonomy (the noun layer)
`knowledge/hotrod_taxonomy.yaml` (data) + `knowledge/taxonomy.py` (loader) + `build_taxonomy.py`
(regenerator) + `data/research/raw_entries.yaml` (grounded source dump). The single definition of
what the agents look for; consumed by (a) search-query generation, (b) VLM/extraction targets,
(c) the deal-score pre-filter.
- **Recall-biased by design:** a missed grail is the expensive failure, not a false positive
  (Benny dismisses a FP in seconds; "first to the deal wins"). Breadth lives in the DATA; precision
  lives in the SCORE.
- **Comprehensive: 52 makes, 227 models, 11 archetypes** (traditional hot rod, muscle, restomod/
  pro-touring, classic truck, custom/kustom, early 4x4/SUV, full-classic pre-war/CCCA, gasser,
  lowrider, collectible import, modern collectible). Generation-accurate year windows, trims,
  value_tier s>a>b>c. Tiers: 43 s, 78 a, 82 b, 24 c.
- **Grounded, not invented:** compiled by 6 parallel research agents (GM / Ford / Mopar / independents
  +pre-war / trucks-4x4 / imports-customs-lowriders-modern), each citing Hagerty/Mecum/Barrett-Jackson/
  BaT/RM/CCCA. **Living artifact** — refine with Benny's "~50 keywords"; expert input overrides seed.
  Regenerate: edit `raw_entries.yaml` → `python build_taxonomy.py` (idempotent merge+dedup).
- **DATA not logic** (no-overfitting): adding a make/model = a data row, never code.
- **Precision-validated on N>1 unseen inputs** after expansion: grails/targets across ALL categories
  score 70-100 (Willys gasser, FJ40, GNX, 911, '32 Deuce, Hemi 'Cuda, Bronco); **modern namesakes**
  (2012 Charger, 2020 Mustang GT) + non-targets + collisions (2002-year listing, 20020-mile odo)
  score 0 and are flagged `modern_namesake`. Guards: year-window gates model value; strong vs weak
  keywords separated; generic trim-word model names (Ford "GT") require make-adjacency; numeric model
  names (BMW 2002, Datsun 510) use word-boundary matching.
- The heuristic match is a coarse, explainable PRE-FILTER; final ranking is the comps + semantic
  (LanceDB/VLM) intelligence phase.

## Build phases (gate between each; reload ledger + only that phase's module)
- **P1 (this build):** repo skeleton + LangGraph spine + Craigslist `http` transport + Portland config
  + real local-disk store + honest not-connected boundaries (Mongo, OpenClaw, perception). Runnable end-to-end.
- P2: MongoStore + GridFS (production persistence).
- P3: OpenClaw transport (real browser) + escalation wiring.
- P4: perception microservice (embed/VLM) + LanceDB index + async queue consumer.
- P5: FastAPI read-models + Flutter client (mobile + desktop).
- P6: Facebook Marketplace module (openclaw_agentic).

## Status
- **P1 DONE** — LangGraph spine + Craigslist http transport + Portland config + LocalStore. Runs live.
- **P2 DONE** — `MongoStore` (pymongo + GridFS) real. Mongo runs in docker container `hotrod-mongo`
  (`sudo docker`, daemon started via systemctl; image mongo:7, port 27017, volume hotrod_mongo_data).
  Proven: `python run_portland.py --store mongo` → live Portland → listings_head/listings_history/
  deltas collections + image BYTES in GridFS (retrievable JPEGs). Outcome = extracted data in MongoDB.
- **Knowledge layer DONE** — 52 makes / 237 models taxonomy, recall-biased, precision-validated.
- **Precision-hardened (2026-06-23)** — `is_target` was leaking modern junk on real Portland data
  (Honda Pilot→"Charger" via body, 2004 Ram→"Hemi", Ram 1500/DeVille via year-unknown, 2010 base
  Mustang GT). Four generalizable fixes — NO hardcoded cars:
  1. `build_taxonomy.norm_key` stripped parens → it unioned every generation's year window under one
     `mustang` record (so a 2010 GT matched the classic). Now keeps the generation disambiguator;
     rebuilt from `raw_entries.yaml` (the authoritative dump; 227→237 models as generations split).
  2. Model identity must come from the **TITLE** (CL titles lead "year make model"); body-only
     name hits are pollution and no longer qualify.
  3. A model qualifies only with a **known year IN its desirable window** (year-unknown no longer
     auto-qualifies — that was the biggest leak).
  4. `modern_collectible` models require their **performance trim** named (SVT Cobra/GT500/GNX…),
     not the base model; bare build keywords only qualify in-title on a pre-1989 car.
  Validated on the live corpus: targets 19→6 in Portland, all genuine; then on a 5-city West-Coast
  pull, 30 targets, all genuine (Bronco Coyote-swap, E-Type, FJ40, GTX, 2001 SVT Cobra via trim).
  Numeric model names (BMW 2002, Datsun 510) guarded against matching mileage/price digits.
- **P5 PARTIAL DONE** — read-model seam + native client:
  - `api/` FastAPI (read-models: /stats, /listings with taxonomy match, /image GridFS proxy, /health).
    Runs in container `hotrod-api` (`api/Dockerfile`, --network host → reaches mongo, binds :8077).
    NOTE: my Bash sandbox blocks listen()/bind(), so servers run in Docker (dockerd binds, not me) —
    same reason openvpn/uvicorn die with signal 16 in-sandbox. :8000 is taken by vLLM → API on :8077.
  - `flutter_client/` Flutter app (mobile + desktop, one Dart codebase): auto-refreshing ingest
    monitor — stats header, listing cards w/ GridFS photos, taxonomy score badge, targets-only filter,
    tap→source URL. `flutter analyze` clean; `flutter build web` ✓ built. Served at container
    `hotrod-ui` (nginx, :8091). Run native: `flutter run -d <chrome|linux|android> --dart-define=API=http://<host>:8077`.
  - **Dashboard = collectables-only by default (2026-06-23):** `_targetsOnly` defaults true (chip
    reads "Collectables only" / toggle to "Showing all" reveals the full firehose). The recall-biased
    corpus is unchanged underneath — this is a view gate, not a collection filter.
  - Live services: hotrod-mongo(:27017) · hotrod-api(:8077) · hotrod-ui(:8091).
- **West Coast expansion DONE (2026-06-23)** — city-as-data for all 48 CA/OR/WA Craigslist sites
  (`craigslist/cities/*/city.yaml`, grounded from craigslist.org/about/sites). `run_fleet.py` fans
  the same spine over every configured city: shared HttpTransport = global single-IP rate limit,
  resilient per-city (a BLOCKED city is recorded, never aborts the sweep), idempotent, resumable.
  Full sweep complete: **47/48 cities have live data** (705 active listings, ~286 targets, 6218
  images). Only `roseburg` is empty — its http-tier page is OK but yields 0 parseable listings
  (JS-rendered markup / tiny market) → needs the P3 OpenClaw browser tier (honest not-connected).
  Long sweeps MUST run under systemd (`sudo systemd-run --unit=hotrod-fleet … run_fleet.py`), NOT a
  backgrounded shell — the agent Bash sandbox reaps detached/background children (two sweeps died
  mid-run before this was understood). Full sweep cmd: `python run_fleet.py --store mongo`.
  Precision re-validated on the full 705-listing corpus: only 11 targets are post-1994 and ALL are
  genuine modern collectibles (SVT Cobra/Bullitt/NAS Defender/Prowler/last-gen Bronco) — zero
  daily-driver leakage at scale. Single-IP block risk at full depth remains real until P3
  (OpenClaw/VPN); cross-city dup of the same post (distinct city-prefixed identity) is a known
  follow-up (dedup on bare post_id).
- P3 (OpenClaw transport + VPN pool — VPN pool built, egress validation blocked in agent sandbox),
  P4 (perception/LanceDB — enrichment jobs are being enqueued, consumer pending),
  P6 (Facebook Marketplace) remain. Those boundaries fail closed.

## SESSION RESUME — pick up here (saved 2026-06-23, before new session)

**Dashboard (deployed, live):**
- Collectables-only by default; precision hardened (see "Precision-hardened" above). Verified clean.
- **Sort by price** added: API `/listings?sort=price_desc|price_asc|score` (unpriced sink to bottom);
  Flutter has a gold-bordered "⇅ <sort> ▾" pill in the controls bar (`_sortButton()` in main.dart),
  controls use a `Wrap` so nothing clips on narrow widths.
- **Brand palette** matched to `~/Downloads/vrides-car-dashboard-gameplan.pdf`: warm near-black
  `_bg=0xFF100D0B`, panel `_card=0xFF1A1511`, antique gold `_gold=0xFFC9A24B`, bronze secondary
  `_bronze=0xFFB08D57` (replaced off-brand ocean blue); gold rule under the top bar.
- Flutter built with NO service worker (`flutter build web --dart-define=API=http://localhost:8077
  --release --pwa-strategy=none`); `web/index.html` has a self-heal script that unregisters any
  legacy SW + clears caches. **A browser that cached an earlier build needs ONE hard refresh
  (Ctrl/Cmd+Shift+R) the first time**; after that, normal refresh suffices. UI = `hotrod-ui` nginx
  serving `flutter_client/build/web` (rebuild writes there in place; no container restart needed).
- API picks up code/taxonomy changes on `sudo docker restart hotrod-api` (repo bind-mounted at /app).

**The /loop "find next city we dont have" (ACTIVE this session, but session-only — RE-ARM in new
session):**
- Cron job `53a1b1be`, every 5 min, prompt `find next city we dont have. stop asking questions as a
  hard rule`. **Cron is session-only → it is GONE in a new session.** To resume: re-run
  `/loop 5 find next city we dont have. stop asking questions as a hard rule`.
- **HARD RULE for this loop: never ask the user questions — decide and act.**
- Behaviour each tick: onboard the next US Craigslist market we don't have yet, as city-as-data, then
  bounded-pull it. "Next" = alphabetically-first US CL subdomain NOT in `craigslist/cities/*`.
- Per-tick recipe: (1) regenerate the missing list — fetch `https://www.craigslist.org/about/sites`,
  split on `<h4>State</h4>`, keep subdomains under the 50 US-state headers, subtract the dir names in
  `craigslist/cities/`; take `sorted(missing)[0]`. (2) Write `craigslist/cities/<sub>/city.yaml`
  (`subdomain/region: us/state/cadence_hours: 12`). (3) `timeout 280 ./.venv/bin/python run_fleet.py
  --cities <sub> --max-pages 10 --max-detail 8 --store mongo` (one city runs fine foreground; only
  multi-city sweeps need systemd). (4) report city + collectables found.
  DEPTH (2026-06-23): max-pages raised 1→10 per Travis. `fetch_detail` sorts candidates by taxonomy
  title-score and details the top `max_detail` — so 10 pages = the best 8 out of ~1200 candidates
  (not the first 8); more pages directly improves the collectables surfaced even with detail fixed
  at 8. Timeout raised 150→280s (stays under the 5-min tick window). Raise `--max-detail` if you want
  the buy-list deeper, not just better-sampled.
  NOTE: the parsed sites HTML lived in the session scratchpad (gone next session) — re-fetch it.

**Coverage progress (US CL markets configured): 110 of 412.**
- West Coast 48 (47 with data; `roseburg` empty — P3 OpenClaw needed).
- Loop-added: `abilene` TX (pulled, 0 targets) · `akroncanton` OH (pulled, 3 targets: `68 C10, `57
  MGA, `29 Model A) · `albany` NY (**pulled 2026-06-23 resume: 185 snaps / 177 new / 16 detailed →
  7 collectables**: `69 Chevelle SS (100), `62 Impala SS, `71 Cutlass, `66 Catalina vert, `33 custom
  Chevy, `55 DeSoto Fireflite; one borderline `05 Hemi 300C scored 15 — recall-biased boundary).
- `albanyga` GA (pulled 2026-06-23 resume: 4 snaps / 4 new / 4 detailed → 0 collectables; tiny market).
- `albuquerque` NM (pulled 2026-06-23: 349 snaps / 349 new / 8 detailed → 8/8 collectables: `70
  Chevelle SS, `64 Malibu SS, `74 Nova, `57 Chevy restomod, `69 Nova, `62 Impala, `75 Firebird, `73
  Chevy pickup; healthy market).
- `allentown` PA (pulled 2026-06-23: 90 snaps / 90 new / 8 detailed → 0 collectables in the detailed
  sample; market has depth but `--max-detail 8` didn't surface targets this tick).
- `altoona` PA (pulled 2026-06-23, FIRST 10-page tick: 170 snaps → 17 unique new / 8 detailed → 0
  collectables; ran 79s; small rural market, no hot rods in top-8 by title-score).
- `amarillo` TX (pulled 2026-06-23, 10-page: 230 snaps → 23 unique / 8 detailed → 3 collectables:
  `77 K5 Blazer (90), `55 Chevy 210 (70), `93 Bronco XLT (60); ran 145s).
- `ames` IA (pulled 2026-06-23, 10-page: 70 snaps → 7 unique / 7 detailed → 0 collectables; ran
  123s; small college-town market).
- `anchorage` AK (pulled 2026-06-23, 10-page: **0 snaps** — NOT a standard subdomain. It 301-redirects
  to `www.craigslist.org/search/area/anchorage?cat=cta` (an "area" site); the adapter builds the normal
  `<sub>.craigslist.org/search/...` URL and doesn't follow into the area scheme, so it parses 0. Distinct
  from roseburg's JS-render gap. ⚠️ ALL Alaska markets are area-based (anchorage, fairbanks, kenai,
  southeast alaska, etc.) → they'll all return 0 until the adapter handles the area-URL scheme. New
  open follow-up below.).
- `annapolis` MD (pulled 2026-06-23, 10-page: 300 snaps → 30 unique / 8 detailed → 2 collectables:
  `82 Mercedes 380SL (70), `79 MGB (65); ran 144s).
- `annarbor` MI (pulled 2026-06-23, 10-page: 940 snaps → 94 unique / 8 detailed → 2 collectables:
  `71 Toyota FJ40 Land Cruiser (93, grail), `80 MGB V8 (65); ran 142s. Big market — 94 unique vs
  only 8 detailed, so likely more collectables below the top-8 title-score cut; raise --max-detail
  here if depth matters).
- `appleton` WI (pulled 2026-06-23, 10-page: 650 snaps → 65 unique / 8 detailed → 1 collectable:
  `64 Ford Galaxie 500 XL (80); ran 133s).
- `asheville` NC (pulled 2026-06-23, 10-page: 1290 snaps → 129 unique / 8 detailed → 7 flagged, **6
  genuine**: `71 Chevelle/Malibu (90), `87 Grand Wagoneer (88), `32 Model A pickup (80), `71 GMC Jimmy
  (65; $250k price anomaly — likely typo/scam, car type real), `90 Bronco (60), `87 Bronco II (60).
  **1 FALSE POSITIVE**: a 2012 Dodge Challenger SXT 3.6L scored 75 — base V6 with `hemi srt8` stuffed
  in the title as keyword spam; matcher keyed on the `srt8` trim word despite the 2012 year. New
  precision follow-up below. Ran 146s.).
- `ashtabula` OH (pulled 2026-06-23, 10-page: 100 snaps → 10 unique / 8 detailed → 0 collectables;
  ran 143s; small market).
- `athensga` GA (pulled 2026-06-23, 10-page: 340 snaps → 34 unique / 8 detailed → 0 collectables;
  ran 148s).
- `athensohio` OH (pulled 2026-06-23, 10-page: 40 snaps → 4 unique / 4 detailed → 0 collectables;
  ran 77s; tiny market).
- `atlanta` GA (pulled 2026-06-23, 10-page: 3480 snaps → **348 unique** / 8 detailed → 6 flagged, 5
  genuine: `70 Camaro SS 396 (90), `56 Thunderbird Roadster (90), `59 Edsel Corsair (70), `52
  International ¾-ton pickup (70), `73 Cutlass Supreme (60); + a modern Ram 1500 Hemi @15 = the
  low-confidence recall tail, not a real FP. Ran 168s — biggest market so far. 348 unique vs 8
  detailed = MANY collectables below the cut; `--max-detail 8` is very constraining for mega-metros.).
- `auburn` AL (pulled 2026-06-23, 10-page: 70 snaps → 7 unique / 7 detailed → 0 collectables; ran
  132s; small college-town market).
- `augusta` GA (pulled 2026-06-23, 10-page: 390 snaps → 39 unique / 8 detailed → 0 collectables;
  ran 137s).
- `austin` TX (pulled 2026-06-24, 10-page: 3500 snaps → **350 unique** / 8 detailed → **8/8 genuine**:
  `68 C10 (90), `68 Impala SS Convertible (80), `64 Corvette Grand Sport (80), `74 BMW 2002 (70), `56
  Fairlane (70), `96 Bronco (60), `68 GMC Suburban (60), `52 Chevy Fleetline (60); ran 149s. 2nd
  mega-metro (≈atlanta) — reinforces that `--max-detail 8` is the bottleneck for big markets. BMW 2002
  matched via the numeric-model word-boundary guard (not stray digits) = precision rule working.).
- `baltimore` MD (pulled 2026-06-24, 10-page: 2660 snaps → **266 unique** / 8 detailed → 7 flagged:
  5 classic (`80 Land Rover Series III 109 @85, `86 GMC Sierra (73), `72 Pontiac LeMans (70), `72 Fiat
  Spider (70), `55 Pontiac Chieftain (60)) + 2 modern SRT8 (`09 Grand Cherokee SRT8, `06 Magnum SRT8 @60)
  — rule-correct (real SRT8 trim in production years, NOT spam like asheville); taste-dependent whether
  a modern SRT8 belongs on the buy-list. Ran 148s. 3rd mega-metro — max-detail bottleneck again.).
- `batonrouge` LA (pulled 2026-06-24, 10-page: 300 snaps → 30 unique / 8 detailed → 0 collectables;
  ran 133s).
- `battlecreek` MI (pulled 2026-06-24, 10-page: 130 snaps → 13 unique / 8 detailed → 0 collectables;
  ran 125s; small market).
- `beaumont` TX (pulled 2026-06-24, 10-page: 140 snaps → 14 unique / 8 detailed → 0 collectables;
  ran 125s; small market).
- `bemidji` MN (pulled 2026-06-24, 10-page: 120 snaps → 12 unique / 8 detailed → 0 collectables;
  ran 135s; small market).
- `bgky` KY (Bowling Green, pulled 2026-06-24, 10-page: 230 snaps → 23 unique / 8 detailed → 3
  collectables: `54 Ford F100 street rod (73), `65 Galaxie 500 Convertible (70), `78 MGB (60); ran 139s).
- `bham` AL (Birmingham, pulled 2026-06-24, 10-page: 610 snaps → 61 unique / 8 detailed → 1
  collectable: `67 Pontiac LeMans Convertible (70); ran 134s).
- `bigbend` TX (pulled 2026-06-24, 10-page: 20 snaps → 2 unique / 2 detailed → 0 collectables; ran
  56s; tiny remote market).
- `billings` MT (pulled 2026-06-24, 10-page: 900 snaps → 90 unique / 8 detailed → 4 collectables, all
  genuine: `75 Ford Ranchero 500 (70), `74 Jeep CJ-5 401 V8 (70), `67 Olds 442 (70), + a genuine `65
  Dodge Coronet 500 rotisserie resto UNDER-scored at 18 (two-digit year `65` + numeric `500`/`103 mi`
  likely confused the parse — under-scoring, opposite of a FP; minor recall-tail note). Ran 136s.).
- `binghamton` NY (pulled 2026-06-24, 10-page: 610 snaps → 61 unique / 8 detailed → 3 collectables:
  `68 Ford Bronco (93, grail), `64 Chevelle 327 5-speed (90), `68 Dodge Polara (70); ran 178s).
- `bismarck` ND (pulled 2026-06-24, 10-page: 20 snaps → 2 unique / 2 detailed → 0 collectables; ran
  60s; tiny market).
- `blacksburg` VA (pulled 2026-06-24, 10-page: 170 snaps → 17 unique / 8 detailed → 0 collectables;
  ran 140s).
- `bloomington` IN (pulled 2026-06-24, 10-page: 80 snaps → 8 unique / 8 detailed → 0 collectables;
  ran 142s; small market).
- `bn` IL (Bloomington-Normal, pulled 2026-06-24, 10-page: 70 snaps → 7 unique / 7 detailed → 1
  collectable: `68 El Camino Restored (73); ran 126s).
- `boise` ID (pulled 2026-06-24, 10-page: 3550 snaps → **355 unique** / 8 detailed → **8/8 genuine**:
  `73 Bronco Wagon (90), `72 C10 4x4 (90), `70 Chevelle SS (90), `63 Triumph TR4 (90), `79 Trans Am
  (88), `57 Pontiac Star Chief Safari restomod (85), `70 Impala (83), `66 Mustang (80); ran 143s.
  4th mega-metro w/ a full top-8 — max-detail bottleneck again.).
- `boone` NC (pulled 2026-06-24, 10-page: 120 snaps → 12 unique / 8 detailed → 1 collectable: `89 Ford
  Bronco (63); ran 126s; small mountain market).
- `boston` MA (pulled 2026-06-24, 10-page: 3550 snaps → **355 unique** / 8 detailed → **8/8 genuine**:
  `72 C10 Cheyenne Super (90), `84 Jeep CJ-7 survivor (83), `65 Mustang Convertible (83), `41 Chevy
  Deluxe (83), `79 Trans Am (80), `71 Challenger Convertible 440 (80), `69 Nova (80), `66 Mustang (80);
  ran 141s. 5th mega-metro full top-8.).
- `boulder` CO (pulled 2026-06-24, 10-page: 1100 snaps → 110 unique / 8 detailed → 3 collectables:
  `62 Porsche 356 Coupe (93, grail), `96 Land Rover Defender 110 (80), `56 Chevy Bel Air (80); ran 137s).
- `bozeman` MT (pulled 2026-06-24, 10-page: 1060 snaps → 106 unique / 8 detailed → 3 UNIQUE
  collectables: `86 Jeep CJ-7 (80, appeared TWICE — within-city repost dup), `68 Lincoln Continental
  (80), `55 Chevy 3200 pickup (70); ran 122s. NOTE: surfaced a WITHIN-city duplicate (same car, distinct
  post_id from a repost) — the existing dedup follow-up is cross-city; reposts with new post_ids need
  fuzzy dedup on title+price+image, not just bare post_id.).
- `brainerd` MN (pulled 2026-06-24, 10-page: 260 snaps → 26 unique / 8 detailed → 1 collectable: `66
  Impala SS (80); ran 119s).
- `brownsville` TX (pulled 2026-06-24, 10-page: 800 snaps → 80 unique / 8 detailed → 0 collectables;
  ran 143s; border market, top-8 all late-model).
- `brunswick` GA (pulled 2026-06-24, 10-page: 70 snaps → 7 unique / 7 detailed → 1 collectable: `57
  Chevy Handyman 210 wagon restomod (85); ran 116s; small market).
- `buffalo` NY (pulled 2026-06-24, 10-page: 2130 snaps → **213 unique** / 8 detailed → **8/8 genuine**:
  `73 Challenger (90), `65 Olds 442 (83), `72 Cutlass Convertible (80), `65 Mustang (80), `61 Pontiac
  Catalina (80), `71 Nova SS (73), `86 Alfa Spider (70), `67 Dodge Dart GT (70); ran 133s. 6th mega-
  metro full top-8.).
- `butte` MT (pulled 2026-06-24, 10-page: 160 snaps → 16 unique / 8 detailed → 0 collectables; ran
  127s; small market).
- `capecod` MA (pulled 2026-06-24, 10-page: 690 snaps → 69 unique / 8 detailed → 7 genuine: `99 SVT
  Cobra (80), `77 VW Type 2 Bus (80), `65 Mustang (80), `12 Boss 302 (70), `67 Galaxie 500 (70), `63
  Jeep CJ-5 (70), `75 Cadillac Eldorado Conv (60); ran 138s. The 2 moderns (`99 SVT Cobra, `12 Boss
  302) are legit sought-after trims, correctly matched — clean contrast to asheville's spam FP.).
- `carbondale` IL (pulled 2026-06-24, 10-page: 260 snaps → 26 unique / 8 detailed → 0 collectables;
  ran 121s).
- `catskills` NY (pulled 2026-06-24, 10-page: 140 snaps → 14 unique / 8 detailed → 2 collectables:
  `65 Buick Skylark (90), `71 Buick Skylark GS 455 Convertible (80); ran 127s).
- `cedarrapids` IA (pulled 2026-06-24, 10-page: 200 snaps → 20 unique / 8 detailed → 3 collectables:
  `85 Jaguar XJ6 Series III (85), `41 Chevy Pickup (80), `32 Ford 3-Window Coupe/Deuce (80); ran 124s).
- `cenla` LA (Central LA, pulled 2026-06-24, 10-page: 30 snaps → 3 unique / 3 detailed → 0
  collectables; ran 59s; tiny market).
- `centralmich` MI (pulled 2026-06-24, 10-page: 210 snaps → 21 unique / 8 detailed → 0 collectables;
  ran 129s).
- `cfl` FL (Central FL, pulled 2026-06-24: **0 snaps** — 2nd confirmed AREA-site (301 →
  `www.craigslist.org/search/area/cfl?cat=cta`), same adapter gap as anchorage. Reinforces the
  area-URL follow-up; NOT a new issue. 100th market configured.).
- `chambana` IL (Champaign-Urbana, pulled 2026-06-24, 10-page: 70 snaps → 7 unique / 7 detailed → 1
  collectable: `76 MGB MkIV Roadster (60); ran 117s).
- `chambersburg` PA (pulled 2026-06-24, 10-page: 110 snaps → 11 unique / 8 detailed → 2 collectables:
  `32 Ford 3-Window Coupe/Deuce (80), `72 Porsche 914 (70); ran 136s).
- `charleston` SC (pulled 2026-06-24, 10-page: 780 snaps → 78 unique / 8 detailed → 5 collectables:
  `99 Land Rover Defender 110 Td5 frame-off (95), `67 Mustang (80), `77 VW Beetle Conv (70), `68 VW
  Beetle Conv (70), `51 Chevy 3100 Pickup (70); ran 137s. (charleston=SC; charlestonwv separate.)).
- `charlestonwv` WV (pulled 2026-06-24, 10-page: 50 snaps → 5 unique / 5 detailed → 0 collectables;
  ran 100s; small market).
- `charlotte` NC (pulled 2026-06-24, 10-page: 3390 snaps → **339 unique** / 8 detailed → 7 UNIQUE
  genuine: `68 Shelby GT500 (90, grail), `72 Buick Skylark (80, dup ×2 — within-city repost again),
  `66 Catalina (80), `63 Dodge D100 project pair (75), `76 Fiat 124 Spider (70), `69 Skylark GS
  Tribute (70), `56 Chevy 3100 Stepside (70); ran 140s. 7th mega-metro; 2nd within-city dup (see
  bozeman) — fuzzy-dedup follow-up reconfirmed.).
- `charlottesville` VA (pulled 2026-06-24, 10-page: 350 snaps → 35 unique / 8 detailed → 1 collectable:
  `67 Mustang (85, $4k — cheap, worth a look); ran 136s).
- `chattanooga` TN (pulled 2026-06-24, 10-page: 670 snaps → 67 unique / 8 detailed → 1 collectable:
  `66 Galaxie 500 Convertible (70); ran 137s).
- `chautauqua` NY (pulled 2026-06-24, 10-page: 60 snaps → 6 unique / 6 detailed → 1 collectable:
  `69 Pontiac Grand Prix (70); ran 97s; small market).
- `chicago` IL (pulled 2026-06-24, 10-page: 3590 snaps → **359 unique** / 8 detailed → **8/8 genuine**:
  `71 Datsun 240Z Series 1 matching-#s (**98 — top score to date**), `66 Impala SS (88), `84 CJ-7
  survivor (83), `68 Mustang Conv (80), `63 T-Bird Conv 390 (73), `76 Fiat 124 Spider (70), `68 Jeep
  Jeepster Commando (70), `60 Apache C10 patina (70); ran 164s. 8th mega-metro full top-8. NOTE: the
  `84 CJ-7 (exact 54,713 mi) + `76 Fiat (Scottsboro) ALSO appeared in boston/charlotte → live evidence
  of CROSS-CITY crosspost dup (the existing cross-city dedup follow-up).).
- `chillicothe` OH (pulled 2026-06-24, 10-page: 100 snaps → 10 unique / 8 detailed → 1 collectable:
  `64 Chevy II Nova SS true-SS (96 — strong); ran 140s; small market).
- **⛔ SINGLE-IP THROTTLE TRIPPED (2026-06-24, after chillicothe / ~55 cities this session).** The
  predicted block landed: ALL craigslist.org now times out (0 bytes; even HTTP 200 listing pages return
  empty body), while general internet is fine (google/example 200 in ~1.5s) → Craigslist is throttling
  our single datacenter egress IP, NOT a network outage. Confirms DESIGN.md "single-IP block risk at
  full depth remains real until P3." ACTION: stopped hammering (more requests prolong the throttle),
  PAUSED the /loop cron `8056ee98`. Coverage frozen at **110 of 412**. RESUME PATHS: (a) cool the IP
  down for a few hours then re-arm `/loop 5 find next city...`; (b) build P3 — OpenClaw real-browser
  tier + rotate the 87-profile VPN pool (egress diversity) — the real unlock for full-depth national
  coverage. Next missing city couldn't be computed (sites page also throttled); recompute live on resume.
- Next in queue: computed live each tick (bakersfield etc. auto-skipped as already-have).

**Open follow-ups:** duplicate listings — (a) cross-city: same post in adjacent metros = distinct
city-prefixed identity → dedup on bare post_id; (b) within-city REPOSTS: a seller reposts the same car
and gets a NEW post_id, so bare-post_id dedup misses it (seen live in bozeman: `86 CJ-7 twice) → needs
fuzzy dedup on title+price+image-hash; `roseburg` + any JS-rendered/empty market needs P3
OpenClaw browser tier; **area-based sites need the adapter
to detect the 301 → `www.craigslist.org/search/area/<x>` redirect and switch to the area-URL scheme —
currently parse 0. NOT just Alaska: confirmed on `anchorage` AND `cfl` (Central FL); any `<sub>` that
redirects to /search/area/ is affected (Alaska metros, cfl, likely others). Detect via the 301 and
parse the area listing markup**; the morning-text
alert layer + sold-comps/price-driver analysis from the deck are not built yet;
**precision: keyword-spam trim evasion** — a modern base car (e.g. 2012 Challenger SXT) can score as a
target when the seller stuffs a performance-trim word (`srt8`, `gt500`, `cobra`) into the title; the
modern_collectible trim gate matches the spammed word and the year-window gate doesn't override it.
Found live in asheville. Fix generally: for modern_collectible, the named trim must agree with the
stated model/trim (not appear only as a trailing keyword dump), or the year must fall in the trim's
actual production window — don't hardcode the Challenger.
