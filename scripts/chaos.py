#!/usr/bin/env python3
"""Game-day failure injection for Aurevia.  Usage: python scripts/chaos.py <scenario>

  fraud-down      fraud service returns 100% errors  -> payments 503 -> HighErrorRate, SLO fast burn, DependencyErrors
  fraud-slow      fraud adds 700ms latency            -> latency SLO burn (no errors)
  payments-errors payments injects 50% HTTP 500       -> availability burn
  db-down         pause PostgreSQL                    -> payments 503, PostgresDown, ProbeFailed
  redis-down      pause Redis                         -> degraded: no idempotency cache, ledger events stop (no payment errors)
  ledger-stall    stop the ledger worker              -> LedgerLagHigh within ~2 minutes
  reset           undo everything
"""
import json
import pathlib
import subprocess
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAYMENTS, FRAUD = "http://localhost:8000", "http://localhost:8001"


def chaos(base, **kw):
    req = urllib.request.Request(base + "/chaos", data=json.dumps(kw).encode(), method="POST")
    print(base, "->", urllib.request.urlopen(req, timeout=5).read().decode())


def compose(*args):
    print("docker compose", " ".join(args))
    subprocess.run(["docker", "compose", *args], cwd=ROOT, check=True)


SCENARIOS = {
    "fraud-down": lambda: chaos(FRAUD, error_rate=1),
    "fraud-slow": lambda: chaos(FRAUD, latency_ms=700),
    "payments-errors": lambda: chaos(PAYMENTS, error_rate=0.5),
    "db-down": lambda: compose("pause", "postgres"),
    "redis-down": lambda: compose("pause", "redis"),
    "ledger-stall": lambda: compose("stop", "ledger"),
}


def reset():
    chaos(FRAUD, error_rate=0, latency_ms=0)
    chaos(PAYMENTS, error_rate=0, latency_ms=0)
    for svc in ("postgres", "redis"):
        subprocess.run(["docker", "compose", "unpause", svc], cwd=ROOT)  # ok if not paused
    compose("start", "ledger")


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    if name == "reset":
        reset()
    elif name in SCENARIOS:
        SCENARIOS[name]()
        print("injected. Watch http://localhost:3000 (SLO Overview) and http://localhost:5001/alerts")
    else:
        print(__doc__)
        sys.exit(1)
