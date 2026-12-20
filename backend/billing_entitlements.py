"""Point-in-time decision for internal callers. No provider or pool access."""
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from psycopg.pq import TransactionStatus

from deletion_gate import IdentityUnavailable, lock_identity


@dataclass(frozen=True)
class Uncertainty:
    """Trusted local observation only. Never construct from a client assertion."""
    environment: str
    auth_id: UUID
    reason: str
    until: datetime


@dataclass(frozen=True)
class Grant:
    subscription_id: UUID
    version: int
    plan: str
    family_id: int | None
    period_id: UUID | None
    seat_number: int | None
    until: datetime
    grace: bool


@dataclass(frozen=True)
class Decision:
    as_of: datetime
    grants: tuple[Grant, ...]
    pending: bool
    hold_until: datetime | None

    @property
    def plus(self):
        return bool(self.grants)

    @property
    def plus_quota(self):
        return self.plus

    @property
    def suppress_ads(self):
        return self.plus or self.hold_until is not None

    @property
    def valid_until(self):
        return max((g.until for g in self.grants), default=None)


# First acquire the identity gate. This second statement gets a fresh snapshot
# even if deletion committed while we waited. No row lock upgrades here.
def _read_sql(clock):
    return f"""
WITH principal AS (
    SELECT u.id,u.family_id,l.environment,l.store_environment,{clock} AS t
    FROM public.users u CROSS JOIN public.billing_plus_limits l
    WHERE u.id=%s AND u.auth_user_id=%s AND l.environment=%s
      AND current_setting('transaction_isolation')=%s
      AND EXISTS (SELECT FROM auth.users a WHERE a.id=u.auth_user_id)
      AND NOT EXISTS (SELECT FROM public.account_deletion_jobs j WHERE j.auth_user_id=u.auth_user_id)
), scoped AS (
    SELECT s.id FROM principal p
    JOIN public.billing_accounts a ON a.environment=p.environment AND a.user_id=p.id
    JOIN public.billing_subscriptions s ON s.billing_account_id=a.id AND s.family_id IS NULL
         AND s.access_status IN ('active','grace','pending')
    UNION ALL
    SELECT s.id FROM principal p
    JOIN public.billing_subscriptions s ON s.environment=p.environment AND s.family_id=p.family_id
    WHERE s.ownership_status='bound' AND s.access_status IN ('active','grace')
), candidates AS (
    SELECT p.t,s.id,s.version,s.family_id,s.access_status,s.ownership_status,
           s.access_until,s.grace_until,s.last_verified_at,b.plan_code,
           r.id AS period_id,r.ends_at,x.seat_number,s.product_id
    FROM principal p
    JOIN scoped k ON true
    JOIN public.billing_subscriptions s ON s.id=k.id
         AND s.environment=p.environment AND s.store_environment=p.store_environment
    JOIN public.billing_accounts a ON a.id=s.billing_account_id AND a.status IN ('active','detached')
    JOIN public.billing_products b ON b.id=s.product_id
    LEFT JOIN public.billing_periods r ON s.family_id IS NOT NULL AND r.subscription_id=s.id AND r.status='open'
         AND r.starts_at<=p.t AND r.ends_at>p.t
    LEFT JOIN public.billing_seats x ON x.period_id=r.id AND x.user_id=p.id
    WHERE b.capacity=1 AND s.family_id IS NULL AND a.user_id=p.id
       OR b.capacity>1 AND s.family_id=p.family_id AND x.status='assigned'
          AND x.allocated_at<=p.t AND x.seat_number<=least(b.capacity,r.capacity)
)
, evidence AS (
SELECT p.t,c.id,c.version,c.plan_code,c.family_id,c.period_id,c.seat_number,
       least(CASE WHEN c.access_status='grace' THEN c.grace_until ELSE c.access_until END,
             c.ends_at) AS valid_until,c.access_status,c.ownership_status,c.last_verified_at,
       EXISTS (SELECT FROM public.billing_transactions h WHERE h.subscription_id=c.id
               AND h.product_id=c.product_id AND h.transaction_status='verified'
               AND h.purchased_at<=p.t AND h.verified_at<=p.t AND h.expires_at=c.access_until
               AND h.revoked_at IS NULL) AS backed
FROM principal p LEFT JOIN candidates c ON true
)
SELECT t,id,version,plan_code,family_id,period_id,seat_number,valid_until,access_status,
       ownership_status='bound' AND access_status IN ('active','grace')
       AND last_verified_at<=t AND t<valid_until AND backed AS eligible
FROM evidence ORDER BY id
"""


_READ = _read_sql("statement_timestamp()")

# Evaluate both ends of a chat in one snapshot. A writer advances the epoch
# across intervening changes. Clock-only expiry needs the creation-time check.
_AD_NOW = """
WITH current_grants AS (""" + _READ + """),
boundary AS (
 SELECT max(t) AS t,bool_or(eligible) AS entitled
 FROM current_grants HAVING count(*)>0
)
SELECT coalesce(a.ad_epoch,0), b.entitled IS TRUE OR a.ad_hold_until>b.t IS TRUE
FROM boundary b LEFT JOIN public.ad_user_state a ON a.environment=%s AND a.user_id=%s
"""
_AD_STAMP = _AD_NOW + """
JOIN public.chat_requests r ON r.id=%s AND r.user_id=%s
WHERE r.created_at>=coalesce(a.ad_epoch_at,'-infinity')
  AND r.created_at>=coalesce(a.ad_hold_until,'-infinity')
  AND NOT EXISTS (
      SELECT FROM (""" + _read_sql("r.created_at") + """) initial_grants WHERE eligible)
"""


def ad_boundary(conn, environment, user_id, auth_id, request_id=None):
    """Requires the caller's identity gate. Missing evidence of identity fails closed."""
    scope = (user_id, auth_id, environment, 'read committed')
    params = scope + (environment, user_id)
    sql = _AD_NOW
    if request_id is not None:
        sql = _AD_STAMP
        params += (request_id, user_id) + scope
    row = conn.execute(sql, params).fetchone()
    if not row:
        if request_id is None:
            raise IdentityUnavailable()
        return None
    return None if row[1] else row[0]


# Embed the same decision in the final reservation statement. No entitlement
# crosses a statement boundary. The caller already holds the identity fence.
QUOTA_SQL = """
WITH resolved AS (""" + _READ + """),
effective AS (
    SELECT max(valid_until) FILTER (WHERE eligible) AS until_at, max(t) AS measured
    FROM resolved HAVING count(*)>0
)
SELECT l.daily_messages,l.monthly_messages,CASE WHEN l.enabled THEN e.until_at END AS until_at,
       e.measured AT TIME ZONE 'UTC' AS measured
FROM effective e JOIN public.billing_plus_limits l ON l.environment=%s
"""


def quota_params(user_id, auth_id, environment, *, display=False):
    return (user_id, auth_id, environment,
            'repeatable read' if display else 'read committed', environment)


def fence_quota_sources(conn, user_id, auth_id, environment):
    """Serialize with ledger writes before the fresh INSERT snapshot.

    Fail closed on contention instead of waiting under the global budget lock.
    Membership changes lock users. Ledger and family commands lock the source
    before writing receipts, periods or seats.
    """
    rows = conn.execute("""
        WITH member AS MATERIALIZED (
            SELECT id,family_id FROM public.users WHERE id=%s AND auth_user_id=%s
            FOR SHARE NOWAIT
        ), sources AS (
            SELECT s.id FROM member m JOIN public.billing_accounts a
              ON a.environment=%s AND a.user_id=m.id
            JOIN public.billing_subscriptions s ON s.billing_account_id=a.id
              AND s.family_id IS NULL AND s.access_status IN ('active','grace')
            UNION ALL
            SELECT s.id FROM member m JOIN public.billing_subscriptions s
              ON s.environment=%s AND s.family_id=m.family_id
              AND s.ownership_status='bound' AND s.access_status IN ('active','grace')
        ), locked AS (
            SELECT s.id FROM sources k JOIN public.billing_subscriptions s ON s.id=k.id
            JOIN public.billing_accounts a ON a.id=s.billing_account_id
            ORDER BY s.id FOR SHARE OF a,s NOWAIT
        )
        SELECT (SELECT count(*) FROM locked) FROM member
    """, (user_id, auth_id, environment, environment)).fetchone()
    if not rows:
        raise IdentityUnavailable()


def resolve(conn, environment, user_id, auth_id, *, uncertainty=None):
    """Call before downstream locks in a short caller-owned transaction."""
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("explicit transaction required")
    if environment not in ('development', 'production'):
        raise ValueError("invalid deployment")
    auth_id = UUID(str(auth_id))
    if uncertainty is not None and (
        uncertainty.environment != environment or uncertainty.auth_id != auth_id
        or uncertainty.reason not in ('temporary', 'provider_unavailable', 'reconciling')
        or uncertainty.until.utcoffset() is None
    ):
        raise ValueError("invalid uncertainty scope")
    lock_identity(conn, auth_id)
    rows = conn.execute(_READ, (user_id, auth_id, environment, 'read committed')).fetchall()
    if not rows:
        raise IdentityUnavailable()
    now = rows[0][0]
    pending = False
    grants = []
    for _, sid, version, plan, family, period, seat, end, status, eligible in rows:
        if status == 'pending':
            pending = True
        if eligible:
            grants.append(Grant(sid, version, plan, family, period, seat, end, status == 'grace'))
    hold = uncertainty.until if uncertainty and now < uncertainty.until else None
    return Decision(now, tuple(grants), pending, hold)
