import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from receiver import LIMIT, Probe, SIGNATURE


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "observations.sqlite3"
        self.keys = [secrets.token_hex(32) for _ in range(3)]
        self.app = Probe(self.path, "dev", *self.keys)
        self.event = dict(id="event-secret", app_id="dev", environment="SANDBOX",
                          store="APP_STORE", type="RENEWAL", app_user_id="private",
                          subscriber_attributes={"email": "sensitive"},
                          original_transaction_id="private-original",
                          transaction_id="private-renewal", expiration_at_ms=123,
                          product_id="fca_dev_plus_family_s_monthly",
                          entitlement_ids=["plus_family_s", "private"])

    def rows(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT id,facts FROM observations").fetchall()

    def deliveries(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT event_id, received_ms, signed_s, envelope "
                              "FROM deliveries ORDER BY rowid").fetchall()

    def post(self, offset=0, auth=None, alter=False, duplicate=False, raw=None,
             wrong_key=False, delay=0, query=b"", method="POST", path="/sandbox"):
        raw = raw if raw is not None else json.dumps({"event": self.event}, indent=2).encode()
        t = str(int(time.time()) + offset).encode()
        digest = hmac.new(self.keys[2 if wrong_key else 1].encode(), t+b"."+raw,
                          hashlib.sha256).hexdigest().encode()
        headers = [(b"authorization", self.keys[0].encode() if auth is None else auth),
                   (SIGNATURE, b"t="+t+b",v1="+digest)]
        if alter:
            raw += b" "
        if duplicate:
            headers.append(headers[1])
        parts = iter([raw[:10], raw[10:]])
        response = []

        async def receive():
            if delay:
                await asyncio.sleep(delay)
            body = next(parts)
            return dict(type="http.request", body=body, more_body=len(body) == 10)

        async def send(message):
            response.append(message)

        asyncio.run(self.app(dict(type="http", method=method, path=path, query_string=query,
                                  headers=headers), receive, send))
        self.assertEqual(response[1]["body"], b"")
        return response[0]["status"]

    def arm(self):
        user = "probe-00000000-0000-4000-8000-000000000001-C"
        self.event.update(type="INITIAL_PURCHASE", app_user_id=user,
                          product_id="fca_dev_plus_personal_monthly",
                          entitlement_ids=["plus_personal"])
        self.app = Probe(self.path, "dev", *self.keys, fail_initial_for=user)

    def test_failure_off_by_default_and_no_retroactive_failure(self):
        default = self.app
        self.arm()
        armed, self.app = self.app, default
        self.assertEqual(self.post(), 200)
        self.app = armed
        self.assertEqual(self.post(), 200)
        self.event["id"] = "new"
        self.assertEqual(self.post(), 503)

    def test_failure_scope(self):
        with self.assertRaises(ValueError):
            Probe(self.path, "dev", *self.keys, fail_initial_for="*")
        self.arm()
        self.assertEqual(self.post(wrong_key=True), 401)
        self.assertEqual(self.post(auth=b"wrong"), 401)
        for key, value, code in [
            ("app_id", "other", 403), ("environment", "PRODUCTION", 403),
            ("store", "PLAY_STORE", 403), ("type", "RENEWAL", 200),
            ("app_user_id", "other", 200),
            ("product_id", "fca_dev_plus_family_s_monthly", 200)
        ]:
            with self.subTest(key=key), patch.dict(self.event, {key: value, "id": key}):
                self.assertEqual(self.post(), code)
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(self.post(), 503)

    def test_failure_durable_after_restart(self):
        self.arm()
        self.assertEqual(self.post(-30), 503)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(len(self.deliveries()), 1)
        self.arm()
        self.assertEqual(self.post(), 200)
        first, retry = self.deliveries()
        self.assertEqual(first[0], retry[0])
        self.assertNotEqual(first[3], retry[3])
        self.assertEqual(len(self.rows()), 1)
        self.event["id"] = "later"
        self.assertEqual(self.post(), 200)

    def test_concurrent_failure_claim(self):
        self.arm()
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda _: self.post(), range(6)))
        self.assertEqual(sorted(results), [200]*5 + [503])
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(len(self.deliveries()), 6)

    def test_concurrent_distinct_events_share_one_failure(self):
        self.arm()
        bodies = [json.dumps({"event": dict(self.event, id=str(i))}).encode() for i in range(6)]
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda body: self.post(raw=body), bodies))
        self.assertEqual(sorted(results), [200]*5 + [503])
        self.assertEqual(len(self.rows()), 6)
        self.assertEqual(len(self.deliveries()), 6)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT event_id FROM initial_failure").fetchall(),
                             [(self.app.tag(str(results.index(503))),)])

    def test_failure_claim_rollback(self):
        self.arm()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TRIGGER abort_claim AFTER INSERT ON initial_failure "
                       "BEGIN SELECT RAISE(ABORT, 'synthetic'); END")
        self.assertEqual(self.post(), 503)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.deliveries(), [])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM initial_failure").fetchone(), (0,))
            db.execute("DROP TRIGGER abort_claim")
        self.assertEqual(self.post(), 503)
        self.assertEqual(self.post(), 200)
        self.assertEqual(len(self.deliveries()), 2)

    def test_minimized(self):
        self.assertEqual(self.post(), 200)
        rows = self.rows()
        for marker in ("private", "sensitive", "event-secret", *self.keys):
            self.assertNotIn(marker, str(rows))
        facts = json.loads(rows[0][1])
        self.assertEqual(facts["product_id"], "plus_family_s")
        self.assertEqual(facts["entitlements"], ["plus_family_s"])
        self.assertEqual(facts["expiration_at_ms"], 123)

    def test_raw_and_auth(self):
        for args in (dict(alter=True), dict(auth=b""), dict(wrong_key=True),
                     dict(duplicate=True), dict(offset=-310), dict(offset=310)):
            self.assertEqual(self.post(**args), 401)
        self.assertFalse(self.rows())

    def test_invalid(self):
        self.assertEqual(self.post(raw=b"{"), 400)
        self.assertEqual(self.post(raw=b"x"*(LIMIT+1)), 413)
        del self.event["id"]
        self.assertEqual(self.post(), 400)

    def test_scope(self):
        for key, bad in (("environment", "PRODUCTION"), ("app_id", "other"),
                         ("environment", None), ("store", "PLAY_STORE")):
            original = self.event[key]
            self.event[key] = bad
            self.assertEqual(self.post(), 403)
            self.event[key] = original
        self.assertFalse(self.rows())

    def test_signed_redelivery_after_restart(self):
        self.assertEqual(self.post(-200), 200)
        self.app = Probe(self.path, "dev", *self.keys)
        self.assertEqual(self.post(), 200)
        self.assertEqual(len(self.rows()), 1)
        first, second = self.deliveries()
        self.assertEqual(first[0], second[0])
        self.assertGreaterEqual(second[1], first[1])
        self.assertGreater(second[2], first[2])
        self.assertNotEqual(first[3], second[3])
        with self.assertRaises(ValueError):
            Probe(self.path, "dev", *self.keys[:2], secrets.token_hex(32))

    def test_concurrent_delivery(self):
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(list(pool.map(self.post, range(6))), [200]*6)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(len(self.deliveries()), 6)

    def test_replay_preserves_single_event_and_identical_envelope(self):
        with patch.object(time, "time", return_value=int(time.time())):
            for _ in range(2):
                self.assertEqual(self.post(), 200)
        first, second = self.deliveries()
        self.assertEqual(first[3], second[3])
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.post(-400), 401)
        self.assertEqual(self.post(wrong_key=True), 401)
        self.assertEqual(len(self.deliveries()), 2)

    def test_legacy_first_delivery_backfilled_only_once(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TABLE deliveries")
            db.execute("INSERT INTO observations VALUES ('legacy',100,'{}')")
        for _ in range(2):
            Probe(self.path, "dev", *self.keys)
        self.assertEqual(self.deliveries(), [("legacy", 100000, None, None)])

    def test_atomic_write_failure(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TRIGGER fail BEFORE INSERT ON deliveries "
                       "BEGIN SELECT RAISE(ABORT, 'failure'); END")
        self.assertEqual(self.post(), 503)
        self.assertFalse(self.rows())
        self.assertFalse(self.deliveries())

    def test_route(self):
        for args in (dict(path="/"), dict(method="GET"), dict(query=b"debug=1")):
            self.assertEqual(self.post(**args), 404)
        self.assertFalse(self.deliveries())

    def test_total_body_timeout(self):
        with patch("receiver.READ_SECONDS", 0.05):
            self.assertEqual(self.post(delay=0.035), 408)
        self.assertFalse(self.deliveries())

    def test_sliding_window(self):
        with patch("receiver.REQUESTS_PER_MINUTE", 2), patch("receiver.time") as clock:
            clock.monotonic.return_value = 0
            self.assertEqual(self.post(auth=b""), 401)
            self.assertEqual(self.post(auth=b""), 401)
            clock.monotonic.return_value = 59.999
            self.assertEqual(self.post(), 429)
            clock.monotonic.return_value = 60
            self.assertEqual(self.post(auth=b""), 401)
        self.assertFalse(self.deliveries())

    def test_distinct_renewals_out_of_order(self):
        for i in (2, 1):
            self.event.update(id=str(i), transaction_id=str(i), event_timestamp_ms=i)
            self.assertEqual(self.post(), 200)
        a, b = [json.loads(row[1]) for row in self.rows()]
        self.assertEqual(a["original_transaction_id"], b["original_transaction_id"])
        self.assertNotEqual(a["transaction_id"], b["transaction_id"])

    def test_no_shared_secrets(self):
        with self.assertRaises(ValueError):
            Probe(self.path, "dev", *([self.keys[0]]*3))
