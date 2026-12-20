"""Standalone sandbox ASGI probe. Never import the FCA application."""
import asyncio
from collections import deque
from contextlib import closing
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

SIGNATURE = b"x-revenuecat-webhook-signature"
LIMIT = 256 * 1024
READ_SECONDS = 5
REQUESTS_PER_MINUTE = 60
PLANS = {f"fca_dev_plus_{name}_monthly": f"plus_{name}"
         for name in ("personal", "family_s", "family_m")}
PLAY_PLANS = {f"fca_dev_{name}:monthly": name for name in PLANS.values()}
EVENTS = set("""INITIAL_PURCHASE RENEWAL CANCELLATION UNCANCELLATION EXPIRATION
PRODUCT_CHANGE BILLING_ISSUE TRANSFER TEMPORARY_ENTITLEMENT_GRANT REFUND_REVERSED
SUBSCRIPTION_EXTENDED SUBSCRIPTION_PAUSED NON_RENEWING_PURCHASE TEST""".split())


class Probe:
    def __init__(self, path, app_id, authorization, signing, evidence_key, *,
                 fail_initial_for=None, play_app_id=None):
        if play_app_id is not None and (not play_app_id.strip() or play_app_id == app_id
                                        or fail_initial_for is not None):
            raise ValueError("Expected distinct apps and disabled fault injection")
        secrets = [authorization, signing, evidence_key]
        if (not app_id or len(set(secrets)) != 3 or
                any(len(s.strip()) < 32 or not s.isascii() for s in secrets)):
            raise ValueError("Missing app or independent probe credentials")
        self.app = app_id
        self.auth, self.key, self.salt = [s.encode() for s in secrets]
        self.fail_user = None
        if fail_initial_for is not None:
            if not re.fullmatch(
                    r"probe-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}-[ABC]",
                    fail_initial_for):
                raise ValueError("Expected a single synthetic probe identity")
            self.fail_user = self.tag(fail_initial_for)
        self.path = path
        self.play_app = play_app_id
        self.play_path = Path(path).with_name("sandbox-play.sqlite3")
        if play_app_id and (self.play_path.resolve() == Path(path).resolve()
                            or self.play_path.is_symlink()):
            raise ValueError("Separate evidence databases required")
        self.arrivals = deque()
        self.lock = threading.Lock()
        self.initialize(path, app_id)
        if play_app_id:
            self.initialize(self.play_path, play_app_id)

    def initialize(self, path, app_id):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS observations "
                       "(id TEXT PRIMARY KEY, received INTEGER, facts TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS identity (tag TEXT PRIMARY KEY)")
            tag = self.tag(app_id)
            if db.execute("SELECT tag FROM identity").fetchone() not in (None, (tag,)):
                raise ValueError("Wrong evidence key or app for this file")
            db.execute("INSERT OR IGNORE INTO identity VALUES (?)", (tag,))
            db.execute("CREATE TABLE IF NOT EXISTS deliveries (event_id TEXT NOT NULL, "
                       "received_ms INTEGER NOT NULL, signed_s INTEGER, envelope TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS delivery_event ON deliveries(event_id)")
            if self.fail_user and app_id == self.app:
                db.execute("CREATE TABLE IF NOT EXISTS initial_failure "
                           "(user_tag TEXT PRIMARY KEY, event_id TEXT NOT NULL)")
            # A legacy observation proves one delivery, but not its signing time.
            db.execute("INSERT INTO deliveries(event_id, received_ms) "
                       "SELECT id, received * 1000 FROM observations o WHERE NOT EXISTS "
                       "(SELECT 1 FROM deliveries d WHERE d.event_id=o.id)")

    def admit(self):
        # Single local worker. Do not trust forwarded addresses or allocate per-IP state.
        with self.lock:
            now = time.monotonic()
            while self.arrivals and self.arrivals[0] <= now - 60:
                self.arrivals.popleft()
            if len(self.arrivals) >= REQUESTS_PER_MINUTE:
                return False
            self.arrivals.append(now)
            return True

    def tag(self, value):
        if isinstance(value, str) and value:
            return hmac.digest(self.salt, value.encode(), "sha256").hex()
        return None

    def record(self, raw, signature, received_ms):
        now = received_ms // 1000
        match = re.fullmatch(rb"t=([0-9]{1,12}),\s*v1=([a-fA-F0-9]{64})", signature)
        if not match or abs(now - int(match[1])) > 300:
            return 401
        expected = hmac.digest(self.key, match[1] + b"." + raw, "sha256")
        if not hmac.compare_digest(expected, bytes.fromhex(match[2].decode())):
            return 401
        try:
            event = json.loads(raw.decode("utf-8"))["event"]
            if not isinstance(event, dict) or not self.tag(event.get("id")):
                return 400
            kind = event["type"]
            if not isinstance(kind, str):
                return 400
            # No automatic acceptance of environment-less transfers or dashboard tests.
            if event.get("environment") != "SANDBOX":
                return 403
            if event.get("app_id") == self.app:
                store, path, plans = "APP_STORE", self.path, PLANS
            elif self.play_app and event.get("app_id") == self.play_app:
                store, path, plans = "PLAY_STORE", self.play_path, PLAY_PLANS
            else:
                return 403
            if event.get("store") != store and not (
                event.get("store") is None and kind in ("TEST", "TRANSFER")
            ):
                return 403
            facts = {"type": kind if kind in EVENTS else "OTHER", "store": event.get("store")}
            for field in ("transaction_id", "original_transaction_id", "app_user_id",
                          "original_app_user_id"):
                facts[field] = self.tag(event.get(field))
            for field in ("aliases", "transferred_from", "transferred_to"):
                facts[field] = [self.tag(v) for v in event.get(field) or [] if self.tag(v)]
            for field in ("product_id", "new_product_id"):
                value = event.get(field)
                facts[field] = plans.get(value)
                if store == "PLAY_STORE" and value is not None:
                    facts[field + "_mapped"] = value in plans
                    if value in plans:
                        facts[field + "_base_plan"] = "monthly"
            facts["entitlements"] = [v for v in event.get("entitlement_ids") or []
                                     if v in PLANS.values()]
            for field in ("event_timestamp_ms", "purchased_at_ms", "expiration_at_ms",
                          "grace_period_expiration_at_ms", "auto_resume_at_ms", "renewal_number"):
                if type(event.get(field)) is int:
                    facts[field] = event[field]
            for field in ("is_family_share", "is_trial_conversion"):
                if type(event.get(field)) is bool:
                    facts[field] = event[field]
            for field in ("cancel_reason", "expiration_reason"):
                if event.get(field) in ("BILLING_ERROR", "CUSTOMER_SUPPORT", "UNSUBSCRIBE",
                                         "DEVELOPER_INITIATED", "PRICE_INCREASE", "UNKNOWN"):
                    facts[field] = event[field]
            event_id = self.tag(event["id"])
        except (KeyError, ValueError, TypeError, RecursionError):
            return 400
        envelope = self.tag("delivery:" + expected.hex())
        with closing(sqlite3.connect(path)) as db, db:
            fresh = db.execute(
                "INSERT INTO observations VALUES (?,?,?) ON CONFLICT(id) DO NOTHING",
                (event_id, now, json.dumps(facts))).rowcount == 1
            db.execute("INSERT INTO deliveries VALUES (?,?,?,?)",
                       (event_id, received_ms, int(match[1]), envelope))
            fail = False
            if (fresh and self.fail_user and kind == "INITIAL_PURCHASE"
                    and facts["app_user_id"] == self.fail_user
                    and facts["product_id"] == "plus_personal"):
                # One durable claim per synthetic user, even across simultaneous events.
                fail = db.execute(
                    "INSERT INTO initial_failure VALUES (?,?) ON CONFLICT(user_tag) DO NOTHING",
                    (self.fail_user, event_id)).rowcount == 1
        # Only acknowledge the experiment after committing all three writes.
        return 503 if fail else 200

    async def read_body(self, receive):
        raw = bytearray()
        while True:
            chunk = await receive()
            if chunk["type"] == "http.disconnect":
                return None
            if len(raw) + len(chunk["body"]) > LIMIT:
                raise OverflowError
            raw.extend(chunk["body"])
            if not chunk.get("more_body"):
                return bytes(raw)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            raise RuntimeError("HTTP only")
        status = 404
        if not self.admit():
            status = 429
        elif (scope["path"] == "/sandbox" and scope["method"] == "POST"
              and not scope.get("query_string")):
            auth = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
            sig = [v for k, v in scope["headers"] if k.lower() == SIGNATURE]
            status = 401
            if len(auth) == len(sig) == 1 and hmac.compare_digest(auth[0], self.auth):
                try:
                    raw = await asyncio.wait_for(self.read_body(receive), READ_SECONDS)
                    if raw is None:
                        return
                    status = await asyncio.to_thread(
                        self.record, raw, sig[0], time.time_ns() // 1_000_000)
                except asyncio.TimeoutError:
                    status = 408
                except OverflowError:
                    status = 413
                except sqlite3.Error:
                    status = 503
        headers = [(b"connection", b"close")]
        if status == 429:
            headers.append((b"retry-after", b"60"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b""})


def create():
    folder = Path(os.environ["PROBE_PRIVATE_DIR"]).resolve(strict=True)
    if folder.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Use private storage outside checkout")
    os.umask(0o077)
    return Probe(folder / "sandbox.sqlite3", os.environ["PROBE_RC_APP_ID"],
                 os.environ["PROBE_AUTHORIZATION"], os.environ["PROBE_HMAC"],
                 os.environ["PROBE_EVIDENCE_KEY"],
                 fail_initial_for=os.environ.get("PROBE_FAIL_INITIAL_FOR"),
                 play_app_id=os.environ.get("PROBE_PLAY_APP_ID"))


if __name__ == "__main__":
    import logging
    import uvicorn

    logging.disable(logging.CRITICAL)
    uvicorn.run(create(), host="127.0.0.1", port=8765, interface="asgi3",
                lifespan="off", ws="none", proxy_headers=False, access_log=False,
                log_config=None, limit_concurrency=16, timeout_keep_alive=3)
