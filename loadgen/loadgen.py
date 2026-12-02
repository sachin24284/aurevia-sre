"""Synthetic customers: realistic payment traffic through the gateway."""
import json
import os
import random
import time
import urllib.error
import urllib.request
import uuid

TARGET = os.getenv("TARGET", "http://gateway:8080")
RPS = float(os.getenv("RPS", "10"))
ACCOUNTS = [f"acc-{i:04d}" for i in range(200)]
CURRENCIES = ["USD", "USD", "USD", "EUR", "GBP", "INR"]
recent = []


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(TARGET + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except json.JSONDecodeError:
            return e.code, {}
    except (urllib.error.URLError, OSError):
        return 0, {}


def new_payment():
    a, b = random.sample(ACCOUNTS, 2)
    if random.random() < 0.03:  # ~3% flagged accounts -> fraud declines (normal business noise)
        a = "blocked-" + a
    amount = round(random.choice([random.uniform(1, 80), random.uniform(80, 900), random.uniform(1000, 4500)]), 2)
    if random.random() < 0.005:
        amount = round(random.uniform(5001, 20000), 2)
    key = str(uuid.uuid4())
    if recent and random.random() < 0.02:  # client retries: same idempotency key
        key = random.choice(recent)
    else:
        recent.append(key)
        del recent[:-50]
    return {"from_account": a, "to_account": b, "amount": amount, "currency": random.choice(CURRENCIES),
            "idempotency_key": key}


if __name__ == "__main__":
    print(f"loadgen -> {TARGET} at ~{RPS} rps", flush=True)
    ids = []
    while True:
        if ids and random.random() < 0.15:
            call("GET", f"/v1/payments/{random.choice(ids)}")
        else:
            code, res = call("POST", "/v1/payments", new_payment())
            if code in (200, 201) and "id" in res:
                ids.append(res["id"])
                del ids[:-100]
        time.sleep(random.expovariate(RPS))
