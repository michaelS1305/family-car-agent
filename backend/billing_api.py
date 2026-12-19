"""Private, authenticated Billing endpoints. No provider I/O on the request path."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
import psycopg
from psycopg_pool import PoolTimeout

from auth_service import get_authenticated_supabase_user
from billing_entitlements import resolve
from billing_family import FamilyBilling
from billing_ledger import Conflict, Ledger, Source
from deletion_gate import require_auth, IdentityUnavailable
from environment import resolve_environment, EnvironmentUnavailable

PREFIX = '/api/billing'
router = APIRouter(prefix=PREFIX)
Principal = Annotated[object, Depends(get_authenticated_supabase_user)]
Key = Annotated[UUID, Header(alias='Idempotency-Key')]
Store = Literal['app_store','play_store']
Version = Annotated[int, Field(strict=True, gt=0, lt=2**63)]


class PrivateBilling:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not scope['path'].startswith(PREFIX+'/'):
            return await self.app(scope,receive,send)

        async def private(message):
            if message['type']=='http.response.start':
                message['headers'] = [(k,v) for k,v in message['headers'] if k.lower()!=b'cache-control']
                message['headers'].append((b'cache-control',b'private, no-store'))
            await send(message)

        if any(sum(k.lower()==name for k,_ in scope['headers'])>1
               for name in (b'authorization',b'idempotency-key')) and scope['path']!=PREFIX+'/revenuecat/webhook':
            return await JSONResponse({'detail':'INVALID_HEADERS'},400)(scope,receive,private)
        await self.app(scope,receive,private)


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Purchase(Input):
    product_id: UUID


class Restore(Input):
    store: Store
    source_id: UUID | None = None


class Selection(Input):
    source_id: UUID
    version: Version
    members: list[UUID] = Field(max_length=8)


class Change(Selection):
    product_id: UUID


class Decision(Input):
    version: Version


class Approval(Decision):
    dispatch: StrictBool = False


def _pool():
    from database import pool
    return pool


def _sales():
    return (os.getenv('FCA_BILLING_SALES_ENABLED')=='1'
            and os.getenv('FCA_BILLING_WEBHOOKS_ENABLED')=='1'
            and os.getenv('FCA_BILLING_PROCESSING_ENABLED')=='1')


def _need(ok, code='STATE_CHANGED', status=409):
    if not ok:
        raise HTTPException(status,code)


@dataclass
class Session:
    family: FamilyBilling
    uid: int
    auth: UUID
    fid: int | None
    manager: bool

    @property
    def db(self):
        return self.family.db

    @property
    def env(self):
        return self.family.ledger.env

    @property
    def actor(self):
        return self.uid,self.auth

    def identity(self):
        return self.family.ledger.identity(*self.actor,create=True)

    def entitlement(self):
        return resolve(self.db,self.env,*self.actor)

    def source(self, sid):
        row = self.db.execute("""SELECT s.store_environment,s.store,s.chain_reference,
            a.provider_user_id,a.id,a.user_id,s.family_id FROM billing_subscriptions s
            JOIN billing_accounts a ON a.id=s.billing_account_id
            WHERE s.environment=%s AND s.id=%s AND s.ownership_status='bound'
            AND a.status IN ('active','detached')""",(self.env,sid)).fetchone()
        _need(row and (row[5]==self.uid or (self.manager and self.fid==row[6])), 'NOT_FOUND',404)
        return Source(*row[:4]),row[4],row[5],row[6]

    def members(self,refs):
        _need(self.manager,'MANAGER_REQUIRED',403)
        rows = dict(self.db.execute("""SELECT member_public_id,id FROM users
            WHERE family_id=%s AND member_public_id=ANY(%s) ORDER BY id FOR SHARE""",
            (self.fid,refs)).fetchall()) if refs else {}
        _need(len(rows)==len(refs),'INVALID_SELECTION')
        return [rows[r] for r in refs]

    def operation(self,op,lock=False):
        row=self.db.execute("""SELECT o.operation_type,o.status,o.version,o.expires_at,
            o.target_product_id,o.subscription_id,o.initiator_user_id,o.family_id,
            a.user_id,o.store,o.expires_at<=clock_timestamp()
            FROM billing_operations o JOIN billing_accounts a ON a.id=o.billing_account_id
            WHERE o.environment=%s AND o.id=%s""" + (' FOR UPDATE OF o' if lock else ''),
            (self.env,op)).fetchone()
        _need(row,'NOT_FOUND',404)
        kind,status,v,end,pid,sid,initiator,fid,payer,store,expired=row
        manager = self.manager and self.fid==fid and initiator==self.uid
        owner = payer==self.uid and kind in ('purchase','restore','change')
        _need(owner or manager,'NOT_FOUND',404)
        if expired and status in ('authorized','awaiting_payer'):
            status='expired'
        return dict(id=op,kind=kind,status=status,version=v,expires_at=end,
                    product_id=pid,source_id=sid,store=store),owner,manager

    def product(self,pid):
        _need(_sales(),'SALES_DISABLED',403)
        row=self.db.execute("""SELECT store_environment,store,capacity FROM billing_products
            WHERE environment=%s AND id=%s AND enabled""",(self.env,pid)).fetchone()
        _need(row,'PRODUCT_UNAVAILABLE')
        return row


@contextmanager
def session(user, *, write=False):
    try:
        env = resolve_environment()
        auth = UUID(str(user.auth_user_id))
        with _pool().connection(timeout=2) as c,c.transaction():
            c.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='5s'")
            require_auth(c,auth)
            family=FamilyBilling(Ledger(c,env))
            if write:
                family._lock()
            row=c.execute("""SELECT u.id,u.family_id,f.created_by_user_id=u.id
                FROM users u LEFT JOIN families f ON f.id=u.family_id
                WHERE u.auth_user_id=%s FOR SHARE OF u""",(auth,)).fetchone()
            if not row:
                raise IdentityUnavailable()
            yield Session(family,row[0],auth,row[1],bool(row[2]))
    except IdentityUnavailable:
        raise HTTPException(403,'ACCOUNT_UNAVAILABLE') from None
    except (Conflict,psycopg.IntegrityError):
        raise HTTPException(409,'STATE_CHANGED') from None
    except (psycopg.Error,PoolTimeout,EnvironmentUnavailable):
        raise HTTPException(503,'RETRY_SAME_KEY') from None


@router.get('/status')
def status(user:Principal):
    with session(user) as s:
        grant=s.entitlement()
        sources=s.db.execute("""SELECT s.id,s.store,p.plan_code,s.access_status,
            s.renewal_status,s.access_until,s.grace_until,s.version,s.scheduled_product_id,
            s.scheduled_effective_at FROM billing_accounts a JOIN billing_subscriptions s
            ON s.billing_account_id=a.id JOIN billing_products p ON p.id=s.product_id
            WHERE a.environment=%s AND a.user_id=%s AND a.status='active'
            AND s.ownership_status='bound' ORDER BY s.id""",(s.env,s.uid))
        owned=[dict(zip(('id','store','plan','access','renewal','until','grace_until',
                         'version','scheduled_product_id','effective_at'),r)) for r in sources]
        pending=s.db.execute("""SELECT o.id FROM billing_operations o JOIN billing_accounts a
            ON a.id=o.billing_account_id WHERE o.environment=%s AND
            (a.user_id=%s OR (o.initiator_user_id=%s AND o.family_id=%s AND %s))
            AND o.status IN ('awaiting_payer','authorized','store_pending','verifying','review_required')
            AND (o.status NOT IN ('awaiting_payer','authorized') OR o.expires_at>clock_timestamp())
            ORDER BY o.created_at DESC LIMIT 25""",(s.env,s.uid,s.uid,s.fid,s.manager))
        return dict(plus=grant.plus,valid_until=grant.valid_until,as_of=grant.as_of,
                    personal=any(g.family_id is None for g in grant.grants),
                    family=any(g.family_id is not None for g in grant.grants),
                    sources=owned,operations=[r[0] for r in pending])


@router.post('/account')
def account(user:Principal):
    with session(user,write=True) as s:
        return {'app_user_id':s.identity()}


@router.get('/catalog')
def catalog(store:Store,user:Principal):
    with session(user) as s:
        rows=s.db.execute("""SELECT id,plan_code,capacity,store_product_id,base_plan_id,
            billing_period,enabled FROM billing_products WHERE environment=%s AND store=%s
            ORDER BY capacity,id""",(s.env,store))
        return {'products':[dict(id=r[0],plan=r[1],capacity=r[2],sku=r[3],base_plan=r[4],
                                 period=r[5],available=r[6] and _sales()) for r in rows]}


@router.get('/family')
def family_view(user:Principal):
    with session(user,write=True) as s:
        _need(s.manager,'MANAGER_REQUIRED',403)
        row=s.db.execute("""SELECT b.id,b.version,p.plan_code,r.capacity,r.ends_at,r.id
            FROM billing_subscriptions b JOIN billing_periods r ON r.subscription_id=b.id
            JOIN billing_products p ON p.id=b.product_id WHERE b.environment=%s AND b.family_id=%s
            AND b.ownership_status='bound' AND b.access_status IN ('active','grace')
            AND r.status='open' AND r.starts_at<=now() AND r.ends_at>clock_timestamp()""",
            (s.env,s.fid)).fetchone()
        if not row:
            return {'period':None}
        seats=s.db.execute("""SELECT x.seat_number,x.status,u.member_public_id
            FROM billing_seats x LEFT JOIN users u ON u.id=x.user_id AND u.family_id=%s
            WHERE x.period_id=%s ORDER BY x.allocation_order""",(s.fid,row[5]))
        selected=s.db.execute("""SELECT u.member_public_id FROM billing_selections x JOIN users u
            ON x.user_id=u.id AND u.family_id=%s WHERE x.operation_id=(
            SELECT id FROM billing_operations WHERE subscription_id=%s AND status='completed'
            AND operation_type IN ('next_period','change') AND review_reason IS NULL
            AND effective_at=%s ORDER BY source_version DESC LIMIT 1) ORDER BY x.position""",
            (s.fid,row[0],row[4]))
        return {'period':dict(source_id=row[0],version=row[1],plan=row[2],capacity=row[3],
                              until=row[4],seats=[dict(number=n,status=v,member_ref=m) for n,v,m in seats],
                              selected=[r[0] for r in selected])}


@router.get('/operations/{id}')
def operation(id:UUID,user:Principal):
    with session(user) as s:
        return s.operation(id)[0]

def _new(s,kind,data,key):
    payer=s.identity()
    aid=s.db.execute("SELECT id FROM billing_accounts WHERE environment=%s AND provider_user_id=%s",
                     (s.env,payer)).fetchone()[0]
    digest=sha256((kind+data.model_dump_json()).encode()).digest()
    prior=s.db.execute("""SELECT id,request_fingerprint FROM billing_operations
        WHERE billing_account_id=%s AND idempotency_key=%s""",(aid,key)).fetchone()
    if prior:
        _need(prior[1]==digest,'KEY_REUSED')
        return s.operation(prior[0])[0]
    fid=pid=sid=None
    if kind=='purchase':
        mode,store,cap = s.product(data.product_id)
        pid=data.product_id
        if cap>1:
            _need(s.manager,'MANAGER_REQUIRED',403)
            fid=s.fid
        else:
            _need(not s.entitlement().plus,'ALREADY_COVERED')
        _need(not s.db.execute("""SELECT 1 FROM billing_operations
            WHERE environment=%s AND (billing_account_id=%s OR family_id=%s)
            AND operation_type IN ('purchase','change') AND status='review_required' LIMIT 1""",
            (s.env,aid,fid)).fetchone(),'REVIEW_REQUIRED')
        _need(not s.db.execute("""SELECT 1 FROM billing_subscriptions
            WHERE environment=%s AND (billing_account_id=%s OR family_id=%s)
            AND access_status NOT IN ('expired','revoked') LIMIT 1""",(s.env,aid,fid)).fetchone(),
            'EXISTING_SOURCE')
        s.db.execute("""UPDATE billing_operations SET status='expired',version=version+1,updated_at=now()
            WHERE (billing_account_id=%s OR family_id=%s) AND status IN ('authorized','awaiting_payer')
            AND expires_at<=clock_timestamp()""",(aid,fid))
        status='store_pending'
    else:
        mode,store = ('sandbox' if s.env=='development' else 'production'),data.store
        _need(os.getenv('FCA_BILLING_PROCESSING_ENABLED')=='1','PROCESSING_DISABLED',503)
        sid=data.source_id
        status='review_required'
        if sid:
            source,_,owner,_=s.source(sid)
            _need(owner==s.uid and source.store==store,'NOT_FOUND',404)
            status='verifying'
            _need(s.db.execute("""UPDATE billing_subscriptions SET next_reconcile_at=now()
                WHERE id=%s AND lease_token IS NULL AND NOT EXISTS(
                    SELECT FROM billing_operations WHERE subscription_id=%s AND operation_type='restore'
                    AND status='verifying') RETURNING id""",(sid,sid)).fetchone(),'BUSY')
    op=s.db.execute("""INSERT INTO billing_operations(environment,store_environment,store,
        operation_type,initiator_user_id,billing_account_id,family_id,subscription_id,target_product_id,
        idempotency_key,request_fingerprint,status)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (s.env,mode,store,kind,s.uid,aid,fid,sid,pid,key,digest,status)).fetchone()[0]
    return s.operation(op)[0]


@router.post('/purchases')
def purchase(data:Purchase,key:Key,user:Principal):
    with session(user,write=True) as s:
        return _new(s,'purchase',data,key)


@router.post('/restore')
def restore(data:Restore,key:Key,user:Principal):
    with session(user,write=True) as s:
        return _new(s,'restore',data,key)


def _request(user,data,key,action):
    with session(user,write=True) as s:
        _need(s.manager,'MANAGER_REQUIRED',403)
        source,_,payer,fid=s.source(data.source_id)
        members=s.members(data.members)
        target=None
        if action=='change':
            _need(not s.db.execute("""SELECT 1 FROM billing_operations WHERE environment=%s
                AND (subscription_id=%s OR family_id=%s) AND status='review_required'
                AND operation_type IN ('purchase','change') LIMIT 1""",
                (s.env,data.source_id,s.fid)).fetchone(),'REVIEW_REQUIRED')
            target=data.product_id
            mode,store,_=s.product(target)
            _need(payer is not None and (mode,store)==(source.store_environment,source.store))
            if fid is None:
                _need(payer==s.uid and not members)
                op=s.family.personal_change(source,data.version,s.actor,s.fid,key,target)
                return s.operation(op)[0]
        _need(fid==s.fid,'MANAGER_REQUIRED',403)
        op=s.family.request(source,data.version,s.actor,key,members,action=action,target=target)
        return s.operation(op)[0]


@router.post('/family/seats')
def allocate(data:Selection,key:Key,user:Principal):
    return _request(user,data,key,'allocate')


@router.put('/family/next-period')
def select_next(data:Selection,key:Key,user:Principal):
    return _request(user,data,key,'next_period')


@router.post('/changes')
def change(data:Change,key:Key,user:Principal):
    return _request(user,data,key,'change')


def _decision(user,op,data,action):
    with session(user,write=True) as s:
        info,payer,manager=s.operation(op,True)
        _need(info['kind']=='change' and (manager if action=='cancel' else payer),'NOT_FOUND',404)
        status=info['status']
        if status=='expired':
            s.db.execute("""UPDATE billing_operations SET status='expired',updated_at=now(),version=version+1
                WHERE id=%s AND status IN ('authorized','awaiting_payer')""",(op,))
            return s.operation(op)[0]
        expected={'cancel':'cancelled','decline':'cancelled','approve':'authorized','dispatch':'store_pending'}
        if status==expected[action] or status=='cancelled':
            return info
        _need(info['version']==data.version)
        source=s.source(info['source_id'])[0]
        if action=='cancel':
            _need(status in ('awaiting_payer','authorized'))
            s.db.execute("""UPDATE billing_operations SET status='cancelled',version=version+1,
                         updated_at=clock_timestamp() WHERE id=%s""",(op,))
        elif action=='decline':
            s.family.decline(source,s.actor,op)
        else:
            s.product(info['product_id'])
            result=s.family.approve(source,s.actor,op,dispatch=action=='dispatch')
            if result=='store_pending':
                # The app might disappear during store handoff. Preserve earlier deadlines.
                s.db.execute("""UPDATE billing_subscriptions
                    SET next_reconcile_at=least(next_reconcile_at,now()+interval '5 minutes')
                    WHERE id=%s AND lease_token IS NULL
                    AND (next_reconcile_at IS NULL OR next_reconcile_at=coalesce(grace_until,access_until))""",
                    (info['source_id'],))
        return s.operation(op)[0]


@router.post('/changes/{id}/approve')
def approve(id:UUID,data:Approval,user:Principal):
    return _decision(user,id,data,'dispatch' if data.dispatch else 'approve')


@router.post('/changes/{id}/decline')
def decline(id:UUID,data:Decision,user:Principal):
    return _decision(user,id,data,'decline')


@router.post('/changes/{id}/cancel')
def cancel(id:UUID,data:Decision,user:Principal):
    return _decision(user,id,data,'cancel')


@router.post('/operations/{id}/sync')
def sync(id:UUID,user:Principal):
    with session(user,write=True) as s:
        info,payer,_=s.operation(id,True)
        _need(payer,'NOT_FOUND',404)
        if info['status']=='store_pending' and info['kind'] in ('purchase','change'):
            s.db.execute("""UPDATE billing_operations SET status='verifying',version=version+1,
                         updated_at=clock_timestamp() WHERE id=%s""",(id,))
        if info['status']=='store_pending' and info['kind']=='change':
            s.db.execute("""UPDATE billing_subscriptions SET next_reconcile_at=now()
                WHERE id=%s AND lease_token IS NULL AND (next_reconcile_at IS NULL OR next_reconcile_at>now())""",
                (info['source_id'],))
        result=s.operation(id)[0]
    if result['status'] in ('store_pending','verifying') and os.getenv('FCA_BILLING_PROCESSING_ENABLED')=='1':
        from billing_processing import wake
        wake()
    return result
