#!/usr/bin/env python3
"""End-to-end smoke test against the running stack (stdlib only, ~6 minutes).

Proves the full chain: payment API -> DB/Redis/ledger -> metrics, logs, traces -> rules -> Alertmanager
-> receiver, plus Grafana provisioning.   python scripts/smoke_test.py [--quick]
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

GATEWAY = os.getenv("GATEWAY_URL", "http://localhost:8080")
PAYMENTS = os.getenv("PAYMENTS_URL", "http://localhost:8000")
FRAUD = os.getenv("FRAUD_URL", "http://localhost:8001")
PROM = os.getenv("PROM_URL", "http://localhost:9090")
AM = os.getenv("AM_URL", "http://localhost:9093")
GRAFANA = os.getenv("GRAFANA_URL", "http://localhost:3000")
SINK = os.getenv("SINK_URL", "http://localhost:5001")
GF_AUTH = "admin:" + os.getenv("GRAFANA_PASSWORD", "admin")

REQUIRED_JOBS = {"payments", "fraud", "ledger", "postgres", "redis", "nginx", "node", "blackbox-http",
                 "prometheus", "alertmanager", "grafana", "loki", "tempo"}
OPTIONAL_JOBS = {"cadvisor"}  # needs host mounts that some Docker setups do not allow
EXPECTED_ALERTS = {"InstanceDown", "PaymentsHighErrorRate", "PaymentsAvailabilityFastBurn", "PaymentsLatencyFastBurn",
                   "PaymentApprovalRateLow", "LedgerLagHigh", "PostgresDown", "RedisDown", "ProbeFailed"}
passed, failed = [], []


def http(url, method="GET", body=None, auth=None, timeout=10, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if auth:
        req.add_header("Authorization", "Basic " + base64.b64encode(auth.encode()).decode())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            status = r.status
    except urllib.error.HTTPError as e:
        txt, status = e.read().decode(), e.code
    try:
        parsed = json.loads(txt)
    except json.JSONDecodeError:
        parsed = txt
    return (status, parsed) if raw else parsed


def wait_for(desc, fn, timeout=120, interval=3):
    deadline, last = time.time() + timeout, None
    while time.time() < deadline:
        try:
            r = fn()
            if r:
                return r
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(interval)
    raise TimeoutError(f"timed out after {timeout}s waiting for: {desc} (last error: {last})")


def check(name, fn):
    t = time.time()
    try:
        fn()
        passed.append(name)
        print(f"  PASS  {name} ({time.time() - t:.0f}s)", flush=True)
    except Exception as e:  # noqa: BLE001
        failed.append(name)
        print(f"  FAIL  {name}: {e}", flush=True)


def query(expr):
    return http(f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr}))["data"]["result"]


def pay(**kw):
    body = {"from_account": "smoke-a", "to_account": "smoke-b", "amount": 12.34, "currency": "USD",
            "idempotency_key": str(uuid.uuid4())}
    body.update(kw)
    return http(GATEWAY + "/v1/payments", "POST", body, raw=True)


# ------------------------------------------------------------------ checks
def services_ready():
    wait_for("gateway", lambda: http(GATEWAY + "/healthz"), 180)
    wait_for("payments ready", lambda: http(PAYMENTS + "/readyz"), 180)
    wait_for("fraud", lambda: http(FRAUD + "/healthz"), 120)
    wait_for("prometheus", lambda: http(PROM + "/-/ready"), 120)
    wait_for("alertmanager", lambda: http(AM + "/-/ready"), 120)
    wait_for("alert sink", lambda: http(SINK + "/healthz"), 120)
    wait_for("grafana", lambda: http(GRAFANA + "/api/health"), 180)


def payment_flow():
    key = str(uuid.uuid4())
    code, p = pay(idempotency_key=key)
    assert code == 201 and p["status"] == "approved", (code, p)
    code2, p2 = pay(idempotency_key=key)
    assert code2 == 200 and p2["id"] == p["id"], "idempotent replay must return the original payment"
    status, got = http(f"{GATEWAY}/v1/payments/{p['id']}", raw=True)
    assert status == 200 and got["id"] == p["id"]
    code3, p3 = pay(from_account="blocked-smoke")
    assert code3 == 402 and p3["status"] == "declined", (code3, p3)
    code4, _ = pay(amount=-5)
    assert code4 == 422
    # persisted payment must reach the ledger asynchronously (double entry)
    wait_for("ledger processed events", lambda: query('sum(ledger_events_processed_total{result="ok"}) > 0'), 90)


def targets_up():
    def ok():
        t = http(PROM + "/api/v1/targets")["data"]["activeTargets"]
        up = {x["labels"]["job"] for x in t if x["health"] == "up"}
        missing = REQUIRED_JOBS - up
        if not missing and OPTIONAL_JOBS - up:
            print(f"        .. note: optional targets down: {sorted(OPTIONAL_JOBS - up)}", flush=True)
        return not missing
    wait_for("required scrape targets UP", ok, 180)


def rules_loaded():
    groups = http(PROM + "/api/v1/rules")["data"]["groups"]
    names = {r["name"] for g in groups for r in g["rules"]}
    missing = EXPECTED_ALERTS - names
    assert not missing, f"alert rules missing: {missing}"
    assert "slo:payments_availability:error_ratio_rate5m" in names
    assert not [r for g in groups for r in g["rules"] if r.get("health") == "err"], "some rules failing to evaluate"


def sli_recorded():
    wait_for("availability SLI series", lambda: query("slo:payments_availability:error_ratio_rate5m"), 180)


def watchdog_reaches_am():
    wait_for("Watchdog in Alertmanager",
             lambda: any(a["labels"]["alertname"] == "Watchdog" for a in http(AM + "/api/v2/alerts")), 90)


def grafana_ready():
    for uid in ("prometheus", "loki", "tempo"):
        r = http(f"{GRAFANA}/api/datasources/uid/{uid}/health", auth=GF_AUTH)
        assert r.get("status") == "OK", f"datasource {uid} unhealthy: {r}"
    res = http(GRAFANA + "/api/search?tag=aurevia", auth=GF_AUTH)
    uids = {d["uid"] for d in res}
    need = {"slo-overview", "payments-business", "infra", "logs-traces"}
    assert need <= uids, f"dashboards missing: {need - uids}"


def logs_flow():
    q = urllib.parse.urlencode({"query": '{job="aurevia", service="payments"}', "limit": 5})
    wait_for("payments logs in Loki",
             lambda: http(f"{GRAFANA}/api/datasources/proxy/uid/loki/loki/api/v1/query_range?{q}",
                          auth=GF_AUTH)["data"]["result"], 120)


def traces_flow():
    wait_for("traces in Tempo",
             lambda: http(f"{GRAFANA}/api/datasources/proxy/uid/tempo/api/search?limit=5", auth=GF_AUTH).get("traces"),
             120)


def chaos_alert_flow():
    http(SINK + "/alerts", "DELETE")
    http(FRAUD + "/chaos", "POST", {"error_rate": 1})
    try:
        wait_for("PaymentsHighErrorRate firing in Prometheus",
                 lambda: any(x["labels"]["alertname"] == "PaymentsHighErrorRate" and x["state"] == "firing"
                             for x in http(PROM + "/api/v1/alerts")["data"]["alerts"]), 300, 5)
        print("        .. firing in Prometheus", flush=True)
        wait_for("notification reached the chat receiver",
                 lambda: any(r["alertname"] == "PaymentsHighErrorRate" and r["status"] == "firing" and r["channel"] == "chat"
                             for r in http(SINK + "/alerts")), 120, 5)
        print("        .. routed by Alertmanager to the chat receiver", flush=True)
    finally:
        http(FRAUD + "/chaos", "POST", {"error_rate": 0})


def alert_resolves():
    wait_for("resolved notification",
             lambda: any(r["alertname"] == "PaymentsHighErrorRate" and r["status"] == "resolved"
                         for r in http(SINK + "/alerts")), 480, 10)


def main():
    quick = "--quick" in sys.argv
    print("== Aurevia SRE platform smoke test ==")
    check("services reachable", services_ready)
    check("payment API: create, replay, decline, validate, ledger", payment_flow)
    check("all required scrape targets UP", targets_up)
    check("alert + recording rules loaded and healthy", rules_loaded)
    check("SLI recording rules producing data", sli_recorded)
    check("Watchdog heartbeat reaches Alertmanager", watchdog_reaches_am)
    check("Grafana datasources healthy, dashboards provisioned", grafana_ready)
    check("logs: payments logs queryable in Loki", logs_flow)
    check("traces: spans queryable in Tempo", traces_flow)
    if not quick:
        check("chaos(fraud down) -> alert fires -> routed to receiver", chaos_alert_flow)
        check("recovery -> alert resolves", alert_resolves)
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
