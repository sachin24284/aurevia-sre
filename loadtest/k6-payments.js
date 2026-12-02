// Load test: docker compose --profile loadtest run --rm k6
// Pass/fail thresholds mirror the SLOs, so a regression fails CI before it burns production budget.
import http from 'k6/http';
import { check, sleep } from 'k6';

const TARGET = __ENV.TARGET || 'http://gateway:8080';

export const options = {
  stages: [
    { duration: '30s', target: 20 },   // ramp up
    { duration: '1m', target: 50 },    // sustained load
    { duration: '30s', target: 0 },    // ramp down
  ],
  thresholds: {
    // availability SLO: 5xx errors must stay below 0.1%
    http_req_failed: ['rate<0.001'],
    // latency SLO: 99% of payment creations under 500ms
    'http_req_duration{name:create}': ['p(99)<500'],
    checks: ['rate>0.99'],
  },
};

export default function () {
  const key = `${__VU}-${__ITER}-${Date.now()}`;
  const res = http.post(
    `${TARGET}/v1/payments`,
    JSON.stringify({
      from_account: `k6-${__VU}`, to_account: `k6-dest-${__ITER % 50}`,
      amount: 10 + (__ITER % 90), currency: 'USD', idempotency_key: key,
    }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'create' } },
  );
  check(res, { 'created': (r) => r.status === 201 });

  if (res.status === 201) {
    const id = res.json('id');
    const get = http.get(`${TARGET}/v1/payments/${id}`, { tags: { name: 'get' } });
    check(get, { 'fetched': (r) => r.status === 200 });
    // client retry with the same key must be idempotent
    const replay = http.post(`${TARGET}/v1/payments`, res.request.body,
      { headers: { 'Content-Type': 'application/json' }, tags: { name: 'replay' } });
    check(replay, { 'replay is 200 with same id': (r) => r.status === 200 && r.json('id') === id });
  }
  sleep(0.2);
}
