"""Persistence + messaging adapters. Real backends (Postgres, Redis) and in-memory fakes for tests/dev."""
import os
import threading
import time


class DuplicateKey(Exception):
    pass


# ------------------------------------------------------------------ Postgres
class PgStore:
    def __init__(self, dsn):
        import psycopg2.errors  # imported lazily: tests do not need the driver
        import psycopg2.pool
        max_connections = int(os.getenv("PG_POOL_MAX_CONN", "10"))
        self.pool = psycopg2.pool.ThreadedConnectionPool(1, max_connections, dsn, connect_timeout=3)
        self._pool_slots = threading.BoundedSemaphore(max_connections)
        self._errors = psycopg2.errors

    def _getconn(self):
        if not self._pool_slots.acquire(timeout=1):
            raise TimeoutError("connection pool exhausted")
        try:
            return self.pool.getconn()
        except BaseException:
            self._pool_slots.release()
            raise

    def _putconn(self, conn):
        try:
            self.pool.putconn(conn)
        finally:
            self._pool_slots.release()

    def _run(self, sql, args=(), fetch=False):
        conn = self._getconn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql, args)
                return cur.fetchall() if fetch else None
        finally:
            self._putconn(conn)

    def ready(self):
        self._run("SELECT 1")
        return True

    def insert_payment(self, p):
        try:
            self._run(
                "INSERT INTO payments (id, idempotency_key, from_account, to_account, amount_cents, currency, status) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (p["id"], p["idempotency_key"], p["from_account"], p["to_account"], p["amount_cents"],
                 p["currency"], p["status"]))
        except self._errors.UniqueViolation as e:
            raise DuplicateKey(p["idempotency_key"]) from e
        return p

    def get_payment(self, pid):
        rows = self._run("SELECT id, idempotency_key, from_account, to_account, amount_cents, currency, status "
                         "FROM payments WHERE id=%s", (pid,), fetch=True)
        return self._row(rows[0]) if rows else None

    def get_by_key(self, key):
        rows = self._run("SELECT id, idempotency_key, from_account, to_account, amount_cents, currency, status "
                         "FROM payments WHERE idempotency_key=%s", (key,), fetch=True)
        return self._row(rows[0]) if rows else None

    @staticmethod
    def _row(r):
        return dict(zip(("id", "idempotency_key", "from_account", "to_account", "amount_cents", "currency", "status"), r))

    def insert_ledger(self, payment_id, entries):
        conn = self._getconn()
        try:
            with conn, conn.cursor() as cur:
                for e in entries:
                    cur.execute("INSERT INTO ledger_entries (payment_id, account, direction, amount_cents, currency) "
                                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                (payment_id, e["account"], e["direction"], e["amount_cents"], e["currency"]))
        finally:
            self._putconn(conn)


class MemoryStore:
    def __init__(self):
        self.payments, self.keys, self.ledger = {}, {}, []
        self.lock = threading.Lock()
        self.fail = False  # tests flip this to simulate a database outage

    def ready(self):
        if self.fail:
            raise RuntimeError("db down")
        return True

    def insert_payment(self, p):
        if self.fail:
            raise RuntimeError("db down")
        with self.lock:
            if p["idempotency_key"] in self.keys:
                raise DuplicateKey(p["idempotency_key"])
            self.payments[p["id"]] = dict(p)
            self.keys[p["idempotency_key"]] = p["id"]
        return p

    def get_payment(self, pid):
        return self.payments.get(pid)

    def get_by_key(self, key):
        pid = self.keys.get(key)
        return self.payments.get(pid) if pid else None

    def insert_ledger(self, payment_id, entries):
        with self.lock:
            for e in entries:
                if not any(x["payment_id"] == payment_id and x["direction"] == e["direction"] for x in self.ledger):
                    self.ledger.append({"payment_id": payment_id, **e})


# ------------------------------------------------------------------ Redis (idempotency cache + event stream)
STREAM = "payments.events"
GROUP = "ledger"


class RedisBus:
    def __init__(self, url):
        import redis  # lazy
        self.r = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2, decode_responses=True)

    def get_key(self, key):
        return self.r.get(f"idem:{key}")

    def set_key(self, key, payment_id, ttl=86400):
        self.r.set(f"idem:{key}", payment_id, ex=ttl)

    def publish(self, event):
        self.r.xadd(STREAM, {k: str(v) for k, v in event.items()}, maxlen=100000, approximate=True)

    def ensure_group(self):
        try:
            self.r.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
        except Exception as e:  # noqa: BLE001 - BUSYGROUP means it already exists
            if "BUSYGROUP" not in str(e):
                raise

    def read(self, consumer, block_ms=2000, count=20):
        res = self.r.xreadgroup(GROUP, consumer, {STREAM: ">"}, count=count, block=block_ms)
        return [(mid, fields) for _, msgs in res for mid, fields in msgs]

    def ack(self, mid):
        self.r.xack(STREAM, GROUP, mid)

    def lag(self):
        """Events not yet delivered or still pending for the ledger group."""
        for g in self.r.xinfo_groups(STREAM):
            if g["name"] == GROUP:
                return int(g.get("lag") or 0) + int(g.get("pending") or 0)
        return 0


class MemoryBus:
    def __init__(self):
        self.keys, self.events = {}, []
        self.fail = False

    def get_key(self, key):
        if self.fail:
            raise RuntimeError("redis down")
        return self.keys.get(key)

    def set_key(self, key, payment_id, ttl=86400):
        if self.fail:
            raise RuntimeError("redis down")
        self.keys[key] = payment_id

    def publish(self, event):
        if self.fail:
            raise RuntimeError("redis down")
        self.events.append(event)

    def lag(self):
        return len(self.events)


def wait_for(fn, what, attempts=30, delay=2):
    """Retry helper so services survive slow dependency start-up."""
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if i == attempts - 1:
                raise
            time.sleep(delay)
