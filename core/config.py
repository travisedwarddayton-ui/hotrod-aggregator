"""Config resolution: base ⊕ city override. City-as-data by default.

A city with no special needs is one city.yaml inheriting _base/city.yaml. The spine resolves
(source, city) here and never knows Portland from Denver.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parent.parent


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_city_config(source: str, city: str) -> dict:
    """config = _base/city.yaml ⊕ cities/<city>/city.yaml. Fails closed if city undefined."""
    base_path = REPO / source / "_base" / "city.yaml"
    city_path = REPO / source / "cities" / city / "city.yaml"
    if not city_path.exists():
        raise FileNotFoundError(
            f"No config for source='{source}' city='{city}' at {city_path}. "
            f"Add a city.yaml (config, not code) to onboard a city."
        )
    base = yaml.safe_load(base_path.read_text()) if base_path.exists() else {}
    city_cfg = yaml.safe_load(city_path.read_text()) or {}
    cfg = _deep_merge(base or {}, city_cfg)
    cfg["source"] = source
    cfg["city"] = city
    return cfg


def load_overrides(source: str, city: str):
    """Optional per-city escape hatch (cities/<city>/overrides.py). None if absent."""
    path = REPO / source / "cities" / city / "overrides.py"
    if not path.exists():
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"{source}_{city}_overrides", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
