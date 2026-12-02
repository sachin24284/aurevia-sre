# Aurevia Payments Platform: SRE Reference Implementation

A complete, runnable SRE project built around a **fintech payments product** (Aurevia): a payments API, a fraud
service, an async double-entry ledger, PostgreSQL, Redis and an nginx gateway, with the full reliability toolchain
around it: metrics, logs, traces, SLO burn-rate alerting, incident response, chaos engineering, load testing,
CI/CD, Kubernetes and GitOps.

## Architecture (live: data flows continuously)

![Aurevia live architecture](docs/architecture.svg)

## Incident workflow (live: request, failure, alert, page, recovery)

![Aurevia live workflow](docs/workflow.svg)

> Both diagrams are animated SVGs. If your Markdown viewer shows them still, open `docs/architecture.svg`
> and `docs/workflow.svg` directly in a browser. A static copy for slides/print is `docs/architecture-static.svg`.

## Quick start

Requirements: Docker with Compose v2, Python 3.9+ (for tests/scripts only). About 3 GB RAM.

```bash
docker compose up -d --build          # or: make up    /    .\sre.ps1 up   (Windows)
```

| What | URL |
|---|---|
| Grafana, admin / admin (home = SLO Overview) | http://localhost:3000 |
| Payments API through the gateway | http://localhost:8080/v1/payments |
| Prometheus (targets, rules, alerts) | http://localhost:9090 |
| Alertmanager | http://localhost:9093 |
| Alert sink (every notification sent, like a fake Slack/PagerDuty) | http://localhost:5001/alerts |

A load generator sends ~10 payments/s from the start, so dashboards fill within a minute.

Try the API:

```bash
curl -s -X POST localhost:8080/v1/payments -H 'Content-Type: application/json' \
  -d '{"from_account":"alice","to_account":"bob","amount":25.5,"currency":"USD","idempotency_key":"order-1"}'
# repeat the same command: HTTP 200 with the same payment id (idempotent)
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `.\sre.ps1` is blocked ("running scripts is disabled", or the zip came from the internet) | `Unblock-File .\sre.ps1` or run `powershell -ExecutionPolicy Bypass -File .\sre.ps1 up` |
| `docker` cannot connect | Start Docker Desktop and wait until it says "running" |
| Port already in use | Free ports 3000, 5001, 8000, 8001, 8080, 9090, 9093, or edit the `ports:` mappings in `docker-compose.yml` |
| Containers are killed or very slow | Give Docker at least 4 GB RAM (Docker Desktop > Settings > Resources) |
| `cadvisor` unhealthy / container panels empty | Optional component; some Docker setups block its host mounts. Everything else works without it |
| First start takes minutes | Images are being pulled and built once; later starts take seconds. Check with `docker compose ps` and `docker compose logs <service>` |
| Dashboards are empty at first | Wait about 1 to 2 minutes; the load generator needs time to produce data |

## What is covered (tools and practices)

| Area | Tool / practice | Where |
|---|---|---|
| Metrics | Prometheus, recording rules (SLIs), 23 alert rules | `prometheus/` |
| Exporters | node, cAdvisor, postgres, redis, nginx, blackbox | `docker-compose.yml` |
| Logs | structured JSON, Promtail, Loki | `promtail/`, `loki/` |
| Traces | W3C traceparent, OTLP, Tempo | `services/common/obs.py`, `tempo/` |
| Dashboards | Grafana (as code): SLO, business, infra, logs and traces | `scripts/gen_dashboards.py`, `grafana/` |
| Correlation | click `trace_id` in a log to open the trace, and back | Grafana datasources |
| SLOs | availability 99.9%, latency 99% < 500ms, error budget policy | `docs/slo-and-error-budget.md` |
| Alerting | multi-window multi-burn-rate, inhibition, severity routing, time-based mute | `alertmanager/` |
| Alert tests | promtool unit tests (9 scenarios) | `prometheus/tests/` |
| Synthetic monitoring | blackbox exporter probes | `blackbox/` |
| Incident response | 19 runbooks, on-call guide, postmortem template | `docs/` |
| Chaos engineering | game-day scenarios | `scripts/chaos.py` |
| Load testing | k6 with SLO thresholds | `loadtest/` |
| Resilience patterns | idempotency, fail-closed/fail-open, timeouts, async ledger | `services/payments/` |
| Kubernetes | Prometheus Operator CRs, HPA, PDB, NetworkPolicy, probes, securityContext | `k8s/` |
| GitOps | ArgoCD + kustomize overlays | `argocd/`, `k8s/overlays/` |
| CI/CD | tests, trivy, kubeconform, e2e, image publish, tag bump | `.github/workflows/ci.yml` |

## Tests

| Command | Needs Docker | What it checks |
|---|---|---|
| `make static` | no | YAML/JSON/SVG syntax, rule and runbook cross-references, dashboards/k8s in sync with generators |
| `make unit` | no | 26 unit tests: payment flow, idempotency, fraud, ledger balance, metrics, tracing, real HTTP between services |
| `make validate` | yes | `promtool check config`, `amtool check-config` |
| `make test-rules` | yes | `promtool test rules`: down, error burn, latency burn, approval rate, ledger lag, silence on healthy traffic |
| `make test` | yes | all of the above |
| `make smoke` | stack up | end-to-end incl. chaos: alert fires, is routed, resolves (~6 min); `make smoke-quick` skips chaos |
| `make loadtest` | stack up | k6 load test, fails if SLO thresholds are missed |

Windows without `make`: `.\sre.ps1 <name>` (for chaos: `.\sre.ps1 chaos fraud-down`).

## Game days (try an incident)

```bash
make chaos-fraud-down      # fraud fails -> payments 503 -> PaymentsHighErrorRate, DependencyErrors, burn rate climbs
make chaos-reset           # restore
```
Other scenarios: `fraud-slow` (latency SLO), `payments-errors`, `db-down`, `redis-down`, `ledger-stall`
(`python scripts/chaos.py <scenario>`). Watch Grafana, then http://localhost:5001/alerts, then follow the
runbook linked in the alert. Use the Logs and Traces dashboard to jump from an error log to its trace.

## Layout

```
services/       payments, fraud, ledger worker, shared obs toolkit + unit tests
gateway/        nginx config            db/           PostgreSQL schema
loadgen/        synthetic customers     loadtest/     k6 script
prometheus/     scrape config, SLI + alert rules, promtool tests
alertmanager/   routing, inhibition, mute windows
loki/ promtail/ tempo/ blackbox/ grafana/   observability stack config + dashboards
tools/alert-sink/   fake pager/chat/ticket receiver
scripts/        smoke_test, chaos, static_check, generators (dashboards, k8s, svgs)
k8s/ argocd/    Kubernetes + GitOps          docs/    SLO policy, runbooks, on-call, postmortem, SVGs
```

## Going to production

- Replace the alert-sink webhooks in `alertmanager/alertmanager.yml` with Slack/PagerDuty (secrets from files, never git).
- Change default passwords (`.env`), use a secrets manager (External Secrets/Vault) on Kubernetes.
- Replace the in-repo Postgres/Redis with managed services; keep the exporters.
- The `/chaos` endpoints are for drills: block them at the gateway (already not routed) and never expose ports 8000/8001.
- Replace `ghcr.io/example/...` and the repo URL in `argocd/application.yaml` with yours. See `k8s/README.md`.

## Reset

`make clean` (or `docker compose down -v`) removes containers and all data.
