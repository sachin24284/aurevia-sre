"""payments-api: accepts payment requests, checks fraud, persists, emits ledger events.

POST /v1/payments        create (idempotent on idempotency_key)
GET  /v1/payments/{id}   fetch
GET  /readyz             readiness (checks Postgres)
Status codes: 201 approved | 200 idempotent replay | 402 declined by fraud (business outcome, not an error)
              422 invalid | 503 dependency failure (counts against the availability SLO)
"""
import contextlib
import json
import os
import time
import urllib.error
import urllib.request
import uuid

from common import obs
from common.store import DuplicateKey, MemoryBus, MemoryStore, PgStore, RedisBus, wait_for

CURRENCIES = {"USD", "EUR", "GBP", "INR"}

PAYMENTS = obs.Counter("payments_total", "Payments by final status.", ["status"])
PAYMENT_AMOUNT = obs.Counter("payment_amount_total", "Approved payment volume (major units).", ["currency"])
PAYMENT_DURATION = obs.Histogram("payment_duration_seconds", "End-to-end payment creation time.", ["status"])
DEP_DURATION = obs.Histogram("dependency_duration_seconds", "Latency of downstream dependencies.", ["dep"])
DEP_ERRORS = obs.Counter("dependency_errors_total", "Failed downstream calls.", ["dep"])


class DependencyError(Exception):
    pass


class FraudClient:
    def __init__(self, url, timeout=1.0):
        self.url, self.timeout = url.rstrip("/"), timeout

    def score(self, payment):
        headers = {"Content-Type": "application/json"}
        tp = obs.current_traceparent()
        if tp:
            headers["traceparent"] = tp
        req = urllib.request.Request(self.url + "/v1/score", data=json.dumps(payment).encode(),
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read())
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
            raise DependencyError(f"fraud: {e}") from e


class Deps:
    def __init__(self, store, bus, fraud):
        self.store, self.bus, self.fraud = store, bus, fraud


@contextlib.contextmanager
def timed(dep, span_name):
    t0 = time.perf_counter()
    try:
        with obs.span(span_name, kind=3, attrs={"peer.service": dep}):
            yield
    except Exception:
        DEP_ERRORS.inc(dep=dep)
        raise
    finally:
        DEP_DURATION.observe(time.perf_counter() - t0, dep=dep)


def validate(d):
    if not isinstance(d, dict):
        return "body must be a JSON object"
    for f in ("from_account", "to_account", "idempotency_key"):
        if not isinstance(d.get(f), str) or not d[f].strip():
            return f"{f} is required"
    if d["from_account"] == d["to_account"]:
        return "from_account and to_account must differ"
    if d.get("currency") not in CURRENCIES:
        return f"currency must be one of {sorted(CURRENCIES)}"
    amt = d.get("amount")
    if isinstance(amt, bool) or not isinstance(amt, (int, float)) or not 0 < amt <= 1_000_000:
        return "amount must be a number between 0 and 1,000,000"
    return None


def public(p):
    return {"id": p["id"], "status": p["status"], "amount": p["amount_cents"] / 100, "currency": p["currency"],
            "from_account": p["from_account"], "to_account": p["to_account"]}


def build_app(deps):
    app = obs.App()

    @app.route("GET", "/readyz", observe=False)
    def readyz(req):
        try:
            deps.store.ready()
            return 200, {"status": "ready"}
        except Exception as e:  # noqa: BLE001
            return 503, {"status": "not ready", "error": str(e)}

    @app.route("POST", "/v1/payments", chaos=True)
    def create(req):
        t0 = time.perf_counter()
        d = req.json()
        err = validate(d)
        if err:
            return 422, {"error": err}
        key = d["idempotency_key"]

        # 1) idempotency fast path (Redis). Redis being down must not block payments: fail open.
        try:
            with timed("redis", "redis.get"):
                pid = deps.bus.get_key(key)
            if pid:
                existing = deps.store.get_payment(pid)
                if existing:
                    return 200, public(existing)
        except DuplicateKey:
            pass
        except Exception as e:  # noqa: BLE001
            obs.log("warn", "idempotency cache unavailable", error=str(e))

        payment = {"id": str(uuid.uuid4()), "idempotency_key": key, "from_account": d["from_account"],
                   "to_account": d["to_account"], "amount_cents": round(d["amount"] * 100),
                   "currency": d["currency"]}

        # 2) fraud screening (fail closed: no screening => no payment)
        try:
            with timed("fraud", "fraud.score"):
                verdict = deps.fraud.score({**payment, "amount": d["amount"]})
        except Exception as e:  # noqa: BLE001
            PAYMENTS.inc(status="failed")
            PAYMENT_DURATION.observe(time.perf_counter() - t0, status="failed")
            obs.log("error", "fraud check failed", error=str(e))
            return 503, {"error": "fraud_unavailable"}
        payment["status"] = "declined" if verdict.get("decision") == "decline" else "approved"

        # 3) persist (source of truth)
        try:
            with timed("postgres", "db.insert_payment"):
                deps.store.insert_payment(payment)
        except DuplicateKey:
            existing = deps.store.get_by_key(key)
            return 200, public(existing)
        except Exception as e:  # noqa: BLE001
            PAYMENTS.inc(status="failed")
            PAYMENT_DURATION.observe(time.perf_counter() - t0, status="failed")
            obs.log("error", "database write failed", error=str(e))
            return 503, {"error": "storage_unavailable"}

        # 4) best-effort: idempotency cache + ledger event. The ledger worker is async, so a Redis
        #    blip delays the ledger but never fails a payment that is already durable.
        try:
            with timed("redis", "redis.publish"):
                deps.bus.set_key(key, payment["id"])
                if payment["status"] == "approved":
                    deps.bus.publish({"payment_id": payment["id"], "from_account": payment["from_account"],
                                      "to_account": payment["to_account"], "amount_cents": payment["amount_cents"],
                                      "currency": payment["currency"]})
        except Exception as e:  # noqa: BLE001
            obs.log("warn", "event publish failed", error=str(e), payment_id=payment["id"])

        PAYMENTS.inc(status=payment["status"])
        PAYMENT_DURATION.observe(time.perf_counter() - t0, status=payment["status"])
        if payment["status"] == "approved":
            PAYMENT_AMOUNT.inc(d["amount"], currency=payment["currency"])
            return 201, public(payment)
        return 402, public(payment)

    @app.route("GET", "/v1/payments/{id}")
    def get(req):
        try:
            with timed("postgres", "db.get_payment"):
                p = deps.store.get_payment(req.params["id"])
        except Exception:  # noqa: BLE001
            return 503, {"error": "storage_unavailable"}
        return (200, public(p)) if p else (404, {"error": "not found"})

    return app


def build_deps():
    dsn, redis_url = os.getenv("DATABASE_URL"), os.getenv("REDIS_URL")
    store = wait_for(lambda: PgStore(dsn), "postgres") if dsn else MemoryStore()
    bus = RedisBus(redis_url) if redis_url else MemoryBus()
    return Deps(store, bus, FraudClient(os.getenv("FRAUD_URL", "http://fraud:8001")))


def main():
    obs.SERVICE = os.getenv("SERVICE_NAME", "payments")
    build_app(build_deps()).serve(int(os.getenv("PORT", "8000")))


if __name__ == "__main__":
    main()
