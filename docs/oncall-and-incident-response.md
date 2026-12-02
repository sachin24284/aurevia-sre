# On-call and Incident Response

## Rotation and escalation
- Primary on-call (7 days, follow-the-sun if possible) -> secondary after 10 min unacknowledged -> engineering manager after 20 min.
- Pages (`severity=page|critical`) go to the pager receiver. Warnings go to team chat. Tickets are worked in business hours.
- Handover: outgoing on-call writes open issues, recent alerts and flaky areas into the handover note.

## Severity levels
| SEV | Definition | Response |
|---|---|---|
| SEV1 | Payments down or money integrity at risk (ledger stalled, double charges) | Page, incident commander, comms every 30 min |
| SEV2 | Significant degradation, SLO fast burn | Page, IC optional, comms every hour |
| SEV3 | Minor impact, slow burn | Ticket |

## Response loop
1. **Acknowledge** the page. Open the alert's runbook (link is in the notification).
2. **Triage** with the dashboards: SLO Overview -> Payments and Dependencies -> Logs and Traces.
3. **Mitigate first** (rollback, failover, scale, disable feature). Root cause comes later.
4. **Communicate**: status channel update, customer comms for SEV1/2.
5. **Resolve**, verify with a test payment and the SLO dashboard.
6. **Postmortem** (docs/postmortem-template.md) for SEV1/2 or any error budget loss over 10%.

## Roles (SEV1/2)
Incident commander (decides, does not debug), operations lead (hands on keyboard), communications lead, scribe.

## Toil and alert hygiene
- Every page must be actionable and have a runbook. If it is not, fix or delete the alert.
- Review noisy alerts weekly; track pages per shift (target: under 2).
- Automate repeated runbook steps.

## Game days
Practice monthly with `python scripts/chaos.py <scenario>` (see README). Record time to detect and time to mitigate.
