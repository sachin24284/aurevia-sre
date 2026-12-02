"""fraud-service: scores a payment and returns approve/decline.

Rules: blocked accounts and very large amounts are declined; mid-size amounts get a higher score.
Chaos (error rate / latency) is applied to /v1/score to rehearse dependency failures.
"""
import os
import random

from common import obs

SCORES = obs.Counter("fraud_decisions_total", "Fraud decisions.", ["decision"])
DECLINE_ABOVE = float(os.getenv("DECLINE_ABOVE", "5000"))


def score(payment):
    amount = float(payment.get("amount", 0))
    accounts = (payment.get("from_account", ""), payment.get("to_account", ""))
    if any(a.startswith("blocked-") for a in accounts):
        return {"score": 0.99, "decision": "decline", "reason": "blocked_account"}
    if amount > DECLINE_ABOVE:
        return {"score": 0.95, "decision": "decline", "reason": "amount_limit"}
    base = 0.5 if amount > 1000 else random.uniform(0.0, 0.2)
    return {"score": round(base, 2), "decision": "approve", "reason": "ok"}


def build_app():
    app = obs.App()

    @app.route("POST", "/v1/score", chaos=True)
    def v1_score(req):
        result = score(req.json())
        SCORES.inc(decision=result["decision"])
        return 200, result

    return app


def main():
    obs.SERVICE = os.getenv("SERVICE_NAME", "fraud")
    build_app().serve(int(os.getenv("PORT", "8001")))


if __name__ == "__main__":
    main()
