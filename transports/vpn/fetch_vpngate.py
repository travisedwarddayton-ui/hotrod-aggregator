"""Download a batch of public OpenVPN profiles from VPN Gate into the pool dir.

VPN Gate (Univ. of Tsukuba) publishes a live CSV API; the last column is a base64-encoded .ovpn.
This is a REAL, free source — but public/shared IPs are often pre-blocked and untrusted, so the pool
health-checks before use and authenticated sources (Facebook) must NOT use these. For production,
swap the source for paid WireGuard (Mullvad) or a residential proxy — the pool is source-agnostic.

Usage: python -m transports.vpn.fetch_vpngate [--prefer-country US] [--min-speed-mbps 5]
"""
from __future__ import annotations

import argparse
import base64
import csv
import io
import json
from pathlib import Path

import httpx

API = "https://www.vpngate.net/api/iphone/"
POOL_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "vpn_profiles"


def fetch_csv(cached: Path | None = None) -> str:
    if cached and cached.exists():
        return cached.read_text(errors="ignore")
    return httpx.get(API, timeout=40).text


def parse_and_write(csv_text: str, prefer_country: str | None, min_speed_mbps: float) -> dict:
    POOL_DIR.mkdir(parents=True, exist_ok=True)
    # strip VPN Gate's leading "*vpn_servers" line and trailing "*" line
    lines = [ln for ln in csv_text.splitlines() if ln and not ln.startswith("*")]
    header = lines[0].lstrip("#").split(",")
    reader = csv.DictReader(lines[1:], fieldnames=header)
    manifest = []
    written = 0
    for row in reader:
        cfg_b64 = (row.get("OpenVPN_ConfigData_Base64") or "").strip()
        if not cfg_b64:
            continue
        country = (row.get("CountryShort") or "XX").strip()
        ip = (row.get("IP") or "").strip()
        try:
            speed_mbps = int(row.get("Speed") or 0) / 1_000_000
        except ValueError:
            speed_mbps = 0.0
        if speed_mbps < min_speed_mbps:
            continue
        if prefer_country and country.upper() != prefer_country.upper():
            continue
        try:
            cfg = base64.b64decode(cfg_b64).decode("utf-8", errors="ignore")
        except Exception:  # noqa
            continue
        name = f"{country}_{ip.replace('.', '-')}"
        (POOL_DIR / f"{name}.ovpn").write_text(cfg)
        manifest.append({"name": name, "country": country, "ip": ip,
                         "speed_mbps": round(speed_mbps, 2),
                         "score": row.get("Score"), "ping": row.get("Ping")})
        written += 1
    (POOL_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return {"written": written, "countries": sorted({m["country"] for m in manifest})}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefer-country", default=None, help="e.g. US (filter egress country)")
    ap.add_argument("--min-speed-mbps", type=float, default=3.0)
    ap.add_argument("--cached", default=None, help="path to an already-downloaded VPN Gate CSV")
    args = ap.parse_args()
    csv_text = fetch_csv(Path(args.cached) if args.cached else None)
    result = parse_and_write(csv_text, args.prefer_country, args.min_speed_mbps)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
