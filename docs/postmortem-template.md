# Postmortem: <short title>

Blameless. Focus on systems and process, not individuals. Complete within 5 working days of the incident.

| | |
|---|---|
| Date / duration | |
| Severity | SEV1 / SEV2 / SEV3 |
| Incident commander | |
| Status | Draft / Reviewed / Actions tracked |

## Summary
Two or three sentences: what broke, who was affected, for how long.

## Impact
- Customers affected / failed payments:
- SLO impact: error budget consumed (% of 30-day budget):
- Money impact / reconciliation needed:

## Timeline (UTC)
| Time | Event |
|---|---|
| | First bad deploy / trigger |
| | Alert fired (which one? time to detect) |
| | Incident declared |
| | Mitigation applied (time to mitigate) |
| | Resolved |

## Root cause and contributing factors
Use "5 whys". Separate the trigger from the underlying weakness.

## Detection
- Did alerts fire before customers noticed? Were they the right alerts? Any noise?
- Links: dashboard, trace, log query used.

## What went well / what went badly / where we got lucky

## Action items
| Action | Type (prevent / detect / mitigate) | Owner | Due | Ticket |
|---|---|---|---|---|

## Lessons and follow-ups
Update the runbook, add or tune an alert (with a promtool test), add a game-day scenario.
