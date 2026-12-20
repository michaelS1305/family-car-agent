"""One bounded maintenance unit. No provider I/O inside a pool scope."""
import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import logging
import os
from uuid import UUID, uuid4

from psycopg import errors

from billing_entitlements import Uncertainty
from billing_family import FamilyBilling
from billing_ledger import Conflict, Ledger, Snapshot, Source
from deletion_gate import IdentityUnavailable
from environment import resolve_environment
import revenuecat_adapter as rc


class Lost(Exception):
    """Another processor owns the only right to finish this work."""


class Changed(Exception):
    """Retry from fresh evidence."""


@dataclass
class Work:
    env: str
    token: UUID
    event: UUID | None
    kind: str
    facts: dict
    at: datetime
    attempt: int
    key: Source
    sid: UUID | None
    version: int | None
    account: tuple
    client: rc.RevenueCat | None = None
    owner: rc.Account | None = None
    intent: tuple | None = None


_CLAIM = """
UPDATE billing_events SET processing_status='leased',lease_token=%s,
 lease_until=clock_timestamp()+interval '30 seconds',attempt_count=attempt_count+1
WHERE id=coalesce(
 (SELECT id FROM billing_events WHERE environment=%s AND processing_status='leased'
  AND lease_until<=now() ORDER BY lease_until LIMIT 1 FOR UPDATE SKIP LOCKED),
 (SELECT id FROM billing_events WHERE environment=%s AND processing_status IN ('pending','retry')
  AND next_attempt_at<=now() ORDER BY next_attempt_at,id LIMIT 1 FOR UPDATE SKIP LOCKED))
RETURNING id,event_type,facts,event_at,attempt_count,store_environment,store
"""
_DUE = """
UPDATE billing_subscriptions SET lease_token=%s,lease_until=now()+interval '30 seconds',
 next_reconcile_at=now()+interval '30 seconds'
WHERE id=(SELECT id FROM billing_subscriptions WHERE environment=%s AND next_reconcile_at<=now()
 AND (lease_until IS NULL OR lease_until<=now()) ORDER BY next_reconcile_at
 LIMIT 1 FOR UPDATE SKIP LOCKED)
RETURNING id,store_environment,store,chain_reference,billing_account_id,version
"""


def _recover_intent(c, env, token):
    # Before a first receipt there is no source to lease. The existing open
    # operation index, revision and last modification fence a bounded attempt.
    row = c.execute("""UPDATE billing_operations SET status='verifying',
        version=version+1,updated_at=clock_timestamp()
        WHERE id=(SELECT id FROM billing_operations WHERE environment=%s
          AND operation_type='purchase' AND status IN ('store_pending','verifying')
          AND subscription_id IS NULL AND provider_reference IS NULL
          AND updated_at<=now()-interval '5 minutes'
          ORDER BY updated_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,version,initiator_user_id,family_id,target_product_id,created_at,
                  billing_account_id,store_environment,store""",(env,)).fetchone()
    if not row:
        return
    aid,mode,store = row[6:]
    payer = c.execute("SELECT provider_user_id FROM billing_accounts WHERE id=%s",(aid,)).fetchone()[0]
    account = _account(c,env,payer)
    w = Work(env,token,None,'DISCOVER',{},row[5],row[1],Source(mode,store,'',payer),
             None,None,account,intent=row[:6])
    if (not account or account[3]!='active' or not row[2] or account[1]!=row[2]
            or row[1]>9 or mode!=('sandbox' if env=='development' else 'production')):
        return _reject(c,w)
    return _reader(c,w)


def _check(ok):
    if not ok:
        raise Conflict()


def _account(c, env, payer, *, lock=False):
    return c.execute("""SELECT a.id,a.user_id,u.auth_user_id,a.status,a.version
        FROM billing_accounts a LEFT JOIN users u ON u.id=a.user_id
        WHERE a.environment=%s AND a.provider_user_id=%s AND a.provider='revenuecat'"""
        + (" FOR SHARE OF a" if lock else ""), (env, payer)).fetchone()


def _intent(c, account_id, key, tx, lock=False, *, initial=False):
    # Only a persisted store operation for this very receipt can authorize first binding.
    rows = c.execute("""SELECT id,version,initiator_user_id,family_id,target_product_id,created_at
        FROM billing_operations WHERE billing_account_id=%s AND store=%s
        AND operation_type='purchase' AND (status IN ('store_pending','verifying')
          OR (status='review_required' AND review_reason='missing_receipt' AND %s))
        AND store_environment=%s AND (provider_reference=%s OR (%s AND provider_reference IS NULL))
        AND subscription_id IS NULL
        LIMIT 2""" + (" FOR UPDATE" if lock else ""),
        (account_id, key.store, initial, key.store_environment, tx, initial)).fetchall()
    return rows[0] if len(rows)==1 else None


def _time(ms):
    _check(type(ms) is int)
    return datetime.fromtimestamp(ms/1000, timezone.utc)


def _prepare(c, env, scheduled):
    token = uuid4()
    if scheduled:
        row = c.execute(_DUE, (token, env)).fetchone()
        if not row:
            return _recover_intent(c,env,token)
        sid, mode, store, root, aid, version = row
        payer = c.execute("SELECT provider_user_id FROM billing_accounts WHERE id=%s", (aid,)).fetchone()[0]
        event, kind, facts, at, attempt = None, 'RECONCILE', {}, None, 1
    else:
        row = c.execute(_CLAIM, (token, env, env)).fetchone()
        if not row:
            return
        event, kind, facts, at, attempt, mode, store = row
        try:
            payer = UUID(facts['identity_ref'])
        except (KeyError, ValueError, TypeError, AttributeError):
            payer = None
        root = facts.get('original_ref')
        sub = c.execute("""SELECT id,billing_account_id,version FROM billing_subscriptions
            WHERE environment=%s AND store_environment=%s AND store=%s AND chain_reference=%s""",
            (env, mode, store, root)).fetchone() if root else None
        sid, aid, version = sub or (None, None, None)
    a = _account(c, env, payer)
    key = Source(mode, store, root or '', payer)
    work = Work(env, token, event, kind, facts, at, attempt, key, sid, version, a)
    if (not a or a[3] == 'review' or (aid and a[0] != aid)
            or (event and (not at or not facts.get('plan') or
                not facts.get('period_end' if kind=='TEMPORARY_ENTITLEMENT_GRANT' else 'transaction_ref')))
            or mode != ('sandbox' if env == 'development' else 'production')):
        return _reject(c, work)
    if kind == 'TEMPORARY_ENTITLEMENT_GRANT':
        return work
    if not sid:
        if not root or a[3] != 'active':
            return _reject(c, work)
        work.intent = _intent(c, a[0], key, facts.get('transaction_ref'), initial=kind=='INITIAL_PURCHASE')
        if not work.intent or work.intent[2] != a[1]:
            return _reject(c, work)
    elif event:
        # These decisions need no network but are repeated under the final fence.
        if _local(c, work):
            return work
    return _reader(c,work)


def _reader(c,work):
    ledger = Ledger(c, work.env)
    try:
        work.owner = rc.account(ledger, work.key.provider_user_id)
        work.client = rc.RevenueCat.from_catalog(ledger)
    except (Conflict, rc.Unavailable):
        return _reject(c, work)
    return work


def _reject(c, w):
    _finish(c, w, 'review', 'EVIDENCE')
    return 'review'


def _local(c, w):
    """Classify only facts backed by a receipt on this source."""
    row = c.execute("""SELECT t.transaction_status,t.purchased_at,t.expires_at,
        s.access_until,s.grace_until,s.access_status,s.product_id=t.product_id,
        EXISTS(SELECT FROM billing_transactions x WHERE x.subscription_id=t.subscription_id
               AND x.purchased_at>t.purchased_at),clock_timestamp(),p.store_product_id,p.base_plan_id
        FROM billing_transactions t JOIN billing_subscriptions s ON s.id=t.subscription_id
        JOIN billing_products p ON p.id=t.product_id
        WHERE s.id=%s AND t.store_transaction_id=%s""",
        (w.sid,w.facts.get('transaction_ref'))).fetchone()
    if not row:
        return
    status,start,end,until,grace,access,same,newer,now,sku,base = row
    if w.facts.get('plan') not in (sku, sku+':'+base if base else sku):
        return
    if status != 'verified' or newer:
        return 'ignore' if w.kind not in ('REFUND_REVERSED','CANCELLATION') else None
    if not same or end != until or not end:
        return
    if w.kind in ('INITIAL_PURCHASE','RENEWAL') and w.facts.get('period_start') and w.facts.get('period_end') and (
            _time(w.facts['period_end']) == end and _time(w.facts['period_start']) == start
            and access in ('active','expired','revoked','grace')):
        return 'ignore'
    if w.kind == 'EXPIRATION' and w.facts.get('period_end') and _time(w.facts['period_end']) == end:
        if (grace or end) <= now and access != 'revoked' and w.facts.get('reason') in (
                'UNSUBSCRIBE','BILLING_ERROR','PRICE_INCREASE','COMMITMENT_UNSUBSCRIBE'):
            return 'expire' if access != 'expired' else 'ignore'
    if w.kind == 'BILLING_ISSUE' and w.facts.get('grace_until') and access in ('active','grace'):
        limit = _time(w.facts['grace_until'])
        if limit > max(now,end,grace or end) and start <= w.at <= now:
            return 'grace'


def _finish(c, w, status, reason=None, delay=None):
    if w.kind=='DISCOVER':
        if status=='processed':
            # Completion already occurred inside this transaction.
            return
        if status=='retry':
            return  # claim revision/time persist through restart
        done=c.execute("""UPDATE billing_operations SET status='review_required',
            review_reason=%s,version=version+1,updated_at=clock_timestamp()
            WHERE id=%s AND version=%s AND status='verifying'""",
            ('missing_receipt' if reason=='MISSING' else 'evidence_conflict',*w.intent[:2]))
    elif w.event:
        done = c.execute("""UPDATE billing_events SET processing_status=%s,
            processed_at=CASE WHEN %s THEN clock_timestamp() END,
            next_attempt_at=clock_timestamp()+%s::interval,error_code=%s,
            lease_token=NULL,lease_until=NULL,billing_account_id=%s,subscription_id=%s
            WHERE id=%s AND lease_token=%s AND lease_until>clock_timestamp()""",
            (status,status=='processed',delay,reason,
             w.account[0] if w.account and status=='processed' else None,
             w.sid if status=='processed' else None,w.event,w.token))
    else:
        done = c.execute("""UPDATE billing_subscriptions SET lease_token=NULL,lease_until=NULL,
            next_reconcile_at=CASE WHEN %s THEN next_reconcile_at ELSE clock_timestamp()+%s::interval END
            WHERE id=%s AND lease_token=%s AND lease_until>clock_timestamp()""",
            (status=='processed',delay or timedelta(hours=1),w.sid,w.token))
    if not done.rowcount:
        raise Lost()
    if status=='review' and not w.event and w.sid:
        c.execute("""UPDATE billing_operations SET status='review_required',
            review_reason='evidence_conflict',version=version+1,updated_at=clock_timestamp()
            WHERE subscription_id=%s AND operation_type='restore' AND status='verifying'""",(w.sid,))


def _fence(c, w, family):
    if w.event and not c.execute("""SELECT id FROM billing_events WHERE id=%s
            AND lease_token=%s AND lease_until>clock_timestamp() FOR UPDATE""",
            (w.event,w.token)).fetchone():
        raise Lost()
    aid, uid, auth, _, _ = w.account
    family._lock((uid,auth) if uid else None)
    if _account(c, w.env, w.key.provider_user_id, lock=True) != w.account:
        raise Changed()
    if w.sid:
        s = family._state(w.key)
        if s.subscription_id != w.sid or s.version != w.version:
            raise Changed()
        if not w.event and not c.execute("""SELECT 1 FROM billing_subscriptions
                WHERE id=%s AND lease_token=%s AND lease_until>clock_timestamp()""",
                (w.sid,w.token)).fetchone():
            raise Lost()
        _check(s.ownership == 'bound')
        return s
    if w.intent:
        if family.ledger.state(w.key) or _intent(c,aid,w.key,w.facts['transaction_ref'],True,
                                                initial=w.kind in ('INITIAL_PURCHASE','DISCOVER')) != w.intent:
            raise Changed()
        if w.kind=='DISCOVER' and not c.execute("""SELECT 1 FROM billing_operations
                WHERE id=%s AND updated_at>clock_timestamp()-interval '30 seconds'""",
                (w.intent[0],)).fetchone():
            raise Lost()


def _transition(family, w, state, snap, tx=None, start=None):
    ledger = family.ledger
    if state.family_id:
        renewal = bool(tx and start >= state.snapshot.until and snap.access == 'active'
                       and snap.until != state.snapshot.until)
        operation = family.db.execute("""SELECT id FROM billing_operations
            WHERE subscription_id=%s AND operation_type='change' AND status IN ('store_pending','verifying')
            AND target_product_id=%s FOR UPDATE""",
            (w.sid,snap.scheduled_product or snap.product_id)).fetchone()
        return family.transition(w.key,state.version,snap,tx=tx,renewal=renewal,
                                 operation=operation[0] if operation else None)
    if not w.intent and family._capacity(w.key,snap.product_id)>1:
        # A store upgrade alone cannot choose the benefiting family.
        op = family.db.execute("""SELECT id,family_id FROM billing_operations
            WHERE subscription_id=%s AND status IN ('store_pending','verifying') AND operation_type='change'
            AND initiator_user_id=%s AND target_product_id=%s AND approved_at<=%s FOR UPDATE""",
            (w.sid,w.account[1],snap.product_id,start)).fetchone()
        _check(op and op[1] and tx and snap.access=='active' and w.account[1])
        family.db.execute("""UPDATE billing_subscriptions SET ownership_status='unassigned',
            version=version+1 WHERE id=%s""",(w.sid,))
        updated=ledger.apply(w.key,state.version+1,snap)
        return family.start(w.key,updated.version,(w.account[1],w.account[2]),op[1],tx,op[0])
    return ledger.apply(w.key,state.version,snap)


def _schedule(c, sid, snap, ref=None):
    boundary = snap.grace_until or snap.until
    if snap.access not in ('active','grace'):
        boundary = None
    c.execute("""UPDATE billing_subscriptions SET next_reconcile_at=least(%s::timestamptz,
        (SELECT updated_at+interval '5 minutes' FROM billing_operations
          WHERE subscription_id=%s AND operation_type='change'
          AND status IN ('store_pending','verifying') LIMIT 1)),
        provider_subscription_id=coalesce(provider_subscription_id,%s) WHERE id=%s""",
        (boundary,sid,ref,sid))


def _apply_observation(family, w, old, obs, now):
    c, ledger = family.db, family.ledger
    last = obs.purchases[-1]
    snap = obs.snapshot
    adjusted = dict(obs.adjusted_transactions)
    if w.event:
        matched = next((p for p in obs.purchases if p.transaction==w.facts['transaction_ref']),None)
        if not matched:
            raise Changed()
        _check(w.client.by_store.get((w.key.store,w.facts['plan'])) == matched.product_id)
    if old:
        _check(not c.execute("""SELECT 1 FROM billing_transactions WHERE subscription_id=%s
            AND purchased_at>=%s AND store_transaction_id<>%s""",
            (w.sid,last.purchased_at,last.transaction)).fetchone())
    current_terminal = False
    if snap is None and obs.pending_product and obs.status=='active' and obs.gives_access and (
            last.transaction not in adjusted and
            not obs.pending_payment and obs.period_end==last.expires_at and obs.renewal=='will_change_product'):
        snap = Snapshot(last.product_id,'active','scheduled_change',last.expires_at,
                        last.verified_at,scheduled_product=obs.pending_product,effective_at=last.expires_at)
    if snap is None and not obs.gives_access and obs.status=='expired' and obs.period_end and (
            obs.period_end<=now and adjusted.get(last.transaction)==obs.period_end):
        snap = Snapshot(last.product_id,'revoked','unknown',last.expires_at,last.verified_at)
    if snap is None:
        raise Changed()
    if w.intent:
        op, _, uid, fam, product, created = w.intent
        first = obs.purchases[0]
        _check(first.product_id == product == last.product_id and first.purchased_at >= created
               and first.transaction == w.facts['transaction_ref'] and not obs.historical_identity_differs
               and (snap.access=='active' or (fam is None and snap.access in ('expired','revoked'))))
    if w.facts.get('transaction_ref') == last.transaction and snap.access=='active':
        if (w.kind=='CANCELLATION' and (w.facts.get('reason')=='CUSTOMER_SUPPORT'
                                       or snap.renewal=='renewing')):
            raise Changed()
        if w.kind=='EXPIRATION' and w.facts.get('period_end') and _time(w.facts['period_end']) <= now:
            raise Changed()
        if old and old.snapshot.access=='grace' and old.snapshot.until==snap.until:
            raise Changed()
    _check(snap.access!='active' or snap.until>now)
    if old and old.snapshot.verified_at and snap.verified_at<=old.snapshot.verified_at:
        raise Changed()
    # Non-terminal shortened periods can also mean upgrade. Require explicit
    # corroboration for refunds, never infer them from dates alone.
    existing = {r[1]:r for r in ledger.history(w.key)} if old else {}
    _check(existing.keys() <= {p.transaction for p in obs.purchases})
    for p in obs.purchases:
        prior = existing.get(p.transaction)
        if prior:
            _check(prior[2:4]==(p.product_id,p.purchased_at))
            if prior[5]=='verified':
                _check(prior[4]==p.expires_at)
            elif p is last:
                current_terminal = True
            tx = prior[0]
        else:
            tx = ledger.record(w.key,p)
        if p.transaction in adjusted and adjusted[p.transaction] <= now and (not prior or prior[5]=='verified'):
            reason = w.facts.get('reason') if w.facts.get('transaction_ref')==p.transaction else None
            if reason=='CUSTOMER_SUPPORT' or (p is last and snap.access=='revoked'):
                _check(p is not last or not obs.gives_access)
                ledger.terminate_transaction(w.key,p.transaction,ledger.state(w.key).version,
                    'refunded' if reason=='CUSTOMER_SUPPORT' else 'revoked',adjusted[p.transaction],now)
    _check(not current_terminal or snap.access in ('expired','revoked'))
    state = ledger.state(w.key)
    if w.intent:
        w.sid = state.subscription_id
    if current_terminal:
        _check(state.snapshot.access=='revoked')
        snap = state.snapshot
    elif replace(snap,verified_at=state.snapshot.verified_at) != state.snapshot:
        _transition(family,w,state,snap,tx,last.purchased_at)
    if w.intent:
        # The signed initial event is only a candidate until full V2 history,
        # product, payer, purchase time and the locked intent have all matched.
        c.execute("""UPDATE billing_operations SET provider_reference=%s,
                     status='verifying',review_reason=NULL
                     WHERE id=%s AND provider_reference IS NULL""",(first.transaction,op))
        if fam is not None:
            family.start(w.key,ledger.state(w.key).version,(uid,w.account[2]),fam,tx,op)
        else:
            _check(family._capacity(w.key,snap.product_id)==1)
            c.execute("""UPDATE billing_subscriptions SET ownership_status='bound',version=version+1
                         WHERE id=%s""",(w.sid,))
            c.execute("""UPDATE billing_operations SET status='completed',
                         updated_at=clock_timestamp(),version=version+1 WHERE id=%s""",(op,))
    if not w.event and not w.intent:
        # Only after a complete scheduled read. A missing change is not proof
        # of cancellation. Retain the original intent for restricted review.
        c.execute("""UPDATE billing_operations SET status='review_required',
            review_reason='unconfirmed_change',version=version+1,updated_at=clock_timestamp()
            WHERE subscription_id=%s AND operation_type='change' AND status IN ('store_pending','verifying')
            AND updated_at<=clock_timestamp()-interval '5 minutes'""",(w.sid,))
        c.execute("""UPDATE billing_operations SET status='completed',version=version+1,
                     updated_at=clock_timestamp() WHERE subscription_id=%s
                     AND operation_type='restore' AND status='verifying'""",(w.sid,))
    _schedule(c,w.sid,snap,obs.subscription)


def _apply(c,w,obs):
    family = FamilyBilling(Ledger(c,w.env))
    state = _fence(c,w,family)
    now = family._now()
    if w.kind=='TEMPORARY_ENTITLEMENT_GRANT':
        if w.account[1] and os.getenv('FCA_BILLING_ADS_ENABLED')=='1':
            from chat_ads import record_hold
            until = min(w.at+timedelta(hours=24),_time(w.facts['period_end']))
            _check(w.at<=now)
            record_hold(c,w.account[1],Uncertainty(w.env,w.account[2],'temporary',until))
    elif obs:
        _apply_observation(family,w,state,obs,now)
    else:
        mode = _local(c,w)
        if mode in ('expire','grace'):
            snap = replace(state.snapshot,verified_at=now,access='expired' if mode=='expire' else 'grace',
                           grace_until=_time(w.facts['grace_until']) if mode=='grace' else None)
            _transition(family,w,state,snap)
            _schedule(c,w.sid,snap)
            if mode=='expire':
                # Confirm the boundary once even if the next renewal webhook was lost.
                c.execute("UPDATE billing_subscriptions SET next_reconcile_at=now() WHERE id=%s",(w.sid,))
        elif mode!='ignore':
            raise Changed()
    _finish(c,w,'processed')
    return 'processed'


def _transaction(pool, fn, *args):
    with pool.connection(timeout=1) as c, c.transaction():
        c.execute("SET LOCAL lock_timeout='1s'; SET LOCAL statement_timeout='4s'")
        return fn(c,*args)


async def process_one(pool, *, scheduled=False, transport=None):
    if transport is None and os.getenv('FCA_BILLING_PROCESSING_ENABLED') != '1':
        return
    env = resolve_environment()
    w = await asyncio.to_thread(_transaction,pool,_prepare,env,scheduled)
    if not isinstance(w,Work):
        return w
    delay = min(900, 5 * 2**min(w.attempt-1,8)) if w.event else 300
    try:
        observation = None
        if w.kind=='DISCOVER':
            rows = await w.client.read(w.owner,transport=transport,
                                       purchase=(w.key.store,w.intent[4],w.intent[5]))
            if not rows:
                raise Changed()
            observation, = rows
            w.key = observation.source
            w.facts['transaction_ref'] = observation.purchases[0].transaction
        elif w.client:
            pin = next((a for a in w.owner.anchors if a.source==w.key and a.subscription),None)
            new = (rc.Anchor(w.key,w.facts['transaction_ref']),) if w.intent else ()
            rows = await w.client.read(w.owner,verified_new=new,target=pin,transport=transport)
            observation = next((o for o in rows if o.source==w.key),None)
            if not observation:
                raise Changed()
        return await asyncio.to_thread(_transaction,pool,_apply,w,observation)
    except Lost:
        return 'lost'
    except rc.Unavailable as exc:
        retry = str(exc) in ('rate_limit','retry','timeout','transport','incomplete')
        delay = max(delay,exc.retry_after or 0)
    except (Changed, IdentityUnavailable, errors.LockNotAvailable, errors.SerializationFailure,
            errors.DeadlockDetected, errors.QueryCanceled):
        retry = True
    except (Conflict, errors.UniqueViolation, errors.CheckViolation):
        retry = False
    missing = w.kind=='DISCOVER' and retry
    # No retry deadline column exists on operations. Park long rate limits
    # rather than retrying earlier than the provider permits.
    if w.kind=='DISCOVER' and (w.attempt>=9 or delay>300):
        retry = False
    if w.event and w.attempt>=8:
        retry = False
    result = 'retry' if retry else 'review'
    try:
        await asyncio.to_thread(_transaction,pool,_finish,w,result,
                                'RECHECK' if retry else ('MISSING' if missing else 'EVIDENCE'),
                                timedelta(seconds=delay) if retry else None)
    except Lost:
        return 'lost'
    return result


_ready = False


def wake():
    global _ready
    _ready = True


class Maintenance:
    """Coalesce commit signals on the existing recovery tick. No separate timer."""
    def __init__(self, pool):
        self.pool = pool
        self.task = None
        self.sweep = False
        self.stopping = False

    def tick(self, sweep):
        global _ready
        self.sweep |= sweep
        if self.task and not self.task.done():
            return
        if _ready or self.sweep:
            _ready = False
            self.task = asyncio.create_task(self._pass(self.sweep))
            self.sweep = False

    async def _pass(self, sweep):
        try:
            if sweep and await process_one(self.pool, scheduled=True):
                self.sweep = True
        except Exception:
            logging.getLogger(__name__).warning('billing reconciliation deferred')
        try:
            for _ in range(4):
                if self.stopping or not await process_one(self.pool):
                    return
            wake()
        except Exception:
            logging.getLogger(__name__).warning('billing maintenance deferred')

    async def close(self):
        self.stopping = True
        if self.task:
            await self.task
