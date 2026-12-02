#!/usr/bin/env python3
"""Generates docs/architecture.svg (static) and docs/workflow.svg (animated, SMIL). Run: python scripts/gen_svgs.py"""
import html
import pathlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "docs"
BG, PANEL, LINE, TXT, SUB = "#0f172a", "#1e293b", "#475569", "#e2e8f0", "#94a3b8"
C = {"blue": "#38bdf8", "orange": "#fb923c", "green": "#4ade80", "red": "#f87171",
     "purple": "#c084fc", "yellow": "#facc15", "teal": "#2dd4bf", "grey": "#94a3b8"}
LIVE = False   # when True, arrows are registered per step for the animated walkthrough
ARROWS = []
CUR = 0        # current walkthrough step while building the architecture
MARK = {"blue": "ahb", "orange": "aho", "green": "ahg", "red": "ahr", "grey": "ah", "teal": "aht", "purple": "ahp",
        "yellow": "ahy"}


def defs():
    s = "<defs>"
    for name, key in [("ahb", "blue"), ("aho", "orange"), ("ahg", "green"), ("ahr", "red"), ("ah", "grey"),
                      ("aht", "teal"), ("ahp", "purple"), ("ahy", "yellow")]:
        s += (f'<marker id="{name}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
              f'<path d="M0 0L10 5L0 10z" fill="{C[key]}"/></marker>')
    return s + "</defs>"


STYLE = (f'<style>text{{font-family:Segoe UI,Helvetica,Arial,sans-serif;fill:{TXT}}}'
         f'.t{{font-size:14px;font-weight:600}}.s{{font-size:11px;fill:{SUB}}}'
         f'.h{{font-size:12px;font-weight:700;letter-spacing:.08em;fill:{SUB}}}.l{{font-size:11px}}</style>')


def box(x, y, w, h, title, sub="", color="blue", child=""):
    title, sub = html.escape(title, quote=False), html.escape(sub, quote=False)
    if LIVE:  # gentle heartbeat, staggered per box
        child += (f'<animate attributeName="stroke-opacity" values="1;0.5;1" dur="3.2s" '
                  f'begin="{(x * 7 + y * 3) % 32 / 10:.1f}s" repeatCount="indefinite"/>')
    s = (f'<g><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{PANEL}" stroke="{C[color]}" stroke-width="2">{child}</rect>'
         f'<text class="t" x="{x + w / 2}" y="{y + 22}" text-anchor="middle">{title}</text>')
    for k, line in enumerate(sub.split("|") if sub else []):
        s += f'<text class="s" x="{x + w / 2}" y="{y + 39 + 14 * k}" text-anchor="middle">{line}</text>'
    return s + "</g>"


def container(x, y, w, h, label, color="grey", dash="6 5"):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="14" fill="none" stroke="{C[color]}" stroke-width="1.5" '
            f'stroke-dasharray="{dash}"/><text class="h" x="{x + 14}" y="{y + 20}">{label}</text>')


def arrow(d, color="grey", dash=False, label=None, lx=0, ly=0, marker=True):
    da = ' stroke-dasharray="6 4"' if dash else ""
    mk = f' marker-end="url(#{MARK[color]})"' if marker else ""
    pid, op = "", ""
    if LIVE and marker:
        pid = f' id="a{len(ARROWS)}"'
        ARROWS.append((f"a{len(ARROWS)}", color, CUR, d))
        op = ""
    s = f'<path{pid} d="{d}" fill="none" stroke="{C[color]}" stroke-width="2"{op}{da}{mk}/>'
    if label:
        s += f'<text class="l" x="{lx}" y="{ly}" text-anchor="middle" style="fill:{C[color]}">{label}</text>'
    return s


def svg(w, h, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
            f'aria-label="{title}"><title>{title}</title>{defs()}{STYLE}<rect width="{w}" height="{h}" fill="{BG}"/>{body}</svg>')


def heading(title, sub):
    return (f'<text x="700" y="40" text-anchor="middle" style="font-size:24px;font-weight:700;font-family:Segoe UI,Arial">{title}</text>'
            f'<text class="s" x="700" y="62" text-anchor="middle">{sub}</text>')


# =============================================================================== ARCHITECTURE
ARCH_T = 40.0
ARCH_STEPS = [
    ("1  Request enters", "A customer calls the gateway, which rate-limits and forwards POST /v1/payments to the payments API.", "teal"),
    ("2  Screen and store", "Payments asks the fraud service for a verdict (fail closed), then writes the payment to PostgreSQL, the source of truth.", "orange"),
    ("3  Ledger books asynchronously", "Approved payments go to a Redis stream. The ledger worker consumes them and books a balanced debit and credit in PostgreSQL.", "red"),
    ("4  Telemetry is emitted and collected", "Every service exposes metrics, JSON logs with trace_id and OTLP spans. Prometheus, Loki and Tempo collect them.", "blue"),
    ("5  Grafana correlates", "Dashboards query PromQL, LogQL and TraceQL. An on-call engineer jumps from a metric to a log line to the exact trace.", "green"),
    ("6  SLO rules and alerts", "Recording rules compute the SLIs. When the error budget burns too fast, an alert fires and is pushed to Alertmanager.", "red"),
    ("7  Route and page", "Alertmanager groups, deduplicates, inhibits and routes by severity to pager, chat or ticket receivers, each with a runbook link.", "orange"),
    ("8  Practices close the loop", "SLOs and error budget policy, runbooks, chaos game days, k6 load tests, CI/CD, Kubernetes and GitOps keep the system reliable.", "teal"),
]


def architecture(live=False):
    global LIVE, CUR
    LIVE = live
    ARROWS.clear()
    b = heading("Aurevia SRE Platform - Complete Architecture" + (" (live)" if live else ""),
                "Fintech payments product + metrics, logs, traces, SLO alerting, incident response, Kubernetes GitOps")
    # --- product
    b += container(30, 80, 1340, 250, "PRODUCT: Aurevia payments  (docker compose / Kubernetes namespace aurevia)", "orange")
    b += box(50, 125, 110, 56, "Customers", "web / mobile / API", "grey")
    b += box(200, 125, 130, 56, "Gateway", "nginx :8080|rate limit, JSON logs", "teal")
    b += box(380, 125, 160, 56, "Payments API", ":8000 idempotent POST|SLO target", "orange")
    b += box(620, 125, 140, 56, "Fraud service", ":8001 score|fail-closed", "orange")
    b += box(380, 245, 160, 56, "PostgreSQL", "payments + ledger|source of truth", "blue")
    b += box(620, 245, 140, 56, "Redis", "idempotency cache|event stream", "red")
    b += box(810, 245, 140, 56, "Ledger worker", "double-entry|async consumer", "orange")
    CUR = 1
    b += arrow("M160 153 L200 153", "grey")
    b += arrow("M330 153 L380 153", "teal")
    CUR = 2
    b += arrow("M540 150 L620 150", "orange", label="score", lx=580, ly=142)
    b += arrow("M460 181 L460 245", "blue", label="insert", lx=488, ly=216)
    CUR = 3
    b += arrow("M540 175 L640 245", "red", label="publish", lx=612, ly=203)
    b += arrow("M760 273 L810 273", "red")
    b += arrow("M880 301 L880 316 L500 316 L500 301", "blue", label="book debit and credit", lx=690, ly=312)
    b += (f'<text class="h" x="1000" y="125">REQUEST PATH</text>')
    for k, line in enumerate(["1  client calls gateway (rate limited)", "2  payments validates, dedupes by idempotency key",
                              "3  fraud screens (no screening = no payment)", "4  payment is stored in Postgres",
                              "5  approved event goes to Redis stream", "6  ledger worker books two balanced entries",
                              "402 = declined (business), 5xx = SLO error"]):
        b += f'<text class="s" x="1000" y="{148 + 20 * k}">{line}</text>'

    # --- observability
    b += container(30, 350, 1340, 300, "OBSERVABILITY: metrics, logs, traces, alerts", "blue")
    CUR = 4
    b += arrow("M45 330 L45 590", "grey", marker=False)
    b += arrow("M45 430 L70 430", "grey") + arrow("M45 510 L70 510", "grey") + arrow("M45 580 L70 580", "grey")
    b += box(70, 395, 190, 70, "Exporters + /metrics", "app RED metrics, node, cAdvisor|postgres, redis, nginx, blackbox", "orange")
    b += box(310, 395, 200, 70, "Prometheus :9090", "TSDB 7d, 14 scrape jobs|SLI recording rules + 23 alerts", "blue")
    b += box(560, 395, 170, 70, "Alertmanager", "group, dedupe, inhibit|silence, route by severity", "red")
    b += box(780, 395, 200, 70, "Receivers", "pager / chat / ticket|alert-sink (Slack, PagerDuty)", "red")
    b += arrow("M260 430 L310 430", "orange", label="pull", lx=285, ly=422)
    CUR = 6
    b += arrow("M510 430 L560 430", "red", label="alerts", lx=535, ly=422)
    CUR = 7
    b += arrow("M730 430 L780 430", "red")
    b += box(70, 485, 190, 50, "JSON logs", "trace_id in every line", "teal")
    b += box(310, 485, 200, 50, "Promtail", "docker discovery, labels", "teal")
    b += box(560, 485, 170, 50, "Loki", "log store, LogQL", "teal")
    CUR = 4
    b += arrow("M260 510 L310 510", "teal") + arrow("M510 510 L560 510", "teal")
    b += box(70, 555, 190, 50, "OTLP spans", "W3C traceparent", "purple")
    b += box(560, 555, 170, 50, "Tempo", "trace store, TraceQL", "purple")
    b += arrow("M260 580 L560 580", "purple", label="OTLP/HTTP :4318", lx=410, ly=572)
    b += box(1040, 395, 300, 210, "Grafana :3000",
             "4 provisioned dashboards:|SLO Overview, Payments and Dependencies,|Infrastructure, Logs and Traces|metric > log > trace correlation|click trace_id in a log to open the trace|on-call engineer works from here", "green")
    CUR = 5
    b += arrow("M410 395 L410 376 L1190 376 L1190 395", "green", label="PromQL", lx=800, ly=370)
    b += arrow("M730 510 L1040 510", "green", label="LogQL", lx=885, ly=502)
    b += arrow("M730 580 L1040 580", "green", label="TraceQL", lx=885, ly=572)
    b += f'<text class="s" x="880" y="630" text-anchor="middle">meta-monitoring: Prometheus, Alertmanager, Grafana, Loki, Tempo are scraped too; Watchdog dead-man alert</text>'

    # --- practices
    b += container(30, 670, 1340, 160, "RELIABILITY PRACTICES AND DELIVERY", "teal")
    items = [("SLOs + error budget", "99.9% avail, 99% < 500ms|burn-rate alerts, freeze policy", "teal"),
             ("Runbooks + on-call", "19 runbooks, severity|routing, postmortem template", "teal"),
             ("Chaos game days", "scripts/chaos.py: fraud, db,|redis, ledger failures", "red"),
             ("Load testing", "k6 with SLO thresholds|runs in CI", "orange"),
             ("CI/CD + security", "GitHub Actions, promtool,|trivy, kubeconform", "blue"),
             ("Kubernetes", "Prometheus Operator CRDs, HPA,|PDB, NetworkPolicy, probes", "purple"),
             ("GitOps", "ArgoCD syncs kustomize|prod overlay, self-heal", "green")]
    for k, (t, s_, col) in enumerate(items):
        b += box(52 + k * 188, 705, 168, 90, t, s_, col)
    if live:  # everything flows continuously: packets on every arrow, boxes pulse
        speed = {"red": 2.0, "orange": 2.2, "teal": 2.4, "blue": 2.6, "purple": 2.8, "green": 3.0, "grey": 2.4}
        b += "".join(dots(pid, col, n=3, dur=speed.get(col, 2.5)) for pid, col, _step, _d in ARROWS)
        b += (f'<text class="s" x="700" y="845" text-anchor="middle">LIVE: dots are data moving through the system right now '
              f'(requests, metrics, logs, traces, alerts)</text>')
    height = 850
    LIVE = False
    return svg(1400, height, b, "Aurevia SRE platform architecture" + (" live" if live else ""))


# =============================================================================== WORKFLOW (animated)
T = 40.0
STEPS = [
    ("1  A customer pays", "The client calls the gateway, which forwards POST /v1/payments to the payments API with an idempotency key.", "teal"),
    ("2  Screen and persist", "Payments asks the fraud service for a score, then stores the payment in PostgreSQL. Retries with the same key return the original payment.", "orange"),
    ("3  Ledger is booked asynchronously", "Approved payments are published to a Redis stream. The ledger worker books a balanced debit and credit in PostgreSQL.", "red"),
    ("4  Telemetry flows out", "Every service exposes metrics, writes JSON logs with trace_id and sends spans. Prometheus, Loki and Tempo collect them.", "blue"),
    ("5  SLIs are computed", "Recording rules turn raw counters into the availability and latency SLIs. Grafana shows a healthy picture and a full error budget.", "green"),
    ("6  Failure: the fraud service breaks", "Game day: fraud returns errors. Payments fails closed with HTTP 503, so the availability SLI drops and the budget burns.", "red"),
    ("7  Alert fires", "The error ratio crosses the threshold: the alert goes pending, then firing, and Prometheus pushes it to Alertmanager.", "red"),
    ("8  Route and page", "Alertmanager groups, deduplicates, applies inhibition and routes by severity: page the on-call, post in chat.", "orange"),
    ("9  Investigate", "On-call opens Grafana: sees the dependency errors, jumps from a log line to its trace in Tempo and follows the runbook.", "yellow"),
    ("10  Fix and resolve", "Fraud is restored, the SLI recovers, the alert resolves, and the budget spent is recorded for the postmortem and policy.", "green"),
]
N = len(STEPS)


def window_anim(i0, i1=None, on=1, off=0, n=None, t=None):
    n, t = n or N, t or T
    i1 = i0 if i1 is None else i1
    a, z, f = i0 / n, (i1 + 1) / n, 0.004
    kt, vals = [0.0], [on if i0 == 0 else off]
    if i0 > 0:
        kt += [a - f, a]
        vals += [off, on]
    if i1 < n - 1:
        kt += [z - f, z]
        vals += [on, off]
    kt.append(1.0)
    vals.append(on if i1 == n - 1 else off)
    return (f'<animate attributeName="opacity" values="{";".join(str(v) for v in vals)}" '
            f'keyTimes="{";".join(f"{k:.4f}" for k in kt)}" dur="{t}s" repeatCount="indefinite"/>')


def stroke_anim(color_a, color_b, i0, i1):
    a, z, f = i0 / N, (i1 + 1) / N, 0.004
    return (f'<animate attributeName="stroke" values="{color_a};{color_a};{color_b};{color_b};{color_a};{color_a}" '
            f'keyTimes="0;{a - f:.4f};{a:.4f};{z - f:.4f};{z:.4f};1" dur="{T}s" repeatCount="indefinite"/>')


def dots(pid, color, n=3, dur=1.6):
    return "".join(
        f'<circle r="4" fill="{C[color]}"><animateMotion dur="{dur}s" begin="{-k * dur / n:.2f}s" repeatCount="indefinite">'
        f'<mpath href="#{pid}" xlink:href="#{pid}"/></animateMotion></circle>' for k in range(n))


PATHS = {
    "p_c_g": "M160 148 L200 148", "p_g_p": "M330 148 L380 148",
    "p_p_f": "M540 140 L620 140", "p_f_p": "M620 160 L540 160",
    "p_p_db": "M445 181 L445 245", "p_p_r": "M540 175 C560 200 580 230 640 245",
    "p_r_l": "M760 273 L810 273", "p_l_db": "M880 301 C880 340 470 340 470 301",
    "p_metrics": "M760 140 L960 150", "p_logs": "M950 262 C985 262 940 240 960 240",
    "p_traces": "M900 301 C920 320 940 318 960 315",
    "p_prom_am": "M1120 150 L1200 150", "p_am_pg": "M1280 190 L1280 215", "p_pg_oc": "M1280 265 L1280 300",
    "p_graf_prom": "M960 430 L930 430 L930 175 L960 175", "p_oc_graf": "M1220 356 C1180 380 1160 410 1120 425",
    "p_oc_rb": "M1280 356 L1280 400", "p_graf_tempo": "M1020 400 L1020 340",
}
LAYERS = {
    0: [("p_c_g", "teal"), ("p_g_p", "teal")],
    1: [("p_p_f", "orange"), ("p_f_p", "orange"), ("p_p_db", "blue")],
    2: [("p_p_r", "red"), ("p_r_l", "red"), ("p_l_db", "blue")],
    3: [("p_metrics", "blue"), ("p_logs", "teal"), ("p_traces", "purple")],
    4: [("p_graf_prom", "green")],
    5: [("p_c_g", "red"), ("p_g_p", "red"), ("p_p_f", "red")],
    6: [("p_prom_am", "red")],
    7: [("p_am_pg", "red"), ("p_pg_oc", "red")],
    8: [("p_oc_graf", "yellow"), ("p_graf_prom", "yellow"), ("p_graf_tempo", "purple"), ("p_oc_rb", "yellow")],
    9: [("p_prom_am", "green"), ("p_am_pg", "green")],
}


def workflow():
    b = heading("Aurevia SRE Platform - Live Workflow", f"From a customer payment to an incident and back to normal - loops every {int(T)}s")
    b += container(30, 80, 880, 290, "PRODUCT", "orange")
    b += container(940, 80, 430, 400, "OBSERVABILITY AND INCIDENT RESPONSE", "blue")

    b += box(50, 120, 110, 56, "Customers", "web / API", "grey")
    b += box(200, 120, 130, 56, "Gateway", "nginx :8080", "teal")
    b += box(380, 120, 160, 56, "Payments API", ":8000", "orange", child=stroke_anim(C["orange"], C["red"], 5, 8))
    b += box(620, 120, 140, 56, "Fraud service", ":8001", "orange", child=stroke_anim(C["orange"], C["red"], 5, 8))
    b += box(380, 245, 160, 56, "PostgreSQL", "payments + ledger", "blue")
    b += box(620, 245, 140, 56, "Redis", "stream + cache", "red")
    b += box(810, 245, 100, 56, "Ledger", "worker", "orange")
    # error badge under fraud/payments during the incident
    b += (f'<text class="l" x="460" y="197" text-anchor="middle" style="fill:{C["red"]};font-weight:700" opacity="0">'
          f'HTTP 503 fraud_unavailable{window_anim(5, 8)}</text>')
    b += (f'<text class="l" x="460" y="197" text-anchor="middle" style="fill:{C["green"]};font-weight:700" opacity="1">'
          f'healthy{window_anim(5, 8, 0, 1)}</text>')

    b += box(960, 120, 160, 70, "Prometheus", "scrape, SLI rules|burn-rate alerts", "blue")
    b += box(960, 215, 160, 50, "Loki", "logs + trace_id", "teal")
    b += box(960, 290, 160, 50, "Tempo", "traces", "purple")
    b += box(960, 400, 160, 60, "Grafana", "4 dashboards", "green")
    b += box(1200, 120, 160, 70, "Alertmanager", "group, inhibit, route", "red")
    b += box(1200, 215, 160, 50, "Pager / chat", "ticket (alert-sink)", "red")
    b += box(1200, 300, 160, 56, "On-call SRE", "ack, triage, mitigate", "yellow")
    b += box(1200, 400, 160, 56, "Runbook", "+ postmortem", "yellow")

    # alert state chips above Prometheus
    def chip(x, w, text, color, i0, i1):
        return (f'<g opacity="0">{window_anim(i0, i1)}<rect x="{x}" y="92" width="{w}" height="20" rx="10" fill="{C[color]}"/>'
                f'<text class="l" x="{x + w / 2}" y="106" text-anchor="middle" style="fill:#111827;font-weight:700">{text}</text></g>')
    # state chips sit at the right end of the container header so they never cover its title
    b += chip(1270, 90, "PENDING", "yellow", 6, 6) + chip(1270, 90, "FIRING", "red", 7, 8) + chip(1270, 90, "OK", "green", 9, 9)
    b += (f'<g opacity="1">{window_anim(5, 9, 0, 1)}<rect x="1270" y="92" width="90" height="20" rx="10" fill="{C["green"]}"/>'
          f'<text class="l" x="1315" y="106" text-anchor="middle" style="fill:#111827;font-weight:700">OK</text></g>')

    for pid, d in PATHS.items():
        b += f'<path id="{pid}" d="{d}" fill="none" stroke="{LINE}" stroke-width="1.5" stroke-dasharray="3 5"/>'
    for i, items in LAYERS.items():
        b += f'<g opacity="0">{window_anim(i)}' + "".join(dots(pid, col) for pid, col in items) + "</g>"

    # caption panel
    b += f'<rect x="30" y="510" width="1340" height="170" rx="14" fill="{PANEL}" stroke="{LINE}"/>'
    for i, (title, desc, col) in enumerate(STEPS):
        g = f'<g opacity="0">{window_anim(i)}'
        g += f'<text x="60" y="552" style="font-size:22px;font-weight:700;fill:{C[col]}">{title}</text>'
        words, lines, cur = desc.split(), [], ""
        for w_ in words:
            if len(cur) + len(w_) > 120:
                lines.append(cur)
                cur = w_
            else:
                cur = (cur + " " + w_).strip()
        lines.append(cur)
        for k, ln in enumerate(lines):
            g += f'<text x="60" y="{584 + 24 * k}" style="font-size:16px">{ln}</text>'
        b += g + "</g>"
    for i in range(N):
        cx = 700 - (N - 1) * 22 + i * 44
        b += f'<circle cx="{cx}" cy="712" r="7" fill="{LINE}"/>'
        b += f'<circle cx="{cx}" cy="712" r="7" fill="{C[STEPS[i][2]]}" opacity="0">{window_anim(i)}</circle>'
        b += f'<text class="s" x="{cx}" y="738" text-anchor="middle">{i + 1}</text>'
    b += (f'<text class="s" x="700" y="765" text-anchor="middle">Reproduce it yourself: make up, then make chaos-fraud-down and make chaos-reset. '
          f'The smoke test asserts steps 1-10.</text>')
    return svg(1400, 790, b, "Aurevia SRE platform live workflow")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "architecture-static.svg").write_text(architecture(), encoding="utf-8")
    (OUT / "workflow.svg").write_text(workflow(), encoding="utf-8")
    (OUT / "architecture.svg").write_text(architecture(live=True), encoding="utf-8")
    print("written", OUT)
