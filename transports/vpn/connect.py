"""Tunnel bring-up + egress health-check for a single profile.

SAFETY: uses `--route-nopull` so OpenVPN does NOT replace the host default route (won't disrupt the
box, the running scraper, or vLLM). The tunnel comes up on a named tun device; we probe egress by
binding curl to that interface. This is the health-check primitive used by the pool.

PRODUCTION per-agent isolation (P3): one network namespace per agent, each with its own openvpn +
tun → concurrent, independent egress per agent. This module's single-tunnel probe proves the
mechanism without mass-launching.
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import time

from .pool import VpnPool


def health_check_profile(ovpn_path: str, dev: str = "tunhr0", up_timeout: int = 35) -> str | None:
    """Bring up the profile, return the egress IP seen through the tunnel, then tear down.
    Returns None if it fails to connect in time. Always cleans up the openvpn process.

    Reads openvpn output via the subprocess pipe (parent-owned, so root-vs-user uid is a non-issue)."""
    cmd = ["sudo", "openvpn", "--config", ovpn_path, "--dev", dev, "--route-nopull",
           "--connect-timeout", "12", "--connect-retry-max", "1", "--verb", "3"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            preexec_fn=os.setsid, text=True)
    try:
        os.set_blocking(proc.stdout.fileno(), False)
        deadline = time.time() + up_timeout
        buf = ""
        up = False
        while time.time() < deadline:
            chunk = proc.stdout.read()
            if chunk:
                buf += chunk
                if "Initialization Sequence Completed" in buf:
                    up = True
                    break
            if proc.poll() is not None:
                return None  # openvpn exited early (dead server / auth fail)
            time.sleep(0.5)
        if not up:
            return None
        time.sleep(1)
        try:
            out = subprocess.run(["curl", "-s", "--max-time", "15", "--interface", dev,
                                  "https://api.ipify.org"], capture_output=True, text=True, timeout=20)
            ip = out.stdout.strip()
            return ip or None
        except subprocess.SubprocessError:
            return None
    finally:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--want-healthy", type=int, default=1, help="stop after N healthy profiles")
    ap.add_argument("--max-attempts", type=int, default=8)
    args = ap.parse_args()

    pool = VpnPool()
    baseline = subprocess.run(["curl", "-s", "--max-time", "10", "https://api.ipify.org"],
                              capture_output=True, text=True).stdout.strip()
    print(f"baseline egress (no VPN): {baseline}")
    healthy = 0
    for attempt in range(args.max_attempts):
        prof = pool.select()
        if prof is None:
            print("pool exhausted")
            break
        print(f"[{attempt+1}] checking {prof.name} ...", flush=True)
        ip = health_check_profile(prof.path)
        if ip and ip != baseline:
            pool.report_healthy(prof.name, ip)
            print(f"    HEALTHY — egress {ip}  (differs from baseline ✓)")
            healthy += 1
            if healthy >= args.want_healthy:
                break
        else:
            pool.report_dead_or_fail(prof.name)
            print(f"    dead/failed (egress={ip})")
    print(f"\nhealthy found: {healthy}")
    print("pool counts:", pool.counts())


if __name__ == "__main__":
    main()
