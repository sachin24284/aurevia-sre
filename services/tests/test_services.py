"""Unit tests (stdlib only; in-memory fakes, no Docker, no network).

Run from the repo root:  python -m unittest discover -s services/tests -v
"""
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import obs  # noqa: E402
from common.store import MemoryBus, MemoryStore  # noqa: E402
from fraud import app as fraud_app  # noqa: E402
from ledger import worker  # noqa: E402
from payments import app as pay  # noqa: E402


class StubFraud:
    def __init__(self):
        self.down = False

    def score(self, p):
        if self.down:
            raise pay.DependencyError("fraud down")
        return fraud_app.score(p)


def body(**kw):
    d = {"from_account": "acc-1", "to_account": "acc-2", "amount": 25.5, "currency": "USD",
         "idempotency_key": "k-1"}
    d.update(kw)
    return json.dumps(d).encode()


class PaymentsTest(unittest.TestCase):
    def setUp(self):
        self.store, self.bus, self.fraud = MemoryStore(), MemoryBus(), StubFraud()
        self.app = pay.build_app(pay.Deps(self.store, self.bus, self.fraud))

    def post(self, **kw):
        code, _, data = self.app.handle("POST", "/v1/payments", {}, body(**kw))
        return code, json.loads(data)

    def test_approved_payment_persists_and_emits_event(self):
        code, p = self.post()
        self.assertEqual(code, 201)
        self.assertEqual(p["status"], "approved")
        self.assertIn(p["id"], self.store.payments)
        self.assertEqual(len(self.bus.events), 1)
        self.assertEqual(self.bus.events[0]["amount_cents"], 2550)

    def test_idempotent_replay_returns_same_payment(self):
        _, first = self.post(idempotency_key="same")
        code, second = self.post(idempotency_key="same")
        self.assertEqual(code, 200)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(self.store.payments), 1)
        self.assertEqual(len(self.bus.events), 1)

    def test_idempotent_replay_without_redis(self):
        _, first = self.post(idempotency_key="same2")
        self.bus.keys.clear()  # cache lost -> database unique key must still dedupe
        code, second = self.post(idempotency_key="same2")
        self.assertEqual(code, 200)
        self.assertEqual(first["id"], second["id"])

    def test_declined_is_402_and_not_ledgered(self):
        code, p = self.post(from_account="blocked-9", idempotency_key="k-blocked")
        self.assertEqual(code, 402)
        self.assertEqual(p["status"], "declined")
        self.assertEqual(self.bus.events, [])

    def test_large_amount_declined(self):
        code, _ = self.post(amount=9000, idempotency_key="k-big")
        self.assertEqual(code, 402)

    def test_validation(self):
        for bad in ({"amount": -1}, {"amount": "x"}, {"currency": "XXX"}, {"to_account": "acc-1"},
                    {"idempotency_key": ""}, {"amount": True}):
            code, _ = self.post(**bad)
            self.assertEqual(code, 422, bad)

    def test_fraud_down_is_503_and_counted_as_failed(self):
        self.fraud.down = True
        before = pay.PAYMENTS.values.get(("failed",), 0)
        code, p = self.post(idempotency_key="k-f")
        self.assertEqual(code, 503)
        self.assertEqual(p["error"], "fraud_unavailable")
        self.assertEqual(pay.PAYMENTS.values[("failed",)], before + 1)
        self.assertEqual(self.store.payments, {})

    def test_database_down_is_503(self):
        self.store.fail = True
        code, _ = self.post(idempotency_key="k-db")
        self.assertEqual(code, 503)

    def test_redis_down_does_not_fail_payments(self):
        self.bus.fail = True
        code, _ = self.post(idempotency_key="k-r")
        self.assertEqual(code, 201)

    def test_get_payment_and_404(self):
        _, p = self.post(idempotency_key="k-g")
        code, _, data = self.app.handle("GET", f"/v1/payments/{p['id']}")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(data)["id"], p["id"])
        code, _, _ = self.app.handle("GET", "/v1/payments/nope")
        self.assertEqual(code, 404)

    def test_readyz_reflects_db(self):
        self.assertEqual(self.app.handle("GET", "/readyz")[0], 200)
        self.store.fail = True
        self.assertEqual(self.app.handle("GET", "/readyz")[0], 503)

    def test_metrics_exposed_with_bounded_labels(self):
        self.post(idempotency_key="k-m")
        self.app.handle("GET", "/v1/payments/some-random-id-123")
        self.app.handle("GET", "/totally/unknown/path/123")
        _, _, data = self.app.handle("GET", "/metrics")
        text = data.decode()
        self.assertIn('http_requests_total{method="POST",route="/v1/payments",code="201"}', text)
        self.assertIn('route="/v1/payments/{id}"', text)
        self.assertNotIn("some-random-id-123", text)
        self.assertIn('http_request_duration_seconds_bucket{route="/v1/payments",le="0.5"}', text)
        self.assertIn("payments_total{status=", text)

    def test_chaos_error_injection_gives_500(self):
        self.app.handle("POST", "/chaos", {}, b'{"error_rate": 1}')
        code, _ = self.post(idempotency_key="k-chaos")
        self.assertEqual(code, 500)
        self.app.handle("POST", "/chaos", {}, b'{"error_rate": 0}')
        self.assertEqual(self.post(idempotency_key="k-chaos2")[0], 201)

    def test_chaos_validation(self):
        self.assertEqual(self.app.handle("POST", "/chaos", {}, b'{"error_rate": 7}')[0], 400)
        self.assertEqual(self.app.handle("POST", "/chaos", {}, b'{"latency_ms": "x"}')[0], 400)
        self.assertEqual(self.app.handle("POST", "/chaos", {}, b'not json')[0], 400)


class FraudTest(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(fraud_app.score({"amount": 10, "from_account": "a", "to_account": "b"})["decision"], "approve")
        self.assertEqual(fraud_app.score({"amount": 10, "from_account": "blocked-1", "to_account": "b"})["decision"], "decline")
        self.assertEqual(fraud_app.score({"amount": 99999, "from_account": "a", "to_account": "b"})["decision"], "decline")

    def test_http(self):
        app = fraud_app.build_app()
        code, _, data = app.handle("POST", "/v1/score", {}, b'{"amount": 5, "from_account": "a", "to_account": "b"}')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(data)["decision"], "approve")


class LedgerTest(unittest.TestCase):
    EVENT = {"payment_id": "p1", "from_account": "a", "to_account": "b", "amount_cents": "1000", "currency": "USD"}

    def test_double_entry_balances(self):
        e = worker.entries_for(self.EVENT)
        debit = sum(x["amount_cents"] for x in e if x["direction"] == "debit")
        credit = sum(x["amount_cents"] for x in e if x["direction"] == "credit")
        self.assertEqual(debit, credit)
        self.assertEqual({x["direction"] for x in e}, {"debit", "credit"})

    def test_process_is_idempotent(self):
        store = MemoryStore()
        worker.process_event(store, self.EVENT)
        worker.process_event(store, self.EVENT)  # redelivery after a crash must not double-post
        self.assertEqual(len(store.ledger), 2)


class ObsTest(unittest.TestCase):
    def test_histogram_is_cumulative(self):
        reg = obs.Registry()
        h = obs.Histogram("t_seconds", "t", ["r"], registry=reg)
        for v in (0.001, 0.2, 3.0):
            h.observe(v, r="x")
        lines = [l for l in reg.render().splitlines() if "_bucket" in l and not l.startswith("#")]
        vals = [int(l.split()[-1]) for l in lines]
        self.assertEqual(vals, sorted(vals))
        self.assertEqual(vals[-1], 3)

    def test_label_mismatch_raises(self):
        c = obs.Counter("x_total", "x", ["a"], registry=obs.Registry())
        with self.assertRaises(ValueError):
            c.inc(b="1")

    def test_traceparent_roundtrip_and_child_span(self):
        with obs.span("parent") as p:
            tp = obs.current_traceparent()
            self.assertEqual(obs.parse_traceparent(tp), (p["trace_id"], p["span_id"]))
            with obs.span("child") as c:
                self.assertEqual(c["trace_id"], p["trace_id"])
                self.assertEqual(c["parent_id"], p["span_id"])
        self.assertIsNone(obs.current_traceparent())
        self.assertIsNone(obs.parse_traceparent("garbage"))

    def test_server_span_continues_incoming_trace(self):
        tid, sid = "a" * 32, "b" * 16
        with obs.span("srv", kind=2, traceparent=f"00-{tid}-{sid}-01") as s:
            self.assertEqual(s["trace_id"], tid)
            self.assertEqual(s["parent_id"], sid)

    def test_otlp_payload_shape(self):
        with obs.span("x") as s:
            pass
        payload = obs.build_otlp([s])
        sp = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual(len(sp["traceId"]), 32)
        self.assertEqual(len(sp["spanId"]), 16)
        self.assertEqual(sp["status"]["code"], 1)


class RealSocketTest(unittest.TestCase):
    """Real HTTP servers on ephemeral ports: gateway-less payments -> (HTTP) fraud, exactly as in the stack."""

    @classmethod
    def setUpClass(cls):
        cls.fraud_srv = fraud_app.build_app().make_server(0)
        cls.fraud_app_chaos = None
        threading.Thread(target=cls.fraud_srv.serve_forever, daemon=True).start()
        fraud_url = f"http://127.0.0.1:{cls.fraud_srv.server_address[1]}"
        cls.store, cls.bus = MemoryStore(), MemoryBus()
        deps = pay.Deps(cls.store, cls.bus, pay.FraudClient(fraud_url, timeout=2))
        cls.pay_srv = pay.build_app(deps).make_server(0)
        threading.Thread(target=cls.pay_srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.pay_srv.server_address[1]}"
        cls.fraud_url = fraud_url

    @classmethod
    def tearDownClass(cls):
        cls.fraud_srv.shutdown()
        cls.pay_srv.shutdown()

    def call(self, base, path, method="GET", body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def payment(self, **kw):
        d = {"from_account": "a", "to_account": "b", "amount": 10, "currency": "EUR", "idempotency_key": "rs-1"}
        d.update(kw)
        return self.call(self.base, "/v1/payments", "POST", d,
                         {"Content-Type": "application/json", "traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"})

    def test_full_path_over_real_sockets(self):
        code, body = self.payment(idempotency_key="rs-ok")
        self.assertEqual(code, 201, body)
        code, body2 = self.payment(idempotency_key="rs-ok")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["id"], json.loads(body2)["id"])
        self.assertEqual(self.payment(from_account="blocked-x", idempotency_key="rs-bl")[0], 402)
        code, metrics = self.call(self.base, "/metrics")
        self.assertEqual(code, 200)
        self.assertIn("payments_total{status=", metrics)
        self.assertIn("dependency_duration_seconds_bucket{dep=\"fraud\"", metrics)
        self.assertEqual(self.call(self.base, "/healthz")[0], 200)

    def test_fraud_outage_over_real_http_gives_503(self):
        self.call(self.fraud_url, "/chaos", "POST", {"error_rate": 1})
        try:
            code, body = self.payment(idempotency_key="rs-down")
            self.assertEqual(code, 503)
            self.assertIn("fraud_unavailable", body)
        finally:
            self.call(self.fraud_url, "/chaos", "POST", {"error_rate": 0})
        self.assertEqual(self.payment(idempotency_key="rs-up")[0], 201)

    def test_fraud_unreachable_gives_503(self):
        deps = pay.Deps(MemoryStore(), MemoryBus(), pay.FraudClient("http://127.0.0.1:9", timeout=0.5))
        code, _, _ = pay.build_app(deps).handle("POST", "/v1/payments", {}, body(idempotency_key="rs-conn"))
        self.assertEqual(code, 503)


if __name__ == "__main__":
    unittest.main()
