"""Shared observability toolkit for the Aurevia services (standard library only).

Provides the three pillars so every service is observable the same way:
  * metrics  - Prometheus text exposition (Counter / Gauge / Histogram)
  * logs     - structured JSON on stdout, carrying trace_id for log<->trace correlation
  * traces   - W3C traceparent propagation + OTLP/HTTP JSON export (Tempo)
plus a tiny HTTP framework (routing, per-route RED metrics, chaos injection).
"""
import contextlib
import contextvars
import json
import os
import queue
import random
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SERVICE = os.getenv("SERVICE_NAME", "unknown")
VERSION = os.getenv("SERVICE_VERSION", "1.0.0")
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


# ============================================================ metrics
def _esc(v):
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Registry:
    def __init__(self):
        self.metrics = []

    def add(self, m):
        self.metrics.append(m)

    def render(self):
        out = []
        for m in self.metrics:
            out.append(f"# HELP {m.name} {m.help}")
            out.append(f"# TYPE {m.name} {m.type}")
            for suffix, lvals, extra, value in m.samples():
                pairs = [f'{n}="{_esc(v)}"' for n, v in zip(m.labels, lvals)]
                if extra:
                    pairs.append(extra)
                lab = "{" + ",".join(pairs) + "}" if pairs else ""
                out.append(f"{m.name}{suffix}{lab} {value}")
        return "\n".join(out) + "\n"


REGISTRY = Registry()


class _Metric:
    def __init__(self, name, help_, labels=(), registry=None):
        self.name, self.help, self.labels = name, help_, tuple(labels)
        self.lock = threading.Lock()
        self.values = {}
        (registry or REGISTRY).add(self)

    def _key(self, kw):
        if set(kw) != set(self.labels):
            raise ValueError(f"{self.name}: expected labels {self.labels}, got {tuple(kw)}")
        return tuple(str(kw[l]) for l in self.labels)


class Counter(_Metric):
    type = "counter"

    def inc(self, amount=1, **kw):
        k = self._key(kw)
        with self.lock:
            self.values[k] = self.values.get(k, 0) + amount

    def samples(self):
        with self.lock:
            items = sorted(self.values.items())
        for k, v in items:
            yield "", k, "", v


class Gauge(_Metric):
    type = "gauge"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fn = None

    def set(self, value, **kw):
        k = self._key(kw)
        with self.lock:
            self.values[k] = value

    def inc(self, amount=1, **kw):
        k = self._key(kw)
        with self.lock:
            self.values[k] = self.values.get(k, 0) + amount

    def set_function(self, fn):
        """Compute the (label-less) value at scrape time."""
        self.fn = fn

    def samples(self):
        if self.fn:
            try:
                yield "", (), "", self.fn()
            except Exception:  # noqa: BLE001 - never break /metrics
                return
            return
        with self.lock:
            items = sorted(self.values.items())
        for k, v in items:
            yield "", k, "", v


class Histogram(_Metric):
    type = "histogram"

    def __init__(self, name, help_, labels=(), buckets=BUCKETS, registry=None):
        super().__init__(name, help_, labels, registry)
        self.buckets = tuple(buckets)

    def observe(self, value, **kw):
        k = self._key(kw)
        with self.lock:
            h = self.values.setdefault(k, [[0] * len(self.buckets), 0.0, 0])
            for i, le in enumerate(self.buckets):
                if value <= le:
                    h[0][i] += 1
            h[1] += value
            h[2] += 1

    def samples(self):
        with self.lock:
            items = sorted((k, [list(v[0]), v[1], v[2]]) for k, v in self.values.items())
        for k, (counts, total, n) in items:
            for le, c in zip(self.buckets, counts):
                yield "_bucket", k, f'le="{le}"', c
            yield "_bucket", k, 'le="+Inf"', n
            yield "_sum", k, "", round(total, 6)
            yield "_count", k, "", n


HTTP_REQUESTS = Counter("http_requests_total", "HTTP requests served.", ["method", "route", "code"])
HTTP_DURATION = Histogram("http_request_duration_seconds", "HTTP request latency.", ["route"])
BUILD_INFO = Gauge("service_build_info", "Service build information.", ["service", "version"])
BUILD_INFO.set(1, service=SERVICE, version=VERSION)
START_TIME = Gauge("service_start_time_seconds", "Process start time.")
START_TIME.set(round(time.time()))


# ============================================================ logging
_trace_ctx = contextvars.ContextVar("trace_ctx", default=None)  # (trace_id, span_id)


def log(level, msg, **fields):
    ctx = _trace_ctx.get()
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + f".{int(time.time() * 1000) % 1000:03d}Z",
           "level": level, "service": SERVICE, "msg": msg}
    if ctx:
        rec["trace_id"] = ctx[0]
    rec.update(fields)
    sys.stdout.write(json.dumps(rec, default=str) + "\n")
    sys.stdout.flush()


# ============================================================ tracing
class _Exporter:
    def __init__(self):
        self.q = queue.Queue(maxsize=5000)
        self.endpoint = os.getenv("OTLP_ENDPOINT", "")  # e.g. http://tempo:4318
        self.started = False

    def submit(self, span):
        if not self.endpoint:
            return
        if not self.started:
            self.started = True
            threading.Thread(target=self._loop, daemon=True).start()
        try:
            self.q.put_nowait(span)
        except queue.Full:
            pass

    def _loop(self):
        while True:
            batch = [self.q.get()]
            time.sleep(1.0)
            while len(batch) < 200:
                try:
                    batch.append(self.q.get_nowait())
                except queue.Empty:
                    break
            self.send(batch)

    def send(self, batch):
        body = json.dumps(build_otlp(batch)).encode()
        req = urllib.request.Request(self.endpoint.rstrip("/") + "/v1/traces", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=3).read()
        except (urllib.error.URLError, OSError):
            pass  # tracing must never affect the request path


EXPORTER = _Exporter()


def _attr(k, v):
    return {"key": k, "value": {"stringValue": str(v)}}


def build_otlp(spans):
    """Spans -> OTLP/HTTP JSON payload."""
    return {"resourceSpans": [{
        "resource": {"attributes": [_attr("service.name", SERVICE), _attr("service.version", VERSION)]},
        "scopeSpans": [{"scope": {"name": "aurevia.obs"}, "spans": [{
            "traceId": s["trace_id"], "spanId": s["span_id"], "parentSpanId": s["parent_id"],
            "name": s["name"], "kind": s["kind"],
            "startTimeUnixNano": str(s["start"]), "endTimeUnixNano": str(s["end"]),
            "attributes": [_attr(k, v) for k, v in s["attrs"].items()],
            "status": {"code": 2 if s.get("error") else 1},
        } for s in spans]}],
    }]}


def parse_traceparent(header):
    m = re.fullmatch(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}", (header or "").strip())
    return (m.group(1), m.group(2)) if m else None


def current_traceparent():
    ctx = _trace_ctx.get()
    return f"00-{ctx[0]}-{ctx[1]}-01" if ctx else None


@contextlib.contextmanager
def span(name, kind=1, attrs=None, traceparent=None):
    """kind: 1 internal, 2 server, 3 client. Yields a dict; add attributes via sp['attrs']."""
    parent = parse_traceparent(traceparent) if traceparent else _trace_ctx.get()
    trace_id = parent[0] if parent else secrets.token_hex(16)
    parent_id = parent[1] if parent else ""
    sid = secrets.token_hex(8)
    token = _trace_ctx.set((trace_id, sid))
    sp = {"trace_id": trace_id, "span_id": sid, "parent_id": parent_id, "name": name, "kind": kind,
          "attrs": dict(attrs or {}), "start": time.time_ns()}
    try:
        yield sp
    except Exception as e:
        sp["error"] = True
        sp["attrs"]["error.message"] = str(e)
        raise
    finally:
        sp["end"] = time.time_ns()
        _trace_ctx.reset(token)
        EXPORTER.submit(sp)


# ============================================================ chaos
class Chaos:
    """Runtime failure injection used for game days."""

    def __init__(self):
        self.error_rate = float(os.getenv("CHAOS_ERROR_RATE", "0"))
        self.latency_ms = int(os.getenv("CHAOS_LATENCY_MS", "0"))

    def state(self):
        return {"error_rate": self.error_rate, "latency_ms": self.latency_ms}

    def update(self, data):
        try:
            er = float(data.get("error_rate", self.error_rate))
            lat = int(data.get("latency_ms", self.latency_ms))
        except (TypeError, ValueError, AttributeError):
            return "error_rate must be a number and latency_ms an integer"
        if not 0.0 <= er <= 1.0:
            return "error_rate must be between 0 and 1"
        if not 0 <= lat <= 10000:
            return "latency_ms must be between 0 and 10000"
        self.error_rate, self.latency_ms = er, lat
        return None

    def apply(self):
        """Sleep for injected latency; return True when this request should fail."""
        if self.latency_ms:
            time.sleep(self.latency_ms / 1000.0)
        return random.random() < self.error_rate


# ============================================================ HTTP framework
class Request:
    def __init__(self, method, path, headers, body, params):
        self.method, self.path, self.headers, self.body, self.params = method, path, headers, body, params

    def json(self):
        if not self.body:
            return {}
        return json.loads(self.body)


class App:
    def __init__(self, chaos=None):
        self.routes = []  # (method, regex, template, fn, opts)
        self.chaos = chaos or Chaos()
        self.route("GET", "/metrics", observe=False)(lambda r: (200, REGISTRY.render(), "text/plain; version=0.0.4"))
        self.route("GET", "/healthz", observe=False)(lambda r: (200, {"status": "ok"}))
        self.route("GET", "/chaos", observe=False)(lambda r: (200, self.chaos.state()))
        self.route("POST", "/chaos", observe=False)(self._set_chaos)

    def _set_chaos(self, req):
        try:
            data = req.json()
        except json.JSONDecodeError:
            return 400, {"error": "invalid json"}
        err = self.chaos.update(data)
        return (400, {"error": err}) if err else (200, self.chaos.state())

    def route(self, method, template, observe=True, chaos=False):
        rx = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", template) + "$")

        def deco(fn):
            self.routes.append((method, rx, template, fn, {"observe": observe, "chaos": chaos}))
            return fn
        return deco

    def handle(self, method, path, headers=None, body=b""):
        """Pure function: (status, content_type, body_bytes). Used by the server and by tests."""
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        path = path.split("?")[0]
        t0 = time.perf_counter()
        match = None
        for m, rx, template, fn, opts in self.routes:
            mo = rx.match(path)
            if mo and m == method:
                match = (template, fn, opts, mo.groupdict())
                break
        if not match:
            code, payload, ctype = 404, {"error": "not found"}, "application/json"
            HTTP_REQUESTS.inc(method=method, route="other", code=404)
            return code, ctype, json.dumps(payload).encode()
        template, fn, opts, params = match
        req = Request(method, path, headers, body, params)
        if not opts["observe"]:
            return self._run(fn, req)
        with span(f"{method} {template}", kind=2, attrs={"http.method": method, "http.route": template},
                  traceparent=headers.get("traceparent")) as sp:
            if opts["chaos"] and self.chaos.apply():
                code, ctype, data = 500, "application/json", b'{"error":"injected failure"}'
            else:
                code, ctype, data = self._run(fn, req)
            sp["attrs"]["http.status_code"] = code
            if code >= 500:
                sp["error"] = True
            log("info" if code < 500 else "error", "request", method=method, route=template, status=code,
                duration_ms=round((time.perf_counter() - t0) * 1000, 1))
        HTTP_REQUESTS.inc(method=method, route=template, code=code)
        HTTP_DURATION.observe(time.perf_counter() - t0, route=template)
        return code, ctype, data

    @staticmethod
    def _run(fn, req):
        try:
            res = fn(req)
        except json.JSONDecodeError:
            return 400, "application/json", b'{"error":"invalid json"}'
        except Exception as e:  # noqa: BLE001
            log("error", "unhandled exception", error=repr(e))
            return 500, "application/json", b'{"error":"internal error"}'
        code, payload = res[0], res[1]
        ctype = res[2] if len(res) > 2 else "application/json"
        data = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
        return code, ctype, data

    def make_server(self, port):
        app = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                code, ctype, data = app.handle(method, self.path, dict(self.headers), body)
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._do("GET")

            def do_POST(self):
                self._do("POST")

        srv = ThreadingHTTPServer(("0.0.0.0", port), H)
        srv.daemon_threads = True
        return srv

    def serve(self, port):
        srv = self.make_server(port)
        log("info", "listening", port=srv.server_address[1])
        srv.serve_forever()
