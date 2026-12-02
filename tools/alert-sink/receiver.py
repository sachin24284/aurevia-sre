"""Alert sink: stand-in for PagerDuty/Slack/Jira. Receives Alertmanager webhooks.

  POST /alert/<channel>   channel = pager | chat | ticket
  GET  /alerts            JSON list of received notifications
  DELETE /alerts          clear
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RECEIVED = []
LOCK = threading.Lock()


def extract(payload, channel):
    recs = []
    for a in payload.get("alerts", []):
        labels = a.get("labels", {})
        recs.append({
            "received_at": time.time(),
            "channel": channel,
            "status": a.get("status"),
            "alertname": labels.get("alertname"),
            "severity": labels.get("severity"),
            "team": labels.get("team"),
            "summary": a.get("annotations", {}).get("summary", ""),
            "runbook_url": a.get("annotations", {}).get("runbook_url", ""),
        })
    return recs


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz":
            return self._send(200, {"status": "ok"})
        if self.path == "/alerts":
            with LOCK:
                return self._send(200, list(RECEIVED))
        self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if self.path == "/alerts":
            with LOCK:
                RECEIVED.clear()
            return self._send(200, {"cleared": True})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.startswith("/alert/"):
            return self._send(404, {"error": "not found"})
        channel = self.path.split("/")[2] or "default"
        n = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(n))
        except json.JSONDecodeError:
            return self._send(400, {"error": "invalid json"})
        recs = extract(payload, channel)
        with LOCK:
            RECEIVED.extend(recs)
        for r in recs:
            print(f"[{channel.upper():6}] {r['status'].upper():9} {r['alertname']} sev={r['severity']} {r['summary']}", flush=True)
        self._send(200, {"accepted": len(recs)})


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5001"))
    print(f"alert sink on :{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
