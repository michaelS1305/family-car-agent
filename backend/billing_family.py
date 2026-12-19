"""Internal family commands. One per caller-owned transaction, before ledger locks.

Never expose Source, trusted receipt inputs or internal operation IDs as authority.
Let exceptions escape the transaction. No store calls under these locks.
"""
from hashlib import sha256

from account_deletion import FAMILY_LOCK
from billing_ledger import Conflict
from deletion_gate import require_auth, IdentityUnavailable


class FamilyBilling:
    def __init__(self, ledger):
        self.ledger = ledger
        self.db = ledger.conn

    def _lock(self, actor=None):
        self.ledger._check()
        if actor:
            require_auth(self.db, actor[1])
        self.db.execute('SELECT pg_advisory_xact_lock(%s)', (FAMILY_LOCK,))
        if actor and not self.db.execute(
            'SELECT id FROM users WHERE id=%s AND auth_user_id=%s FOR SHARE', actor
        ).fetchone():
            raise IdentityUnavailable()

    def _payer(self, key, actor):
        # Identity has already been fenced by _lock. Do not reacquire a gate
        # after the family lock or create an account during an approval.
        if not self.db.execute("""SELECT 1 FROM billing_accounts WHERE environment=%s
                AND user_id=%s AND provider_user_id=%s AND status='active'
                AND provider='revenuecat' FOR SHARE""",
                (self.ledger.env,actor[0],key.provider_user_id)).fetchone():
            raise Conflict()

    def _manager(self, family):
        row = self.db.execute("""
            SELECT f.created_by_user_id FROM families f JOIN users u
            ON u.id=f.created_by_user_id AND u.family_id=f.id
            WHERE f.id=%s FOR SHARE OF f,u
        """, (family,)).fetchone()
        return row[0] if row else None

    def _members(self, family, ids):
        return {r[0] for r in self.db.execute("""
            SELECT id FROM users WHERE family_id=%s AND id=ANY(%s)
            ORDER BY id FOR SHARE
        """, (family, list(ids)))}

    def _capacity(self, key, product):
        row = self.db.execute("""
            SELECT capacity FROM billing_products WHERE environment=%s AND store_environment=%s
              AND store=%s AND id=%s
        """, (self.ledger.env, key.store_environment, key.store, product)).fetchone()
        if not row:
            raise Conflict()
        return row[0]

    def _state(self, key):
        return self.ledger._state(self.ledger._source(key, write=True))

    def _bump(self, sid):
        return self.db.execute("""UPDATE billing_subscriptions SET version=version+1,
            updated_at=clock_timestamp() WHERE id=%s RETURNING version""", (sid,)).fetchone()[0]

    def _period(self, sid):
        return self.db.execute("""SELECT id,period_number,starts_at,ends_at,capacity,opening_transaction_id
            FROM billing_periods WHERE subscription_id=%s AND status='open' FOR UPDATE""",
            (sid,)).fetchone()

    def _slots(self, period):
        return self.db.execute("""SELECT user_id,seat_number,allocation_order FROM billing_seats
            WHERE period_id=%s ORDER BY allocation_order FOR UPDATE""", (period,)).fetchall()

    def _put(self, period, members, offset=0, actor=None):
        if members:
            self.db.execute("""INSERT INTO billing_seats
                (period_id,seat_number,user_id,allocation_order,allocated_by_user_id)
                SELECT %s,(n+%s)::smallint,member,n+%s,%s
                FROM unnest(%s::integer[]) WITH ORDINALITY AS t(member,n)""",
                (period,offset,offset,actor,list(members)))

    def _open(self, sid, number, start, end, cap, tx):
        return self.db.execute("""INSERT INTO billing_periods(subscription_id,period_number,
            starts_at,ends_at,capacity,status,opening_transaction_id)
            VALUES(%s,%s,%s,%s,%s,'open',%s) RETURNING id""",
            (sid,number,start,end,cap,tx)).fetchone()[0]

    def _receipt(self, sid, tx, snapshot):
        row = self.db.execute("""SELECT purchased_at FROM billing_transactions
            WHERE subscription_id=%s AND id=%s AND product_id=%s AND expires_at=%s
            AND transaction_status='verified' AND revoked_at IS NULL
            AND verified_at<=%s AND %s<=clock_timestamp()""",
            (sid,tx,snapshot.product_id,snapshot.until,snapshot.verified_at,snapshot.verified_at)).fetchone()
        if not row:
            raise Conflict()
        return row[0]

    def start(self, key, version, actor, family, tx, purchase_op):
        """Initial verified purchase. Revalidate the original authorized manager/payer."""
        self._lock(actor)
        self._payer(key,actor)
        s = self._state(key)
        sid = s.subscription_id
        cap = self._capacity(key,s.snapshot.product_id)
        if (s.version != version or s.ownership != 'unassigned' or s.family_id is not None
                or s.snapshot.access != 'active' or cap == 1 or self._manager(family) != actor[0]
                or s.snapshot.until is None):
            raise Conflict()
        start = self._receipt(sid,tx,s.snapshot)
        # The verified adapter supplies the original operation, never a client-selected family.
        intent = self.db.execute("""UPDATE billing_operations o SET status='completed',
            version=o.version+1,updated_at=clock_timestamp() FROM billing_subscriptions s
            WHERE o.id=%s AND (o.operation_type='purchase' OR
              (o.operation_type='change' AND o.subscription_id=s.id AND o.approved_at IS NOT NULL))
              AND o.status IN ('store_pending','verifying')
              AND s.id=%s AND o.billing_account_id=s.billing_account_id AND o.store=s.store
              AND o.family_id=%s AND o.initiator_user_id=%s AND o.target_product_id=s.product_id
              AND o.created_at<=%s AND (o.subscription_id IS NULL OR o.subscription_id=s.id)
            RETURNING o.id""",(purchase_op,sid,family,actor[0],start)).fetchone()
        if not intent or start >= s.snapshot.until or s.snapshot.until <= self._now():
            raise Conflict()
        self.db.execute("""UPDATE billing_subscriptions SET ownership_status='bound',
            family_id=%s,version=version+1 WHERE id=%s""", (family,sid))
        self._open(sid,1,start,s.snapshot.until,cap,tx)
        return self.ledger._state(sid)

    def _now(self):
        return self.db.execute('SELECT clock_timestamp()').fetchone()[0]

    def sync(self, key):
        """Call on committed membership changes or manager changes in the same transaction."""
        self._lock()
        s = self._state(key)
        if s.ownership != 'bound' or not s.family_id:
            raise Conflict()
        manager = self._manager(s.family_id)
        changed = self.db.execute("""UPDATE billing_operations SET status='cancelled',
            updated_at=clock_timestamp(),version=version+1 WHERE subscription_id=%s
            AND status IN ('created','awaiting_payer','authorized')
            AND (initiator_user_id IS DISTINCT FROM %s OR initiator_user_id IS NULL)""",
            (s.subscription_id,manager)).rowcount
        period = self._period(s.subscription_id)
        if period and period[2] <= self._now() < period[3] and s.snapshot.access in ('active','grace'):
            slots = self._slots(period[0])
            current = self._members(s.family_id,[u for u,_,_ in slots if u])
            changed += self.db.execute("""UPDATE billing_seats
                SET status=CASE WHEN user_id=ANY(%s) THEN 'assigned' ELSE 'member_left' END,
                    detached_at=CASE WHEN user_id=ANY(%s) THEN NULL ELSE clock_timestamp() END
                WHERE period_id=%s AND user_id IS NOT NULL
                  AND (status='assigned') IS DISTINCT FROM (user_id=ANY(%s))""",
                (list(current),list(current),period[0],list(current))).rowcount
        if changed:
            self._bump(s.subscription_id)
        return self.ledger._state(s.subscription_id)

    def request(self, key, version, actor, token, members=(), *, action='allocate', target=None):
        """Append seats, select next period or request a payer-approved store change."""
        self._lock(actor)
        s = self._state(key)
        sid = s.subscription_id
        if s.ownership != 'bound' or not s.family_id or self._manager(s.family_id) != actor[0]:
            raise Conflict()
        ids = tuple(members)
        if (action not in ('allocate','next_period','change') or len(ids)>8
                or len(set(ids))!=len(ids) or any(type(i) is not int for i in ids)):
            raise Conflict()
        fingerprint = sha256(repr((str(sid),actor[0],action,version,str(target),ids)).encode()).digest()
        prior = self.db.execute("""SELECT o.id,o.request_fingerprint FROM billing_operations o
            JOIN billing_subscriptions s ON s.billing_account_id=o.billing_account_id
            WHERE s.id=%s AND o.idempotency_key=%s""", (sid,token)).fetchone()
        if prior:
            if prior[1]!=fingerprint:
                raise Conflict()
            return prior[0]
        p = self._period(sid)
        now = self._now()
        snap = s.snapshot
        if (not p or s.version!=version or not p[2]<=now<p[3]
                or snap.access not in ('active','grace') or self._members(s.family_id,ids)!=set(ids)):
            raise Conflict()
        if action=='change':
            if not target or target==snap.product_id or snap.until<=now:
                raise Conflict()
        elif target:
            raise Conflict()
        product = target or (snap.scheduled_product if action=='next_period' else None) or snap.product_id
        cap = self._capacity(key,product)
        slots = self._slots(p[0])
        occupied = {u for u,_,_ in slots if u}
        if len(ids)>cap or cap==1 and ids:
            raise Conflict()
        if action=='allocate':
            if not ids or occupied.intersection(ids) or len(slots)+len(ids)>p[4]:
                raise Conflict()
            self._put(p[0],ids,len(slots),actor[0])
        elif action=='change':
            if cap>1 and len(self._members(s.family_id,occupied))>cap and not ids:
                raise Conflict()
            if cap>p[4] and ids:
                raise Conflict()
            self.db.execute("""UPDATE billing_operations SET status='expired',version=version+1
                WHERE subscription_id=%s AND status IN ('authorized','awaiting_payer') AND expires_at<=%s""",
                (sid,now))
        elif not ids or cap==1:
            raise Conflict()
        new_version = self._bump(sid)
        effective = snap.until if action=='change' else p[3]
        op = self.db.execute("""INSERT INTO billing_operations(environment,store_environment,
            store,operation_type,initiator_user_id,billing_account_id,family_id,subscription_id,
            target_product_id,idempotency_key,request_fingerprint,source_version,status,created_at,
            effective_at,expires_at)
            SELECT environment,store_environment,store,%s,%s,billing_account_id,family_id,id,
            %s,%s,%s,%s,%s,%s,%s,least(%s::timestamptz+interval '24 hours',%s)
            FROM billing_subscriptions WHERE id=%s RETURNING id""",
            (action,actor[0],product,token,fingerprint,new_version,
             'awaiting_payer' if action=='change' else 'created',now,effective,now,effective,sid)).fetchone()[0]
        if action!='allocate':
            self.db.execute("""INSERT INTO billing_selections(operation_id,position,user_id)
                SELECT %s,n::smallint,member FROM unnest(%s::integer[]) WITH ORDINALITY AS t(member,n)""",
                (op,list(ids)))
        if action!='change':
            self.db.execute("UPDATE billing_operations SET status='completed' WHERE id=%s",(op,))
        return op

    def personal_change(self,key,version,actor,family,token,target):
        """Bind a proposed personal upgrade to the payer's managed family."""
        self._lock(actor)
        self._payer(key,actor)
        s=self._state(key)
        if self._manager(family)!=actor[0] or s.family_id or s.ownership!='bound':
            raise Conflict()
        digest=sha256(repr((s.subscription_id,actor[0],family,version,target)).encode()).digest()
        prior=self.db.execute("""SELECT id,request_fingerprint FROM billing_operations
            WHERE billing_account_id=(SELECT billing_account_id FROM billing_subscriptions WHERE id=%s)
            AND idempotency_key=%s""",(s.subscription_id,token)).fetchone()
        if prior:
            if prior[1]!=digest:
                raise Conflict()
            return prior[0]
        if (s.version!=version or self._capacity(key,target)<=1 or s.snapshot.access!='active'
                or s.snapshot.until<=self._now() or self.db.execute("""SELECT 1 FROM billing_subscriptions
                    WHERE family_id=%s AND access_status IN ('active','grace')""",(family,)).fetchone()):
            raise Conflict()
        version=self._bump(s.subscription_id)
        return self.db.execute("""INSERT INTO billing_operations(environment,store_environment,store,
            operation_type,initiator_user_id,billing_account_id,family_id,subscription_id,target_product_id,
            idempotency_key,request_fingerprint,source_version,status,created_at,effective_at,expires_at)
            SELECT environment,store_environment,store,'change',%s,billing_account_id,%s,id,%s,%s,%s,%s,
                'awaiting_payer',statement_timestamp(),access_until,
                least(statement_timestamp()+interval '24 hours',access_until)
            FROM billing_subscriptions WHERE id=%s RETURNING id""",
            (actor[0],family,target,token,digest,version,s.subscription_id)).fetchone()[0]

    def approve(self, key, actor, op, *, dispatch=False):
        """Recheck both parties before authorization and before handing off to the store."""
        self._lock(actor)
        self._payer(key,actor)
        s = self._state(key)
        row = self.db.execute("""SELECT status,expires_at,initiator_user_id,source_version,family_id
            FROM billing_operations WHERE id=%s AND subscription_id=%s AND operation_type='change'
            FOR UPDATE""",(op,s.subscription_id)).fetchone()
        if row and row[0] == 'cancelled':
            # A concurrent lifecycle change already applied the terminal decision.
            return 'cancelled'
        if not row or row[0] not in ('awaiting_payer','authorized'):
            raise Conflict()
        status,expiry,manager,version,requested_family = row
        now = self._now()
        if expiry<=now:
            result = 'expired'
        elif (version!=s.version or not manager or manager!=self._manager(s.family_id or requested_family)
              or s.ownership!='bound' or s.snapshot.access not in ('active','grace')):
            result = 'cancelled'
        elif dispatch:
            if status!='authorized':
                raise Conflict()
            result = 'store_pending'
        elif status=='authorized':
            return status
        else:
            result = 'authorized'
        self.db.execute("""UPDATE billing_operations SET status=%s,version=version+1,updated_at=%s,
            approved_at=CASE WHEN %s THEN %s ELSE approved_at END WHERE id=%s""",
            (result,now,result=='authorized',now,op))
        return result

    def decline(self, key, actor, op):
        """Explicit payer refusal. Revalidate the owner and request under the family lock."""
        self._lock(actor)
        self._payer(key,actor)
        s = self._state(key)
        manager = self._manager(s.family_id) if s.family_id else actor[0]
        row = self.db.execute("""UPDATE billing_operations SET status='cancelled',
              review_reason='payer_declined',version=version+1,updated_at=clock_timestamp()
            WHERE id=%s AND subscription_id=%s AND operation_type='change'
              AND status='awaiting_payer' AND expires_at>clock_timestamp()
              AND source_version=%s AND initiator_user_id=%s RETURNING id""",
            (op,s.subscription_id,s.version,manager)).fetchone()
        if not row:
            raise Conflict()
        return 'cancelled'

    def transition(self, key, version, snapshot, *, tx=None, renewal=False, operation=None):
        """Apply normalized verified evidence. Renewal means a new store period, not a retry."""
        self._lock()
        s = self._state(key)
        sid = s.subscription_id
        old = s.snapshot
        if old == snapshot:
            if tx:
                self._receipt(sid,tx,snapshot)
            if operation and not self.db.execute("""SELECT 1 FROM billing_operations
                    WHERE id=%s AND subscription_id=%s AND status='completed'""",
                    (operation,sid)).fetchone():
                raise Conflict()
            return self.ledger.apply(key, version, snapshot)
        if (s.version!=version or s.ownership!='bound' or not s.family_id
                or not snapshot.verified_at or snapshot.verified_at>self._now()):
            raise Conflict()
        p = self._period(sid)
        if not p or not old.until or not snapshot.until:
            raise Conflict()
        if not renewal and old.access=='revoked' and snapshot.access in ('active','grace'):
            raise Conflict()
        cap = self._capacity(key,snapshot.product_id)
        end = snapshot.grace_until if snapshot.access=='grace' else snapshot.until
        if operation:
            matched = self.db.execute("""SELECT target_product_id FROM billing_operations
                WHERE id=%s AND subscription_id=%s AND status IN ('store_pending','verifying')
                AND operation_type='change' FOR UPDATE""",(operation,sid)).fetchone()
            if not matched or matched[0]!=(snapshot.scheduled_product or snapshot.product_id):
                raise Conflict()
        if operation:
            self.db.execute("""UPDATE billing_operations SET status='completed',version=version+1,
                updated_at=clock_timestamp() WHERE id=%s""",(operation,))
        if renewal:
            start = self._receipt(sid,tx,snapshot)
            if (snapshot.access!='active' or start<old.until or start<p[2] or tx==p[5]
                    or end<=self._now() or start>self._now()):
                raise Conflict()
            carry = [u for u,_,_ in self._slots(p[0]) if u]
            choice = self.db.execute("""SELECT o.id FROM billing_operations o
                WHERE o.subscription_id=%s AND o.operation_type IN ('next_period','change')
                AND o.status='completed' AND o.target_product_id=%s AND o.review_reason IS NULL
                AND o.created_at>=%s AND o.effective_at<=%s AND o.effective_at>=%s
                AND EXISTS(SELECT FROM billing_selections x WHERE x.operation_id=o.id)
                ORDER BY o.source_version DESC NULLS LAST LIMIT 1""",
                (sid,snapshot.product_id,p[2],start,old.until)).fetchone()
            if choice:
                carry = [r[0] for r in self.db.execute("""SELECT user_id FROM billing_selections
                    WHERE operation_id=%s AND user_id IS NOT NULL ORDER BY position""", choice)]
            members = self._members(s.family_id,carry)
            retained = [u for u in carry if u in members][:cap]
            self.db.execute("""UPDATE billing_periods SET status='closed',ends_at=least(ends_at,%s),
                            version=version+1 WHERE id=%s""",(start,p[0]))

            self.ledger.apply(key,self.ledger._state(sid).version,snapshot,to_personal=cap==1)
            if cap>1:
                period = self._open(sid,p[1]+1,start,end,cap,tx)
                self._put(period,retained)
        else:
            upgrade = snapshot.product_id!=old.product_id
            if upgrade:
                if (cap<=p[4] or snapshot.access!='active' or end<p[3]
                        or self._receipt(sid,tx,snapshot)<p[2]):
                    raise Conflict()
            elif snapshot.access in ('active','grace') and snapshot.until!=old.until:
                raise Conflict()
            self.ledger.apply(key,version,snapshot)
            if snapshot.access in ('active','grace') and (p[3]!=end or cap!=p[4]):
                self.db.execute("""UPDATE billing_periods SET ends_at=%s,capacity=%s,
                    version=version+1 WHERE id=%s""",(end,cap,p[0]))
        if not renewal and old.scheduled_product and old.scheduled_product!=snapshot.scheduled_product:
            # Retain evidence, invalidate choices tied to the superseded schedule.
            self.db.execute("""UPDATE billing_operations SET review_reason='schedule_superseded',
                version=version+1,updated_at=clock_timestamp() WHERE subscription_id=%s
                AND target_product_id=%s AND operation_type IN ('change','next_period')
                AND status='completed' AND created_at>=%s AND review_reason IS NULL""",
                (sid,old.scheduled_product,p[2]))
        # A reserved member may have returned while the source was suspended
        # or after nominal expiry but before verified grace arrived.
        if not renewal and snapshot.access in ('active', 'grace') and (
                old.access not in ('active', 'grace') or snapshot.access == 'grace'):
            return self.sync(key)
        return self.ledger._state(sid)
