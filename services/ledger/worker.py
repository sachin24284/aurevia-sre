"""ledger-worker: consumes approved-payment events and writes double-entry ledger rows.

Exposes /metrics on :8002. Key SLI: ledger_queue_depth (events not yet applied).
"""
import os
import socket
import threading
import time

from common import obs
from common.store import PgStore, RedisBus, wait_for

PROCESSED = obs.Counter("ledger_events_processed_total", "Ledger events handled.", ["result"])
QUEUE_DEPTH = obs.Gauge("ledger_queue_depth", "Events waiting to be applied to the ledger.")
PROCESS_DURATION = obs.Histogram("ledger_event_duration_seconds", "Time to apply one ledger event.")


def entries_for(event):
    """Double-entry: every payment debits the sender and credits the receiver by the same amount."""
    amount = int(event["amount_cents"])
    cur = event["currency"]
    return [
        {"account": event["from_account"], "direction": "debit", "amount_cents": amount, "currency": cur},
        {"account": event["to_account"], "direction": "credit", "amount_cents": amount, "currency": cur},
    ]


def process_event(store, event):
    t0 = time.perf_counter()
    with obs.span("ledger.apply", attrs={"payment.id": event["payment_id"]}):
        store.insert_ledger(event["payment_id"], entries_for(event))
    PROCESS_DURATION.observe(time.perf_counter() - t0)


def run_loop(store, bus, consumer):
    while True:
        try:
            for mid, fields in bus.read(consumer):
                # continue the trace started by payments-api when it propagated one
                try:
                    process_event(store, fields)
                    bus.ack(mid)
                    PROCESSED.inc(result="ok")
                except Exception as e:  # noqa: BLE001 - leave unacked so it is retried
                    PROCESSED.inc(result="error")
                    obs.log("error", "ledger apply failed", error=str(e), event=mid)
                    time.sleep(1)
        except Exception as e:  # noqa: BLE001
            obs.log("error", "redis read failed", error=str(e))
            time.sleep(2)


def main():
    obs.SERVICE = os.getenv("SERVICE_NAME", "ledger")
    store = wait_for(lambda: PgStore(os.environ["DATABASE_URL"]), "postgres")
    bus = RedisBus(os.environ["REDIS_URL"])
    wait_for(bus.ensure_group, "redis")
    QUEUE_DEPTH.set_function(bus.lag)
    app = obs.App()
    threading.Thread(target=lambda: app.serve(int(os.getenv("PORT", "8002"))), daemon=True).start()
    run_loop(store, bus, socket.gethostname())


if __name__ == "__main__":
    main()
