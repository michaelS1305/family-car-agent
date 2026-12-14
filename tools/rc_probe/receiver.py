"""Standalone sandbox ASGI probe. Never import the FCA application."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time

SIGNATURE = b"x-revenuecat-webhook-signature"
LIMIT = 256 * 1024
PLANS = {f"fca_dev_plus_{name}_monthly": f"plus_{name}"
         for name in ("personal", "family_s", "family_m")}
EVENTS = set("""INITIAL_PURCHASE RENEWAL CANCELLATION UNCANCELLATION EXPIRATION
PRODUCT_CHANGE BILLING_ISSUE TRANSFER TEMPORARY_ENTITLEMENT_GRANT REFUND_REVERSED
SUBSCRIPTION_EXTENDED NON_RENEWING_PURCHASE TEST""".split())


class Probe:
    def __init__(self, path, app_id, authorization, signing, evidence_key):
        secrets = [authorization, signing, evidence_key]
        if (not app_id or len(set(secrets)) != 3 or
                any(len(s.strip()) < 32 or not s.isascii() for s in secrets)):
            raise ValueError("Missing app or independent probe credentials")
        self.app = app_id
        self.auth, self.key, self.salt = [s.encode() for s in secrets]
        self.path = path
        from contextlib import closing
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS observations "
                       "(id TEXT PRIMARY KEY, received INTEGER, facts TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS identity (tag TEXT PRIMARY KEY)")
            tag = self.tag(app_id)
            if db.execute("SELECT tag FROM identity").fetchone() not in (None, (tag,)):
                raise ValueError("Wrong evidence key or app for this file")
            db.execute("INSERT OR IGNORE INTO identity VALUES (?)", (tag,))

    def tag(self, value):
        if isinstance(value, str) and value:
            return hmac.digest(self.salt, value.encode(), "sha256").hex()
        return None

    def record(self, raw, signature, now):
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
            if event.get("app_id") != self.app or event.get("environment") != "SANDBOX":
                return 403
            if event.get("store") != "APP_STORE" and kind not in ("TEST", "TRANSFER"):
                return 403
            facts = {"type": kind if kind in EVENTS else "OTHER"}
            for field in ("transaction_id", "original_transaction_id", "app_user_id",
                          "original_app_user_id"):
                facts[field] = self.tag(event.get(field))
            for field in ("aliases", "transferred_from", "transferred_to"):
                facts[field] = [self.tag(v) for v in event.get(field) or [] if self.tag(v)]
            for field in ("product_id", "new_product_id"):
                facts[field] = PLANS.get(event.get(field))
            facts["entitlements"] = [v for v in event.get("entitlement_ids") or []
                                     if v in PLANS.values()]
            for field in ("event_timestamp_ms", "purchased_at_ms", "expiration_at_ms",
                          "grace_period_expiration_at_ms", "renewal_number"):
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
        from contextlib import closing
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO observations VALUES (?,?,?) ON CONFLICT(id) DO NOTHING",
                       (event_id, now, json.dumps(facts)))
        return 200

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            raise RuntimeError("HTTP only")
        status = 404
        if scope["path"] == "/sandbox" and scope["method"] == "POST":
            auth = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
            sig = [v for k, v in scope["headers"] if k.lower() == SIGNATURE]
            status = 401
            if len(auth) == len(sig) == 1 and hmac.compare_digest(auth[0], self.auth):
                raw = bytearray()
                while True:
                    chunk = await receive()
                    if chunk["type"] == "http.disconnect":
                        return
                    if len(raw) + len(chunk["body"]) > LIMIT:
                        status = 413
                        break
                    raw.extend(chunk["body"])
                    if not chunk.get("more_body"):
                        import asyncio
                        try:
                            status = await asyncio.to_thread(
                                self.record, bytes(raw), sig[0], int(time.time()))
                        except sqlite3.Error:
                            status = 503
                        break
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})


def create():
    folder = Path(os.environ["PROBE_PRIVATE_DIR"]).resolve(strict=True)
    if folder.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Use private storage outside checkout")
    os.umask(0o077)
    return Probe(folder / "sandbox.sqlite3", os.environ["PROBE_RC_APP_ID"],
                 os.environ["PROBE_AUTHORIZATION"], os.environ["PROBE_HMAC"],
                 os.environ["PROBE_EVIDENCE_KEY"])
