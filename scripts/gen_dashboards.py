#!/usr/bin/env python3
"""Generates the Grafana dashboards (dashboards-as-code). Run: python scripts/gen_dashboards.py"""
import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "grafana" / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
TEMPO = {"type": "tempo", "uid": "tempo"}


class Dash:
    def __init__(self, uid, title, tags, refresh="10s", frm="now-30m"):
        self.d = {"uid": uid, "title": title, "tags": tags, "timezone": "browser", "schemaVersion": 39,
                  "version": 1, "refresh": refresh, "time": {"from": frm, "to": "now"}, "panels": [],
                  "links": [{"title": "All SRE dashboards", "type": "dashboards", "tags": ["aurevia"], "asDropdown": True}]}
        self.id = 0
        self.x = self.y = 0
        self.rowh = 0

    def _place(self, w, h):
        if self.x + w > 24:
            self.x, self.y, self.rowh = 0, self.y + self.rowh, 0
        pos = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.rowh = max(self.rowh, h)
        return pos

    def _panel(self, kind, title, w, h, targets, ds=PROM, defaults=None, extra=None):
        self.id += 1
        p = {"id": self.id, "type": kind, "title": title, "gridPos": self._place(w, h), "datasource": ds,
             "targets": [dict(t, refId=chr(65 + i), datasource=ds) for i, t in enumerate(targets)],
             "fieldConfig": {"defaults": defaults or {}, "overrides": []}}
        p.update(extra or {})
        self.d["panels"].append(p)

    def stat(self, title, expr, w=4, unit=None, steps=None, decimals=None):
        dflt = {}
        if unit:
            dflt["unit"] = unit
        if decimals is not None:
            dflt["decimals"] = decimals
        if steps:
            dflt["thresholds"] = {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in steps]}
        self._panel("stat", title, w, 4, [{"expr": expr}], defaults=dflt)

    def ts(self, title, targets, w=12, h=8, unit=None, thresholds=None, stack=False):
        dflt = {}
        if unit:
            dflt["unit"] = unit
        if thresholds:
            dflt["custom"] = {"thresholdsStyle": {"mode": "line"}}
            dflt["thresholds"] = {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in thresholds]}
        if stack:
            dflt.setdefault("custom", {})["stacking"] = {"mode": "normal"}
        self._panel("timeseries", title, w, h, [{"expr": e, "legendFormat": l} for e, l in targets], defaults=dflt)

    def table(self, title, expr, w=24, h=7):
        self._panel("table", title, w, h, [{"expr": expr, "format": "table", "instant": True}])

    def logs(self, title, expr, w=24, h=10):
        self._panel("logs", title, w, h, [{"expr": expr}], ds=LOKI,
                    extra={"options": {"showTime": True, "wrapLogMessage": True, "enableLogDetails": True}})

    def lokits(self, title, expr, legend, w=12, h=8):
        self._panel("timeseries", title, w, h, [{"expr": expr, "legendFormat": legend}], ds=LOKI)

    def traces(self, title, query, w=24, h=9):
        self._panel("table", title, w, h, [{"queryType": "traceql", "query": query, "limit": 20}], ds=TEMPO)

    def save(self, name):
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / name).write_text(json.dumps(self.d, indent=2) + "\n", encoding="utf-8")


def slo():
    d = Dash("slo-overview", "Aurevia - SLO Overview", ["aurevia", "slo"])
    G, O, R = "green", "orange", "red"
    d.stat("Availability SLI (1h)", "1 - slo:payments_availability:error_ratio_rate1h", unit="percentunit", decimals=3,
           steps=[(R, None), (O, 0.995), (G, 0.999)])
    d.stat("Error budget consumed (7d)",
           "(sum(increase(http_requests_total{job=\"payments\",route=\"/v1/payments\",code=~\"5..\"}[7d])) "
           "/ sum(increase(http_requests_total{job=\"payments\",route=\"/v1/payments\"}[7d]))) / 0.001",
           unit="percentunit", decimals=1, steps=[(G, None), (O, 0.5), (R, 1)])
    d.stat("Latency: requests > 500ms (1h)", "slo:payments_latency:slow_ratio_rate1h", unit="percentunit", decimals=2,
           steps=[(G, None), (O, 0.01), (R, 0.05)])
    d.stat("Payments / sec", "sum(rate(http_requests_total{job=\"payments\",route=\"/v1/payments\"}[1m]))", unit="reqps",
           decimals=1)
    d.stat("Approval ratio (10m)", "aurevia:approval_ratio:10m", unit="percentunit", decimals=1,
           steps=[(R, None), (O, 0.85), (G, 0.93)])
    d.stat("Firing alerts", "count(ALERTS{alertstate=\"firing\",alertname!=\"Watchdog\"}) or vector(0)",
           steps=[(G, None), (R, 1)])
    d.ts("Availability burn rate (1 = budget spent exactly on schedule)",
         [("slo:payments_availability:error_ratio_rate5m / 0.001", "5m"),
          ("slo:payments_availability:error_ratio_rate1h / 0.001", "1h"),
          ("slo:payments_availability:error_ratio_rate6h / 0.001", "6h")],
         thresholds=[(G, None), (O, 6), (R, 14.4)])
    d.ts("Latency burn rate", [("slo:payments_latency:slow_ratio_rate5m / 0.01", "5m"),
                               ("slo:payments_latency:slow_ratio_rate1h / 0.01", "1h"),
                               ("slo:payments_latency:slow_ratio_rate6h / 0.01", "6h")],
         thresholds=[(G, None), (O, 6), (R, 14.4)])
    d.ts("POST /v1/payments by status code",
         [("sum by (code) (rate(http_requests_total{job=\"payments\",route=\"/v1/payments\"}[1m]))", "{{code}}")],
         unit="reqps", stack=True)
    d.ts("POST /v1/payments latency percentiles",
         [(f"histogram_quantile({q}, sum by (le) (rate(http_request_duration_seconds_bucket{{job=\"payments\",route=\"/v1/payments\"}}[1m])))", f"p{int(q * 100)}")
          for q in (0.5, 0.95, 0.99)], unit="s", thresholds=[(G, None), (R, 0.5)])
    d.table("Active alerts", "ALERTS{alertstate=\"firing\",alertname!=\"Watchdog\"}")
    d.save("slo-overview.json")


def business():
    d = Dash("payments-business", "Aurevia - Payments and Dependencies", ["aurevia", "business"])
    d.stat("Approved / min", "sum(rate(payments_total{job=\"payments\",status=\"approved\"}[5m])) * 60", decimals=0)
    d.stat("Declined / min", "sum(rate(payments_total{job=\"payments\",status=\"declined\"}[5m])) * 60", decimals=0)
    d.stat("Failed / min", "sum(rate(payments_total{job=\"payments\",status=\"failed\"}[5m])) * 60", decimals=1,
           steps=[("green", None), ("red", 1)])
    d.stat("Volume / min (all currencies)", "sum(rate(payment_amount_total[5m])) * 60", decimals=0)
    d.stat("Ledger queue depth", "ledger_queue_depth{job=\"ledger\"}", steps=[("green", None), ("orange", 50), ("red", 100)])
    d.stat("Payment p95", "aurevia:payment_p95_seconds:5m", unit="s", decimals=3,
           steps=[("green", None), ("red", 0.5)])
    d.ts("Payments by outcome (per second)", [("aurevia:payments_rate:5m", "{{status}}")], unit="reqps", stack=True)
    d.ts("Approved volume by currency (per minute)",
         [("sum by (currency) (rate(payment_amount_total[5m])) * 60", "{{currency}}")])
    d.ts("Dependency latency p95", [("aurevia:dependency_p95_seconds:5m", "{{dep}}")], unit="s")
    d.ts("Dependency errors / sec", [("sum by (dep) (rate(dependency_errors_total{job=\"payments\"}[1m]))", "{{dep}}")])
    d.ts("Ledger: queue depth", [("ledger_queue_depth{job=\"ledger\"}", "queued events")])
    d.ts("Ledger: events applied / sec",
         [("sum by (result) (rate(ledger_events_processed_total{job=\"ledger\"}[1m]))", "{{result}}")])
    d.ts("Fraud decisions / sec", [("sum by (decision) (rate(fraud_decisions_total{job=\"fraud\"}[1m]))", "{{decision}}")])
    d.ts("Idempotent replays (HTTP 200 on create)",
         [("sum(rate(http_requests_total{job=\"payments\",route=\"/v1/payments\",code=\"200\"}[5m]))", "replays/s")])
    d.save("payments-business.json")


def infra():
    d = Dash("infra", "Aurevia - Infrastructure and Data Stores", ["aurevia", "infra"])
    d.stat("Targets up", "sum(up)", steps=[("red", None), ("green", 14)])
    d.stat("Probe success", "min(probe_success{job=\"blackbox-http\"})", steps=[("red", None), ("green", 1)])
    d.stat("Postgres up", "pg_up", steps=[("red", None), ("green", 1)])
    d.stat("Redis up", "redis_up", steps=[("red", None), ("green", 1)])
    d.stat("PG connections", "sum(pg_stat_activity_count)")
    d.stat("Redis clients", "redis_connected_clients")
    d.ts("Container CPU (cores)", [("sum by (name) (rate(container_cpu_usage_seconds_total{name=~\"aurevia-sre-.*\"}[1m]))", "{{name}}")])
    d.ts("Container memory", [("sum by (name) (container_memory_working_set_bytes{name=~\"aurevia-sre-.*\"})", "{{name}}")], unit="bytes")
    d.ts("Host CPU % / memory %",
         [("100 - avg(rate(node_cpu_seconds_total{mode=\"idle\"}[1m])) * 100", "cpu"),
          ("(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) * 100", "memory")], unit="percent")
    d.ts("Postgres transactions / sec", [("sum(rate(pg_stat_database_xact_commit{datname=\"aurevia\"}[1m]))", "commits"),
                                         ("sum(rate(pg_stat_database_xact_rollback{datname=\"aurevia\"}[1m]))", "rollbacks")])
    d.ts("Postgres connections", [("sum by (state) (pg_stat_activity_count)", "{{state}}")])
    d.ts("Redis ops / sec and memory", [("rate(redis_commands_processed_total[1m])", "ops/s"),
                                        ("redis_memory_used_bytes", "memory bytes")])
    d.ts("nginx requests / sec and active connections", [("rate(nginx_http_requests_total[1m])", "req/s"),
                                                         ("nginx_connections_active", "active")])
    d.ts("Synthetic probe duration", [("probe_duration_seconds{job=\"blackbox-http\"}", "{{instance}}")], unit="s")
    d.save("infra.json")


def logs_traces():
    d = Dash("logs-traces", "Aurevia - Logs and Traces", ["aurevia", "logs", "traces"], frm="now-15m")
    d.lokits("Error and warn logs / sec by service", "sum by (service) (rate({job=\"aurevia\", level=~\"error|warn\"}[1m]))",
             "{{service}}")
    d.lokits("All logs / sec by level", "sum by (level) (rate({job=\"aurevia\"}[1m]))", "{{level}}")
    d.logs("Error logs (click a trace_id to jump to Tempo)", "{job=\"aurevia\", level=\"error\"}")
    d.logs("Payments service logs", "{service=\"payments\"}")
    d.traces("Slow or failed traces (TraceQL)", "{ status = error || duration > 500ms }")
    d.save("logs-traces.json")


if __name__ == "__main__":
    import sys
    import tempfile
    real = OUT
    if "--check" in sys.argv:  # CI: fail if committed dashboards differ from the generator
        OUT = pathlib.Path(tempfile.mkdtemp())
    slo()
    business()
    infra()
    logs_traces()
    if "--check" in sys.argv:
        bad = [f.name for f in OUT.glob("*.json")
               if not (real / f.name).exists() or json.loads((real / f.name).read_text(encoding="utf-8")) != json.loads(f.read_text(encoding="utf-8"))]
        if bad:
            print("STALE dashboards (run: python scripts/gen_dashboards.py):", ", ".join(bad))
            sys.exit(1)
    else:
        print("dashboards written to", OUT)
