"""Internal ledger. One command per caller-owned READ COMMITTED transaction.

Only trusted, normalized observations enter this module. No SDK/network calls.
Propagate conflicts out of the transaction. Recover on a fresh connection.
"""
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from psycopg.pq import TransactionStatus

import deletion_gate


class Conflict(Exception):
    """Stop processing and reconcile. Never reassign or silently merge."""


@dataclass(frozen=True)
class Source:
    store_environment: str
    store: str
    chain: str
    provider_user_id: UUID


@dataclass(frozen=True)
class Purchase:
    transaction: str
    product_id: UUID
    purchased_at: datetime
    expires_at: datetime | None
    verified_at: datetime
    original: str | None = None
    provider_transaction: str | None = None
    previous: UUID | None = None


@dataclass(frozen=True)
class Snapshot:
    product_id: UUID
    access: str
    renewal: str
    until: datetime | None
    verified_at: datetime | None
    grace_until: datetime | None = None
    scheduled_product: UUID | None = None
    effective_at: datetime | None = None


@dataclass(frozen=True)
class State:
    subscription_id: UUID
    version: int
    ownership: str
    family_id: int | None
    snapshot: Snapshot


def _times(*values):
    if any(v is not None and v.utcoffset() is None for v in values):
        raise ValueError("timezone required")


class Ledger:
    def __init__(self, conn, environment):
        if environment not in ('development', 'production'):
            raise ValueError("deployment required")
        self.conn = conn
        self.env = environment

    def _check(self):
        if (self.conn.info.transaction_status != TransactionStatus.INTRANS
                or self.conn.execute("SHOW transaction_isolation").fetchone()[0] != 'read committed'):
            raise RuntimeError("explicit transaction required")

    def identity(self, user_id, auth_id, *, create=False):
        """Authenticated FCA principal only. Same answer on either platform."""
        self._check()
        deletion_gate.require_auth(self.conn, auth_id)
        if not self.conn.execute(
            "SELECT id FROM users WHERE id=%s AND auth_user_id=%s FOR SHARE",
            (user_id, auth_id)
        ).fetchone():
            raise deletion_gate.IdentityUnavailable()
        if create:
            self.conn.execute("""
                INSERT INTO billing_accounts(environment,user_id) VALUES(%s,%s)
                ON CONFLICT(environment,user_id) DO NOTHING
            """, (self.env, user_id))
        row = self.conn.execute("""
            SELECT provider_user_id,status,provider FROM billing_accounts
            WHERE environment=%s AND user_id=%s FOR SHARE
        """, (self.env, user_id)).fetchone()
        if row and row[1:] != ('active', 'revenuecat'):
            raise Conflict()
        return row[0] if row else None

    def sources(self, user_id, auth_id):
        provider_id = self.identity(user_id, auth_id)
        if not provider_id:
            return []
        rows = self.conn.execute("""
            SELECT s.store_environment,s.store,s.chain_reference FROM billing_subscriptions s
            JOIN billing_accounts a ON a.id=s.billing_account_id AND a.environment=s.environment
            WHERE a.environment=%s AND a.provider_user_id=%s AND a.user_id=%s
            ORDER BY s.id
        """, (self.env, provider_id, user_id)).fetchall()
        return [Source(*row, provider_id) for row in rows]

    def _source(self, key, *, write=False, initial_product=None):
        self._check()
        if (key.store_environment != ('sandbox' if self.env == 'development' else 'production')
                or key.store not in ('app_store', 'play_store') or not key.chain.strip()):
            raise Conflict()
        # No user lock after this point. Detached payers can only receive
        # evidence for an already established chain, never a new association.
        account = self.conn.execute("""
            SELECT id,status FROM billing_accounts
            WHERE environment=%s AND provider='revenuecat' AND provider_user_id=%s
            FOR SHARE
        """, (self.env, key.provider_user_id)).fetchone()
        if not account or account[1] == 'review':
            raise Conflict()
        args = (self.env, key.store_environment, key.store, key.chain)
        if initial_product and account[1] == 'active':
            self.conn.execute("""
                INSERT INTO billing_subscriptions
                (environment,store_environment,store,chain_reference,billing_account_id,product_id)
                VALUES (%s,%s,%s,%s,%s,%s)
                ON CONFLICT(environment,store_environment,store,chain_reference) DO NOTHING
            """, (*args, account[0], initial_product))
        row = self.conn.execute("""
            SELECT id,billing_account_id FROM billing_subscriptions
            WHERE environment=%s AND store_environment=%s AND store=%s AND chain_reference=%s
        """ + (" FOR UPDATE" if write else " FOR SHARE"), args).fetchone()
        if not row:
            if write:
                raise Conflict()
            return None
        if row[1] != account[0]:
            raise Conflict()
        return row[0]

    def _receipt(self, key, purchase, sid):
        row = self.conn.execute("""
            SELECT id,subscription_id,product_id,purchased_at,original_transaction_id,
                   provider_transaction_id,previous_transaction_id,expires_at,transaction_status
            FROM billing_transactions
            WHERE environment=%s AND store_environment=%s AND store=%s AND store_transaction_id=%s
        """, (self.env, key.store_environment, key.store, purchase.transaction)).fetchone()
        if not row:
            return None
        if row[1:7] != (sid, purchase.product_id, purchase.purchased_at, purchase.original,
                        purchase.provider_transaction, purchase.previous):
            raise Conflict()
        if row[8] == 'verified' and row[7] != purchase.expires_at:
            raise Conflict()
        return row[0]

    def recover_purchase(self, key, purchase):
        """Read after ambiguous commit. Absence alone never authorizes checkout."""
        sid = self._source(key)
        return self._receipt(key, purchase, sid)

    def record(self, key, purchase):
        _times(purchase.purchased_at, purchase.expires_at, purchase.verified_at)
        if purchase.verified_at < purchase.purchased_at:
            raise Conflict()
        sid = self._source(key, write=True, initial_product=purchase.product_id)
        existing = self._receipt(key, purchase, sid)
        if existing:
            return existing
        if purchase.previous and not self.conn.execute("""
            SELECT 1 FROM billing_transactions WHERE subscription_id=%s AND id=%s
            AND purchased_at<=%s
        """, (sid, purchase.previous, purchase.purchased_at)).fetchone():
            raise Conflict()
        tx = self.conn.execute("""
            INSERT INTO billing_transactions
            (subscription_id,environment,store_environment,store,store_transaction_id,
             original_transaction_id,provider_transaction_id,previous_transaction_id,
             product_id,purchased_at,expires_at,verified_at,transaction_status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'verified')
            ON CONFLICT DO NOTHING RETURNING id
        """, (sid, self.env, key.store_environment, key.store, purchase.transaction,
              purchase.original, purchase.provider_transaction, purchase.previous,
              purchase.product_id, purchase.purchased_at, purchase.expires_at,
              purchase.verified_at)).fetchone()
        if not tx:
            raise Conflict()
        self.conn.execute("""
            UPDATE billing_subscriptions SET version=version+1,updated_at=clock_timestamp()
            WHERE id=%s
        """, (sid,))
        return tx[0]

    def terminate_transaction(self, key, transaction, expected_version, status, at, verified_at):
        """Record final evidence independently of any other paid period."""
        if status not in ('revoked', 'refunded', 'replaced') or not at or not verified_at or at > verified_at:
            raise Conflict()
        _times(at, verified_at)
        sid = self._source(key, write=True)
        row = self.conn.execute("""
            SELECT id,transaction_status,revoked_at,verified_at FROM billing_transactions
            WHERE subscription_id=%s AND store_transaction_id=%s
        """, (sid, transaction)).fetchone()
        if not row:
            raise Conflict()
        if row[1:3] == (status, at):
            return row[0]
        if (row[1] != 'verified' or verified_at < row[3]
                or self._state(sid).version != expected_version):
            raise Conflict()
        self.conn.execute("""
            UPDATE billing_transactions SET transaction_status=%s,revoked_at=%s,verified_at=%s
            WHERE id=%s
        """, (status, at, verified_at, row[0]))
        self.conn.execute("""
            UPDATE billing_subscriptions SET version=version+1,updated_at=clock_timestamp()
            WHERE id=%s
        """, (sid,))
        return row[0]

    def history(self, key):
        sid = self._source(key)
        return self.conn.execute("""
            SELECT id,store_transaction_id,product_id,purchased_at,expires_at,
                   transaction_status,revoked_at,previous_transaction_id
            FROM billing_transactions WHERE subscription_id=%s ORDER BY purchased_at,id
        """, (sid,)).fetchall()

    def _state(self, sid):
        row = self.conn.execute("""
            SELECT id,version,ownership_status,family_id,product_id,access_status,
                   renewal_status,access_until,last_verified_at,grace_until,
                   scheduled_product_id,scheduled_effective_at
            FROM billing_subscriptions WHERE id=%s
        """, (sid,)).fetchone()
        return State(*row[:4], Snapshot(*row[4:]))

    def state(self, key):
        sid = self._source(key)
        return self._state(sid) if sid else None

    def apply(self, key, expected_version, snapshot, *, to_personal=False):
        """Verified authoritative snapshot only. Never project raw event order."""
        _times(snapshot.until, snapshot.verified_at, snapshot.grace_until, snapshot.effective_at)
        sid = self._source(key, write=True)
        current = self._state(sid)
        duplicate = current.snapshot == snapshot
        previous = current.snapshot.verified_at
        if not snapshot.verified_at or (not duplicate and (
                current.version != expected_version or previous and snapshot.verified_at <= previous)):
            raise Conflict()
        if not self.conn.execute("""
            SELECT 1 FROM billing_transactions WHERE subscription_id=%s AND product_id=%s
              AND (%s NOT IN ('active','grace') OR
                   (transaction_status='verified' AND revoked_at IS NULL AND expires_at=%s AND verified_at<=%s))
        """, (sid, snapshot.product_id, snapshot.access, snapshot.until,
              snapshot.verified_at)).fetchone():
            raise Conflict()
        if duplicate:
            return current
        self.conn.execute("""
            UPDATE billing_subscriptions SET family_id=CASE WHEN %s THEN NULL ELSE family_id END,
              product_id=%s,access_status=%s,
              renewal_status=%s,access_until=%s,last_verified_at=%s,grace_until=%s,
              scheduled_product_id=%s,scheduled_effective_at=%s,
              version=version+1,updated_at=clock_timestamp() WHERE id=%s
        """, (to_personal, snapshot.product_id, snapshot.access, snapshot.renewal, snapshot.until,
              snapshot.verified_at, snapshot.grace_until, snapshot.scheduled_product,
              snapshot.effective_at, sid))
        return self._state(sid)
