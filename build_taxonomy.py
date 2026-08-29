"""Merge the 6-agent research dump (data/research/raw_entries.yaml) into hotrod_taxonomy.yaml.

Validates archetypes/value_tier against the controlled vocab, drops unknown keys, dedups+merges
by (make, normalized-model), rebuilds the makes section, and refreshes the archetypes section.
Idempotent: re-running yields the same result. Keeps engines/keywords/signals sections intact.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent
TAX = REPO / "knowledge" / "hotrod_taxonomy.yaml"
RAW = REPO / "data" / "research" / "raw_entries.yaml"

ALLOWED = {"make", "model", "archetypes", "desirable_years", "top_trims", "body", "value_tier", "notes"}
ARCH_VOCAB = {"traditional_hot_rod", "muscle_car", "restomod_pro_touring", "classic_truck",
              "custom_kustom", "early_4x4_suv", "full_classic_prewar", "gasser", "lowrider",
              "collectible_import", "modern_collectible"}
TIER_RANK = {"s": 4, "a": 3, "b": 2, "c": 1}

ARCHETYPE_DEFS = OrderedDict([
    ("traditional_hot_rod", {"label": "Traditional Hot Rod", "era": "pre-1949 American",
        "desc": "Early American cars modified for speed; the '32 Ford 'Deuce' is the archetype."}),
    ("muscle_car", {"label": "Muscle Car", "era": "1964-1974",
        "desc": "Mid-size American 2-doors with big/small-block V8s and factory performance trims."}),
    ("restomod_pro_touring", {"label": "Restomod / Pro-Touring", "era": "classic body + modern drivetrain",
        "desc": "Classic shell, modern drivetrain/suspension/brakes (LS/LT/Coyote, coilovers). V Rides core."}),
    ("classic_truck", {"label": "Classic Truck", "era": "1947-1987",
        "desc": "American/import pickups; one of the hottest restomod growth segments."}),
    ("custom_kustom", {"label": "Custom / Kustom", "era": "1949-1965",
        "desc": "Lowered/chopped customs and 'lead sleds'."}),
    ("early_4x4_suv", {"label": "Early 4x4 / SUV", "era": "1945-1991",
        "desc": "Collectible early off-roaders (Bronco, Blazer, Scout, FJ40, Wagoneer, Power Wagon)."}),
    ("full_classic_prewar", {"label": "Full Classic / Pre-War (CCCA)", "era": "1925-1948",
        "desc": "Blue-chip coachbuilt classics (Duesenberg, Cord, Auburn, Packard, Cadillac V16)."}),
    ("gasser", {"label": "Gasser / Drag", "era": "1933-1967",
        "desc": "Lightweight drag-style hot rods (Willys, Anglia, Henry J, Tri-Five, Topolino)."}),
    ("lowrider", {"label": "Lowrider", "era": "1939-1996",
        "desc": "Lowrider/bomb platforms (Impala, G-body, Cadillac, Lincoln, Fleetline)."}),
    ("collectible_import", {"label": "Collectible Import", "era": "varies",
        "desc": "High value-holding imports a US dealer shouldn't miss (911, SL, E-Type, 240Z, FJ40)."}),
    ("modern_collectible", {"label": "Modern / Future Collectible", "era": "1979+",
        "desc": "Tight-window modern collectibles (Fox-body, GNX, Syclone, Viper, Supra, GT-R, Ford GT)."}),
])


def norm_key(make: str, model: str) -> str:
    # Keep the parenthetical (it is the generation/year DISAMBIGUATOR): "Mustang (1964-1966)" and
    # "Mustang (S197 Boss/GT500)" are distinct collectables with disjoint year windows and must NOT
    # merge into one record. Stripping the parens unioned every Mustang generation's year ranges
    # under tier=a, so a 2010 base GT matched the classic window. Normalize, don't discard.
    m = re.sub(r"[^a-z0-9]+", " ", model.lower()).strip()
    return f"{make.lower()}:{m}"


def clean_entry(e: dict) -> dict | None:
    e = {k: v for k, v in e.items() if k in ALLOWED}
    if not e.get("make") or not e.get("model"):
        return None
    e["make"], e["model"] = str(e["make"]), str(e["model"])  # YAML may parse 510/2002 as int
    e["archetypes"] = [a for a in (e.get("archetypes") or []) if a in ARCH_VOCAB]
    if e.get("value_tier") not in TIER_RANK:
        e["value_tier"] = "c"
    for k in ("desirable_years", "top_trims", "body"):
        e.setdefault(k, [])
    e.setdefault("notes", "")
    return e


def merge_into(dst: dict, src: dict) -> None:
    for k in ("archetypes", "desirable_years", "top_trims", "body"):
        seen = list(dst.get(k, []))
        for v in src.get(k, []):
            if v not in seen:
                seen.append(v)
        dst[k] = seen
    if TIER_RANK[src["value_tier"]] > TIER_RANK[dst["value_tier"]]:
        dst["value_tier"] = src["value_tier"]
        if src.get("notes"):
            dst["notes"] = src["notes"]
    elif not dst.get("notes"):
        dst["notes"] = src.get("notes", "")


def main():
    tax = yaml.safe_load(TAX.read_text())
    raw = yaml.safe_load(RAW.read_text())

    # raw_entries.yaml is the authoritative research dump and fully covers the built taxonomy, so we
    # rebuild from it directly. We deliberately do NOT re-fold the existing makes section: a prior
    # build (with the paren-stripping norm_key) over-merged generations and unioned their year
    # ranges into the stored records — re-seeding from that would carry the pollution forward.
    entries = list(raw)

    merged: "OrderedDict[str, dict]" = OrderedDict()
    for e in entries:
        c = clean_entry(e)
        if not c:
            continue
        key = norm_key(c["make"], c["model"])
        if key in merged:
            merge_into(merged[key], c)
        else:
            merged[key] = c

    # group by make
    makes: "OrderedDict[str, dict]" = OrderedDict()
    for e in sorted(merged.values(), key=lambda x: (x["make"], -TIER_RANK[x["value_tier"]], x["model"])):
        make = e.pop("make")
        makes.setdefault(make, {"models": []})["models"].append(e)

    # rebuild doc preserving section order
    out = OrderedDict()
    out["version"] = 2
    out["updated"] = "2026-06-23"
    out["provenance"] = ("Seed + 6 parallel research agents (GM/Ford/Mopar/independents+prewar/"
                         "trucks-4x4/imports-customs-lowriders-modern), grounded in Hagerty/Mecum/"
                         "Barrett-Jackson/BaT/RM/CCCA. Living artifact: refine with Benny's keyword list.")
    out["archetypes"] = {k: v for k, v in ARCHETYPE_DEFS.items()}
    out["makes"] = {k: makes[k] for k in sorted(makes)}
    for sect in ("engines", "build_signals", "positive_keywords", "deal_signals",
                 "caution_keywords", "exclusions"):
        if sect in tax:
            out[sect] = tax[sect]

    header = ("# MASTER 'WHAT IS A HOT ROD' TAXONOMY — the noun layer the agents search for.\n"
              "# DATA not logic. Recall-biased: a missed deal costs more than a false positive.\n"
              "# Regenerate via build_taxonomy.py (merges data/research/raw_entries.yaml). value_tier s>a>b>c.\n\n")
    TAX.write_text(header + yaml.safe_dump(dict(out), sort_keys=False, allow_unicode=True, width=100))

    # stats
    total = sum(len(b["models"]) for b in makes.values())
    tiers = {"s": 0, "a": 0, "b": 0, "c": 0}
    archs: dict = {}
    for b in makes.values():
        for m in b["models"]:
            tiers[m["value_tier"]] += 1
            for a in m["archetypes"]:
                archs[a] = archs.get(a, 0) + 1
    print(f"makes: {len(makes)}   models: {total}")
    print(f"tiers: {tiers}")
    print("archetypes:", dict(sorted(archs.items(), key=lambda x: -x[1])))
    print("top makes by count:",
          dict(sorted(((k, len(v['models'])) for k, v in makes.items()), key=lambda x: -x[1])[:10]))


if __name__ == "__main__":
    main()
