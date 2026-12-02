# Runbooks

Every alert's `runbook_url` points at a heading here. Format: **Meaning, Impact, Check, Fix**.
Start with the dashboards: http://localhost:3000 (SLO Overview, Payments and Dependencies, Infrastructure, Logs and Traces).

Handy: logs for a request -> Grafana "Logs and Traces", click the `trace_id` link to open the trace in Tempo.

## InstanceDown
- **Meaning:** Prometheus cannot scrape a service (`up == 0`) for 1 minute.
- **Impact:** if `payments` is down, customers cannot pay. If `postgres`/`redis`, see their runbooks.
- **Check:** http://localhost:9090/targets for the error; `docker compose ps`; `docker compose logs <service>` (Kubernetes: `kubectl -n aurevia get pods`, `describe pod`).
- **Fix:** restart the service; if it crash-loops read the log for the stack trace (search Loki `{service="<name>", level="error"}`); roll back the last deploy if it started after a release.

## ProbeFailed
- **Meaning:** the black-box probe to the gateway `/healthz` or payments `/readyz` fails. This is the customer's view.
- **Impact:** probable customer-facing outage.
- **Check:** which instance label failed. `/readyz` failing means payments cannot reach Postgres.
- **Fix:** follow InstanceDown / PostgresDown for the failing dependency.

## PaymentsHighErrorRate
- **Meaning:** more than 5% of `POST /v1/payments` returned 5xx for 1 minute.
- **Impact:** customers see failed payments. Burns the availability error budget.
- **Check:** Payments and Dependencies dashboard, "Dependency errors": is it `fraud`, `postgres` or `redis`? Logs: `{service="payments", level="error"}`. Traces: Tempo TraceQL `{ status = error }`.
- **Fix:** fix or fail over the failing dependency; if no dependency is failing, roll back the last release. Game-day source: `python scripts/chaos.py reset`.

## SLOBurn
- **Meaning:** the SLO error budget is burning too fast. `...FastBurn` (page) = 14.4x over 5m and 1h (2% of the 30-day budget per hour). `...SlowBurn` (ticket) = 6x over 30m and 6h.
- **Impact:** if sustained, the budget is exhausted early and the error budget policy freezes risky releases (docs/slo-and-error-budget.md).
- **Check:** which SLO label: availability (5xx) or latency (>500ms)? Break down by dependency on the dashboard.
- **Fix:** mitigate first (rollback, disable the feature, shift traffic, scale out), investigate afterwards. Open an incident and a postmortem if budget loss is significant.

## PaymentApprovalRateLow
- **Meaning:** fewer than 85% of screened payments are approved for 10 minutes.
- **Impact:** legitimate customers may be declined (revenue loss) or an attack is under way.
- **Check:** "Fraud decisions" panel; recent changes to fraud rules or `DECLINE_ABOVE`; whether one account prefix is dominating the declines.
- **Fix:** roll back the rule change; if an attack, keep declines and notify fraud ops.

## PaymentTrafficDrop
- **Meaning:** almost no payments are processed for 5 minutes.
- **Impact:** either upstream is down (clients cannot reach us) or a silent failure upstream of the API.
- **Check:** gateway request rate (Infrastructure dashboard), DNS/CDN status, blackbox probes, recent deploys of the gateway.
- **Fix:** restore the traffic path; confirm with a manual `POST /v1/payments`.

## LedgerLagHigh
- **Meaning:** more than 100 approved payments are not yet booked in the double-entry ledger.
- **Impact:** balances are stale. No customer error yet, but reconciliation is at risk if it persists.
- **Check:** Payments dashboard "Ledger: queue depth" and "events applied"; `docker compose logs ledger`; Postgres health (the worker retries failed writes).
- **Fix:** restart or scale the ledger worker; fix Postgres if it is slow. The queue drains automatically and writes are idempotent.

## LedgerStalled
- **Meaning:** the queue is not empty but zero events were processed for 5 minutes.
- **Impact:** ledger is frozen: a financial-integrity risk.
- **Check:** is the ledger container running (`docker compose ps ledger`)? Redis reachable? Poison event (check `ledger apply failed` logs)?
- **Fix:** `docker compose start ledger` (game-day: `python scripts/chaos.py reset`). For a poison event, fix the data and let it retry; never delete events without finance sign-off.

## DependencyErrors
- **Meaning:** payments sees errors calling a dependency (`dep` label: fraud, postgres, redis).
- **Check:** the dependency's own dashboard panel and logs.
- **Fix:** see the dependency runbook. `redis` errors do not fail payments (fail-open) but disable idempotency cache and ledger events.

## FraudServiceSlow
- **Meaning:** fraud p95 latency above 300ms. Payments time out the fraud call at 1s and fail closed.
- **Check:** fraud CPU, recent rule changes, traces (long `fraud.score` span).
- **Fix:** scale fraud out, roll back, or temporarily raise the client timeout.

## PostgresDown
- **Meaning:** the Postgres exporter reports `pg_up == 0`.
- **Impact:** payments return 503 (`storage_unavailable`), the ledger stops.
- **Check:** `docker compose ps postgres`, `docker compose logs postgres`, disk space on the volume.
- **Fix:** restart Postgres; restore from backup only after confirming data loss. Game-day: `python scripts/chaos.py reset`.

## PostgresConnectionsHigh
- **Meaning:** more than 80% of `max_connections` in use.
- **Check:** `pg_stat_activity_count` by state; idle-in-transaction leaks; connection pool sizes.
- **Fix:** fix the leaking client, add a pooler (PgBouncer), or raise `max_connections` with memory in mind.

## RedisDown
- **Meaning:** Redis is unreachable.
- **Impact:** degraded, not down: idempotency falls back to the database unique key, and ledger events are not published (they queue up in no place: payments are stored but not booked until a reconciliation replay).
- **Check:** `docker compose ps redis`, logs.
- **Fix:** restart Redis, then run the reconciliation job for payments created during the outage (approved payments without ledger rows).

## HostHighCPU
- **Meaning:** CPU above 90% for 5 minutes.
- **Check:** Infrastructure dashboard, per-container CPU; `docker stats`.
- **Fix:** find the noisy container, scale out, or raise capacity.

## HostHighMemory
- **Meaning:** memory above 90% for 5 minutes.
- **Check:** per-container memory; steady growth indicates a leak.
- **Fix:** restart the leaking service, add memory, set container limits.

## HostDiskFillingUp
- **Meaning:** `predict_linear` shows a filesystem filling within 4 hours.
- **Check:** `df -h`, Docker volumes (`docker system df`), log volume.
- **Fix:** clean up or expand storage before it reaches zero.

## ContainerRestartLoop
- **Meaning:** a container restarted more than twice in 15 minutes.
- **Check:** `docker compose logs --tail=100 <service>`; OOM kill (`docker inspect`); failing health check.
- **Fix:** fix the crash, raise memory limits if OOM-killed.

## PrometheusRuleEvaluationFailing
- **Meaning:** Prometheus cannot evaluate one or more rules, so alerts may silently stop.
- **Check:** http://localhost:9090/rules for rules with errors; recently changed rules.
- **Fix:** revert the rule change; run `make test-rules` before every rules change.

## AlertmanagerNotificationsFailing
- **Meaning:** Alertmanager cannot deliver notifications to a receiver. You may be blind to real incidents.
- **Check:** http://localhost:9093 status; receiver URL/credentials; network.
- **Fix:** fix the integration or fall back to a secondary channel. Verify with the `Watchdog` dead-man switch.
