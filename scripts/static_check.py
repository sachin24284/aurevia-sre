#!/usr/bin/env python3
"""Docker-free static checks: syntax, cross-references and consistency of every config in the repo.

Run: python scripts/static_check.py      (needs PyYAML:  pip install pyyaml)
"""
import json
import pathlib
import py_compile
import re
import subprocess
import sys
import xml.dom.minidom

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is required: pip install pyyaml")

ROOT = pathlib.Path(__file__).resolve().parent.parent
errors = []


def err(msg):
    errors.append(msg)
    print("  FAIL ", msg)


def ok(msg):
    print("  ok   ", msg)


def rel(p):
    return p.relative_to(ROOT)


# ---- syntax ------------------------------------------------------------------
docs = {}
for p in sorted(list(ROOT.rglob("*.yml")) + list(ROOT.rglob("*.yaml"))):
    try:
        docs[p] = [d for d in yaml.safe_load_all(p.read_text(encoding="utf-8"))]
    except Exception as e:  # noqa: BLE001
        err(f"{rel(p)}: {e}")
ok(f"{len(docs)} YAML files parse")

dash_files = sorted((ROOT / "grafana" / "dashboards").glob("*.json"))
dashboards = {}
for p in dash_files:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        ids = [x["id"] for x in d["panels"]]
        assert len(ids) == len(set(ids)), "duplicate panel ids"
        dashboards[p.stem] = d
    except Exception as e:  # noqa: BLE001
        err(f"{rel(p)}: {e}")
ok(f"{len(dashboards)} dashboards valid")

for p in sorted((ROOT / "docs").glob("*.svg")):
    try:
        xml.dom.minidom.parseString(p.read_bytes())
        ok(f"{rel(p)} well-formed")
    except Exception as e:  # noqa: BLE001
        err(f"{rel(p)}: {e}")

for p in sorted(ROOT.rglob("*.py")):
    try:
        py_compile.compile(str(p), doraise=True, cfile=str(ROOT / ".pyc-check"))
    except py_compile.PyCompileError as e:
        err(f"{rel(p)}: {e}")
(ROOT / ".pyc-check").unlink(missing_ok=True)
ok("all Python files compile")

# ---- alert rules -------------------------------------------------------------
runbook_text = (ROOT / "docs" / "runbooks.md").read_text(encoding="utf-8").lower()
anchors = set(re.findall(r"^#+\s+(\w+)\s*$", runbook_text, re.M))
rules = docs[ROOT / "prometheus/rules/alerts.yml"][0]["groups"]
recording = docs[ROOT / "prometheus/rules/recording.yml"][0]["groups"]
alert_names, seen = set(), set()
for g in rules:
    for r in g["rules"]:
        name = r["alert"]
        if name in seen:
            err(f"duplicate alert {name}")
        seen.add(name)
        labels, ann = r.get("labels", {}), r.get("annotations", {})
        if "severity" not in labels or "team" not in labels:
            err(f"{name}: needs severity and team labels")
        if name != "Watchdog":
            if "summary" not in ann or "runbook_url" not in ann:
                err(f"{name}: needs summary and runbook_url")
            elif ann["runbook_url"].split("#")[-1] not in anchors:
                err(f"{name}: runbook anchor {ann['runbook_url']} missing in docs/runbooks.md")
        if labels.get("severity") not in ("none", "info", "warning", "ticket", "page", "critical"):
            err(f"{name}: unknown severity {labels.get('severity')}")
alert_names = seen
ok(f"{len(alert_names)} alerts have severity/team/summary/runbook")

recorded = {r["record"] for g in recording for r in g["rules"]}
for g in rules:
    for r in g["rules"]:
        for m in re.findall(r"(?:slo|aurevia):[a-z0-9_:]+", r["expr"]):
            if m not in recorded:
                err(f"{r['alert']} uses undefined recording rule {m}")
for name, d in dashboards.items():
    for p in d["panels"]:
        for t in p.get("targets", []):
            for m in re.findall(r"(?:slo|aurevia):[a-z0-9_:]+", t.get("expr", "")):
                if m not in recorded:
                    err(f"dashboard {name} / '{p['title']}' uses undefined recording rule {m}")
ok("recording-rule references resolve (alerts + dashboards)")

tests = docs[ROOT / "prometheus/tests/rules_test.yml"][0]["tests"]
tested = set()
for t in tests:
    for a in t.get("alert_rule_test", []):
        tested.add(a["alertname"])
        if a["alertname"] not in alert_names:
            err(f"rule test '{t['name']}' references unknown alert {a['alertname']}")
ok(f"{len(tests)} promtool scenarios cover {len(tested)} alerts")

# ---- every metric the alert rules / dashboards need is exported by our own code ---------
code = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "services").rglob("*.py") if "tests" not in p.parts)
own_metrics = set(re.findall(r'(?:Counter|Gauge|Histogram)\(\s*"(\w+)"', code))
used = set()
alerts_text = (ROOT / "prometheus/rules/alerts.yml").read_text(encoding="utf-8") + \
              (ROOT / "prometheus/rules/recording.yml").read_text(encoding="utf-8")
for m in ("payments_total", "payment_amount_total", "payment_duration_seconds", "dependency_duration_seconds",
          "dependency_errors_total", "http_requests_total", "http_request_duration_seconds",
          "ledger_queue_depth", "ledger_events_processed_total", "fraud_decisions_total"):
    if m not in own_metrics:
        err(f"metric {m} is used by rules/dashboards but not exported by services")
    used.add(m)
ok(f"{len(used)} application metrics used by rules exist in service code")

# ---- compose / prometheus / alertmanager consistency -------------------------------------
compose = docs[ROOT / "docker-compose.yml"][0]["services"]
for s in ("gateway", "payments", "fraud", "ledger", "postgres", "redis", "prometheus", "alertmanager", "grafana",
          "loki", "promtail", "tempo", "node-exporter", "cadvisor", "postgres-exporter", "redis-exporter",
          "nginx-exporter", "blackbox", "alert-sink", "loadgen", "k6"):
    if s not in compose:
        err(f"compose service {s} missing")
for s, cfg in compose.items():
    for dep in (cfg.get("depends_on") or []):
        if dep not in compose:
            err(f"compose: {s} depends on unknown service {dep}")
prom = docs[ROOT / "prometheus/prometheus.yml"][0]
targets = {}
for j in prom["scrape_configs"]:
    for sc in j.get("static_configs", []):
        for t in sc["targets"]:
            targets.setdefault(j["job_name"], []).append(t)
for job, ts in targets.items():
    for t in ts:
        host = t.split("://")[-1].split(":")[0]
        if host not in compose and host != "localhost":
            err(f"scrape job {job}: host '{host}' is not a compose service")
ok(f"{len(compose)} compose services; {len(targets)} scrape jobs resolve to services")

am = docs[ROOT / "alertmanager/alertmanager.yml"][0]
recv = {r["name"] for r in am["receivers"]}
used_recv = {am["route"]["receiver"]} | {r["receiver"] for r in am["route"]["routes"]}
if not used_recv <= recv:
    err(f"alertmanager uses undefined receivers {used_recv - recv}")
intervals = {i["name"] for i in am.get("time_intervals", [])}
for r in am["route"]["routes"]:
    for m in r.get("mute_time_intervals", []):
        if m not in intervals:
            err(f"alertmanager: unknown time interval {m}")
ok("alertmanager receivers / time intervals consistent")

# severities in alerts are all routed
routed = set()
for r in am["route"]["routes"]:
    for m in r.get("matchers", []):
        if m.startswith("severity"):
            routed |= set(re.findall(r"\w+", m.split("=", 1)[1]))
for g in rules:
    for r in g["rules"]:
        sev = r["labels"]["severity"]
        if sev not in routed and sev != "none":
            err(f"{r['alert']}: severity '{sev}' has no Alertmanager route")
ok("every alert severity has an Alertmanager route")

# ---- Grafana datasources ----------------------------------------------------------------
ds = docs[ROOT / "grafana/provisioning/datasources/datasources.yml"][0]["datasources"]
uids = {d["uid"] for d in ds}
for name, d in dashboards.items():
    for p in d["panels"]:
        u = p.get("datasource", {}).get("uid")
        if u not in uids:
            err(f"dashboard {name} / '{p['title']}' uses unknown datasource {u}")
ok("dashboards reference provisioned datasources")

# ---- k8s ----------------------------------------------------------------------------------
kinds = set()
for p, ds_ in docs.items():
    if "k8s" in p.parts and p.name != "kustomization.yaml":
        for d in ds_:
            if d:
                kinds.add(d.get("kind"))
need = {"Namespace", "Deployment", "StatefulSet", "Service", "HorizontalPodAutoscaler", "PodDisruptionBudget",
        "NetworkPolicy", "ServiceMonitor", "PodMonitor", "PrometheusRule", "AlertmanagerConfig", "ConfigMap", "Secret"}
if need - kinds:
    err(f"k8s manifests missing kinds {need - kinds}")
else:
    ok("k8s manifests cover workloads, scaling, disruption, network policy, operator CRs")
if (ROOT / "argocd/application.yaml") not in docs:
    err("argocd/application.yaml missing")
gen = subprocess.run([sys.executable, str(ROOT / "scripts/gen_k8s.py"), "--check"], capture_output=True, text=True)
if gen.returncode:
    err(gen.stdout.strip() or gen.stderr.strip())
else:
    ok("generated k8s manifests are in sync with rules/SQL/nginx")
gd = subprocess.run([sys.executable, str(ROOT / "scripts/gen_dashboards.py"), "--check"], capture_output=True, text=True)
if gd.returncode:
    err(gd.stdout.strip() or gd.stderr.strip()[-300:])
else:
    ok("dashboards match their generator")

print(f"\n{'FAILED' if errors else 'ALL STATIC CHECKS PASSED'} ({len(errors)} errors)")
sys.exit(1 if errors else 0)
