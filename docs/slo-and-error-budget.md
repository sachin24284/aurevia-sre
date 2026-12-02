# SLOs and Error Budget Policy

Service: **Aurevia payments API** (`POST /v1/payments`). Owner: payments team. Review quarterly.

## User journeys and SLIs

| Journey | SLI (what we measure) | Good event | Source |
|---|---|---|---|
| Create a payment | availability | response is not 5xx (402 decline is a correct business answer) | `http_requests_total` |
| Create a payment | latency | response in under 500 ms | `http_request_duration_seconds` (`le="0.5"`) |
| Book the payment in the ledger | freshness | queue depth under 100 events | `ledger_queue_depth` |

## Objectives (rolling 30 days)

| SLO | Target | Error budget | Meaning |
|---|---|---|---|
| Payments availability | 99.9% | 0.1% (about 43 min of full outage) | 1 in 1000 payments may fail |
| Payments latency | 99% under 500 ms | 1% | 1 in 100 may be slow |
| Ledger freshness | under 100 events behind, 99% of the time | 1% | indicator only (alert, not budget-gated) |

SLO-as-code: `prometheus/rules/recording.yml` (SLIs) and `prometheus/rules/alerts.yml` (burn-rate alerts).
Both are unit-tested in `prometheus/tests/rules_test.yml`.

## Alerting on burn rate

Burn rate = how fast the budget is spent relative to an even spend over 30 days (1.0 = exactly on budget).

| Alert | Windows | Burn | Budget spent | Action |
|---|---|---|---|---|
| FastBurn | 5m AND 1h | 14.4x | 2% in 1 hour | **page** now |
| SlowBurn | 30m AND 6h | 6x | 5% in 6 hours | ticket, business hours |

Two windows avoid both false pages (the short window proves it is happening now) and slow detection (the long window proves it is significant).

## Error budget policy

| Budget remaining (30d) | What happens |
|---|---|
| over 50% | Normal feature velocity. Releases follow standard process. |
| 25 to 50% | Releases need an SRE reviewer; extra canary time. |
| 0 to 25% | Only reliability work and critical fixes ship. Weekly budget review. |
| exhausted | **Release freeze** for the service until the budget recovers or the VP Engineering signs an exception. A postmortem is mandatory. |

An outage caused by a dependency counts against the budget (customers do not care whose fault it was).
Planned maintenance announced 5 days ahead is excluded.

## Why these numbers

- 99.9% for money movement: customers retry, but repeated failures lose trust; 99.99% would cost far more than it earns at this stage.
- Payments are idempotent, so client retries are safe and a short blip is recoverable. That is why 402 declines are not errors and 5xx is the unit of failure.
- We fail closed on fraud screening (no screening, no payment) and fail open on Redis (cache and events are best effort), which is visible in the dependency alerts.
