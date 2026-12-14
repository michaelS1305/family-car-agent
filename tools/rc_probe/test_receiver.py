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

    def post(self, offset=0, auth=None, alter=False, duplicate=False, raw=None,
             wrong_key=False):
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
            body = next(parts)
            return dict(type="http.request", body=body, more_body=len(body) == 10)

        async def send(message):
            response.append(message)

        asyncio.run(self.app(dict(type="http", method="POST", path="/sandbox",
                                  headers=headers), receive, send))
        self.assertEqual(response[1]["body"], b"")
        return response[0]["status"]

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
        with self.assertRaises(ValueError):
            Probe(self.path, "dev", *self.keys[:2], secrets.token_hex(32))

    def test_concurrent_delivery(self):
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(list(pool.map(self.post, range(6))), [200]*6)
        self.assertEqual(len(self.rows()), 1)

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
