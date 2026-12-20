"""Lifecycle scenarios mixed into Notices to exercise real triggers and delivery storage."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
import threading
import time
from unittest.mock import patch
from uuid import uuid4

import httpx
from psycopg_pool import ConnectionPool

import billing_processing as bp
import revenuecat_webhook as wh
from test_billing_webhook import event, body, settings
from test_revenuecat_adapter import page


class ProcessingCases:
    def test_rc_refund_before_purchase(self):
        self.prepare_rc()
        sub,tx=self.period()
        at=int(time.time()*1000)-1000
        sub.update(status='expired',gives_access=False,current_period_ends_at=at,ends_at=at)
        tx['effective_expiration_date']=at
        for kind in ('CANCELLATION','INITIAL_PURCHASE','RENEWAL'):
            self.deliver(kind,**({'cancel_reason':'CUSTOMER_SUPPORT'} if kind=='CANCELLATION' else {}))
            self.assertEqual(self.process(),'processed')
            self.assertFalse(self.grant(1).plus)
        self.assertEqual(self.one('SELECT transaction_status FROM billing_transactions'),'refunded')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)

    def test_rc_account_version_only(self):
        self.prepare_rc()
        self.period()
        self.deliver('INITIAL_PURCHASE')
        self.hook=lambda:self.c.execute('UPDATE billing_accounts SET version=version+1 WHERE user_id=1')
        self.assertEqual(self.process(),'retry')
        self.assertIsNone(self.state())

    def test_rc_coalesced_wake_and_sweep(self):
        self.prepare_rc()
        self.period()
        self.deliver('INITIAL_PURCHASE')
        async def run():
            original = bp.process_one
            async def local(pool, **kw):
                return await original(pool,transport=httpx.MockTransport(self.serve_rc),**kw)
            with patch.object(bp,'_ready',False),patch.object(bp,'process_one',local):
                m = bp.Maintenance(self.pool)
                m.tick(False)
                self.assertIsNone(m.task)
                bp.wake()
                m.tick(False)
                first = m.task
                m.tick(True)
                self.assertIs(m.task,first)
                await first
                self.assertTrue(self.grant(1).plus)
                self.c.execute('UPDATE billing_subscriptions SET next_reconcile_at=now()')
                self.provider['cycle'][0]['auto_renewal_status']='will_not_renew'
                m.tick(False)
                await m.task
                await m.close()
                self.assertEqual(self.state().snapshot.renewal,'cancelled')
        asyncio.run(run())

    def test_rc_inconsistent_plan(self):
        self.prepare_rc()
        self.period()
        self.deliver('INITIAL_PURCHASE',product_id='family_m')
        self.assertEqual(self.process(),'review')
        self.assertIsNone(self.state())

    def test_rc_p23_orders_and_missing_renewal(self):
        self.prepare_rc()
        now = int(time.time()*1000)
        end = now+1800
        originals = {root:self.purchase(root=root,start=now-10000,end=end)[1]
                     for root in ('cycle','reverse','missed')}
        self.wait_end()
        for root, old in originals.items():
            sub,_ = self.period(root=root,start=end)
            sub['auto_renewal_status']='will_not_renew'
            kinds = ['EXPIRATION','RENEWAL','CANCELLATION']
            if root=='reverse':
                kinds.reverse()
            if root=='missed':
                kinds = kinds[:1]
            for kind in kinds:
                fields = dict(transaction_id=old['id'],purchased_at_ms=old['purchased_at'],
                              expiration_at_ms=end,expiration_reason='UNSUBSCRIBE') if kind=='EXPIRATION' else {}
                self.deliver(kind,root,**fields)
                self.assertEqual(self.process(),'processed')
        self.assertEqual(self.process(True),'processed')
        self.assertIsNone(self.process(True))
        self.assertEqual(self.one("""SELECT count(*) FROM billing_subscriptions WHERE
            access_status='active' AND access_until=to_timestamp(%s/1000.0)""",end+3600000),3)
        self.assertEqual(self.state().snapshot.renewal,'cancelled')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),6)
        self.assertEqual(len(self.grant(1).grants),3)

    def test_rc_replacement_requires_proof_and_revocation(self):
        self.prepare_rc()
        sub,tx=self.purchase()
        self.period(root='replacement')
        self.c.execute("UPDATE billing_operations SET provider_reference=NULL WHERE status='store_pending'")
        self.deliver('RENEWAL','replacement')
        self.assertEqual(self.process(),'review')
        self.assertEqual(self.one('SELECT count(*) FROM billing_subscriptions'),1)
        self.assertEqual(len(self.calls),2)
        self.deliver('CANCELLATION',cancel_reason='DEVELOPER_INITIATED')
        self.assertEqual(self.process(),'retry')
        self.assertTrue(self.grant(1).plus)
        at=int(time.time()*1000)-1000
        sub.update(status='expired',gives_access=False,current_period_ends_at=at,ends_at=at)
        tx['effective_expiration_date']=at
        self.c.execute("UPDATE billing_events SET next_attempt_at=now() WHERE processing_status='retry'")
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.one('SELECT transaction_status FROM billing_transactions'),'revoked')
        self.assertFalse(self.grant(1).plus)
        self.c.execute("UPDATE billing_operations SET provider_reference='replacement.0' WHERE status='store_pending'")
        self.deliver('INITIAL_PURCHASE','replacement')
        self.assertEqual(self.process(),'processed')
        self.assertEqual(len(self.grant(1).grants),1)
        self.assertEqual(self.state().snapshot.access,'revoked')

    def test_rc_atomic_rollback_and_same_event(self):
        self.prepare_rc()
        self.period()
        self.deliver('INITIAL_PURCHASE')
        with ThreadPoolExecutor(1) as jobs:
            self.hook=lambda:self.assertIsNone(jobs.submit(self.process).result(timeout=4))
            with patch.object(bp,'_finish',side_effect=bp.Lost):
                self.assertEqual(self.process(),'lost')
        self.assertIsNone(self.state())
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),0)
        self.assertEqual(self.one('SELECT status FROM billing_operations'),'store_pending')
        self.c.execute("UPDATE billing_events SET lease_until=now()-interval '1 second'")
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)

    def prepare_rc(self):
        self.c.execute('TRUNCATE billing_events CASCADE')
        cfg = settings()
        self.catalog = {(store,sku):(pid,'prod'+pid.hex) for store,sku,pid in
                        self.c.execute('SELECT store,store_product_id,id FROM billing_products')}
        cfg.update(FCA_REVENUECAT_DEVELOPMENT_V2_SECRET='synthetic'+uuid4().hex,
                   FCA_REVENUECAT_DEVELOPMENT_PRODUCT_IDS=json.dumps(
                       {str(p):ref for p,ref in self.catalog.values()}))
        self.enterContext(patch.dict(os.environ, cfg))
        self.pool = self.enterContext(ConnectionPool(self.dsn,min_size=2,max_size=5,
            kwargs={'options':'-c role=service_role','prepare_threshold':None}))
        self.pool.wait()
        self.enterContext(patch.object(wh,'_pool',lambda:self.pool))
        self.provider = {}
        self.calls = []
        self.hook = None

    def period(self, sku='personal', store='app_store', root='cycle', *, start=None, end=None, intent=True):
        sub, txs = self.provider.setdefault(root, ({},[]))
        start = start or int(time.time()*1000)-5000
        end = end or start+3600000
        tx = dict(object='subscription_transaction',id=root+'.'+str(len(txs)),
                  product_store_identifier=sku,purchased_at=start,expiration_date=end,
                  effective_expiration_date=end)
        txs.append(tx)
        sub.clear()
        sub.update(object='subscription',id='sub'+root,customer_id=str(self.key.provider_user_id),
                   original_customer_id=str(self.key.provider_user_id),ownership='purchased',
                   store=store,environment='sandbox',product_id=self.catalog[store,sku][1],
                   starts_at=txs[0]['purchased_at'],current_period_starts_at=start,
                   current_period_ends_at=end,ends_at=end,store_subscription_identifier=tx['id'],
                   status='active',gives_access=True,pending_payment=False,auto_renewal_status='will_renew')
        if len(txs)==1 and intent:
            self.c.execute("""INSERT INTO billing_operations(environment,store_environment,store,
                operation_type,initiator_user_id,billing_account_id,family_id,target_product_id,
                idempotency_key,request_fingerprint,status,provider_reference,created_at)
                SELECT environment,'sandbox',%s,'purchase',1,id,%s,%s,gen_random_uuid(),
                repeat('a',32)::bytea,'store_pending',%s,now()-interval '1 day'
                FROM billing_accounts WHERE user_id=1""",
                (store,10 if sku!='personal' else None,self.catalog[store,sku][0],tx['id']))
        return sub, tx

    def deliver(self, kind, root='cycle', **fields):
        sub,txs = self.provider[root]
        tx = txs[-1]
        data = event(type=kind,app_id='appleLocal' if sub['store']=='app_store' else 'googleLocal',
            store=sub['store'].upper(),app_user_id=str(self.key.provider_user_id),product_id=tx['product_store_identifier'],
            original_transaction_id=root,transaction_id=tx['id'],purchased_at_ms=tx['purchased_at'],
            expiration_at_ms=tx['expiration_date'],event_timestamp_ms=int(time.time()*1000))
        data.update(fields)
        raw = body(data)
        row = wh._normalize(raw,'development','projectLocal',{'appleLocal':'APP_STORE','googleLocal':'PLAY_STORE'})
        import hashlib
        wh._store(dict(row,signed=row['stamp'],envelope=hashlib.sha256(raw).digest()))
        return data['id']

    def serve_rc(self, req):
        self.calls.append(req.url.path)
        if self.hook:
            hook,self.hook=self.hook,None
            hook()
        if req.url.path.endswith('/subscriptions'):
            return page(req,[s for s,_ in self.provider.values()])
        return page(req,next(txs for s,txs in self.provider.values() if '/'+s['id']+'/' in req.url.path))

    def process(self,scheduled=False,handler=None):
        return asyncio.run(bp.process_one(self.pool,scheduled=scheduled,
                            transport=httpx.MockTransport(handler or self.serve_rc)))

    def purchase(self, **kw):
        sub,tx = self.period(**kw)
        self.deliver('INITIAL_PURCHASE',kw.get('root','cycle'))
        self.assertEqual(self.process(),'processed')
        return sub,tx

    def test_rc_personal_replay_conflict_and_scheduled_repair(self):
        self.prepare_rc()
        self.hook=lambda:self.assertEqual(self.pool.get_stats()['pool_available'],self.pool.get_stats()['pool_size'])
        sub,tx=self.purchase()
        self.assertTrue(self.grant(1).plus_quota)
        from billing_entitlements import QUOTA_SQL, quota_params
        from deletion_gate import require_user
        self.c.execute('UPDATE billing_plus_limits SET enabled=true,daily_messages=3,monthly_messages=4')
        with self.session() as family:
            auth = require_user(family.db,1)
            row = family.db.execute(QUOTA_SQL,quota_params(1,auth,'development')).fetchone()
            self.assertEqual(row[:3],(3,4,self.state().snapshot.until))
        version=self.state().version
        eid=self.deliver('RENEWAL')
        self.assertEqual(self.process(),'processed')
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.state().version,version)
        self.assertIsNone(self.process())
        self.deliver('RENEWAL',id=eid,transaction_id='different')
        sub['auto_renewal_status']='will_not_renew'
        self.assertEqual(self.process(True),'processed')
        self.assertEqual(self.state().snapshot.renewal,'cancelled')
        from billing_entitlements import ad_boundary
        with self.session() as family:
            auth = require_user(family.db,1)
            self.assertIsNone(ad_boundary(family.db,'development',1,auth))
        self.assertIsNone(self.process(True))

    def test_rc_p23_reverse_terminal_and_second_store(self):
        self.prepare_rc()
        sub,tx=self.purchase()
        self.purchase(store='play_store',root='play')
        self.assertEqual(len(self.grant(1).grants),2)
        self.install(1)
        at=int(time.time()*1000)-1000
        sub.update(status='expired',gives_access=False,current_period_ends_at=at,ends_at=at)
        tx['effective_expiration_date']=at
        self.deliver('CANCELLATION',cancel_reason='CUSTOMER_SUPPORT')
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.state().snapshot.access,'revoked')
        self.assertEqual(self.one("SELECT transaction_status FROM billing_transactions WHERE store='app_store'"),'refunded')
        self.assertEqual(len(self.grant(1).grants),1)
        count=len(self.calls)
        for kind in ('RENEWAL','INITIAL_PURCHASE','EXPIRATION'):
            self.deliver(kind,expiration_reason='UNSUBSCRIBE')
            self.assertEqual(self.process(),'processed')
        self.assertEqual(len(self.calls),count)
        self.assertEqual(len(self.grant(1).grants),1)
        self.assertEqual(self.state().snapshot.access,'revoked')

    def test_rc_family_upgrade_schedule_and_renew(self):
        self.prepare_rc()
        now=int(time.time()*1000)
        self.purchase(sku='family_s',start=now-20000,end=now+1000)
        self.request([2,3])
        sub,tx=self.period('family_m',start=now-10000,end=now+2400)
        self.deliver('PRODUCT_CHANGE')
        self.assertEqual(self.process(),'processed')
        self.request([4,5])
        self.install(5)
        sub.update(auto_renewal_status='will_change_product',pending_changes={
            'product':{'id':self.catalog['app_store','family_s'][1]}})
        for _ in range(2):
            self.deliver('PRODUCT_CHANGE',new_product_id='family_s')
            self.assertEqual(self.process(),'processed')
        self.assertEqual(self.state().snapshot.scheduled_product,self.products[3])
        self.assertTrue(self.grant(5).plus)
        self.assertEqual(len(self.messages()),len(set(self.messages())))
        self.assertTrue(self.messages())
        self.wait_end()
        self.period('family_s',start=tx['expiration_date'])
        self.deliver('RENEWAL')
        self.assertEqual(self.process(),'processed')
        self.assertEqual([self.grant(i).plus for i in [2,3,4,5]],[True,True,True,False])
        self.assertEqual(self.one('SELECT count(*) FROM billing_periods'),2)

    def test_rc_temporary_grace_no_rolling_hold(self):
        self.prepare_rc()
        self.period()
        self.c.execute("INSERT INTO ad_user_state(environment,user_id,policy_version) VALUES('development',1,1)")
        self.deliver('TEMPORARY_ENTITLEMENT_GRANT')
        self.assertEqual(self.process(),'processed')
        self.assertFalse(self.grant(1).plus)
        from billing_entitlements import ad_boundary
        from deletion_gate import require_user
        with self.session() as family:
            auth = require_user(family.db,1)
            self.assertIsNone(ad_boundary(family.db,'development',1,auth))
        self.assertTrue(self.one('SELECT ad_hold_until>now() FROM ad_user_state WHERE user_id=1'))
        self.assertEqual(self.calls,[])
        self.deliver('INITIAL_PURCHASE')
        self.assertEqual(self.process(),'processed')
        until=int(time.time()*1000)+7200000
        self.deliver('BILLING_ISSUE',grace_period_expiration_at_ms=until)
        self.assertEqual(self.process(),'processed')
        self.assertTrue(self.grant(1).plus_quota)
        self.assertEqual(self.state().snapshot.access,'grace')
        self.assertEqual(len(self.calls),2)

    def test_rc_retry_and_incomplete_pages(self):
        self.prepare_rc()
        self.period()
        self.deliver('INITIAL_PURCHASE')
        self.assertEqual(self.process(handler=lambda r:httpx.Response(429,headers={'Retry-After':'120'})),'retry')
        self.assertTrue(self.one("SELECT next_attempt_at>now()+interval '110 seconds' FROM billing_events"))
        self.assertIsNone(self.process())
        self.c.execute('UPDATE billing_events SET next_attempt_at=now()')
        def incomplete(req):
            if 'starting_after' in req.url.params:
                return httpx.Response(503)
            return page(req,[self.provider['cycle'][0]],True)
        self.assertEqual(self.process(handler=incomplete),'retry')
        self.assertIsNone(self.state())
        self.assertFalse(self.grant(1).plus)

    def test_rc_lost_lease_and_reclaim(self):
        self.prepare_rc()
        self.period()
        self.deliver('INITIAL_PURCHASE')
        self.hook=lambda:self.c.execute("UPDATE billing_events SET lease_until=now()-interval '1 second'")
        self.assertEqual(self.process(),'lost')
        self.assertIsNone(self.state())
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)

    def test_rc_conflict_inflight(self):
        self.prepare_rc()
        self.period()
        eid=self.deliver('INITIAL_PURCHASE')
        self.hook=lambda:self.deliver('INITIAL_PURCHASE',id=eid,transaction_id='other')
        self.assertEqual(self.process(),'lost')
        self.assertIsNone(self.state())
        self.assertEqual(self.one('SELECT processing_status FROM billing_events'),'review')

    def test_rc_concurrent_source_and_version(self):
        self.prepare_rc()
        sub,_=self.purchase()
        sub['auto_renewal_status']='will_not_renew'
        for _ in range(2):
            self.deliver('CANCELLATION',cancel_reason='UNSUBSCRIBE')
        barrier=threading.Barrier(2)
        def handler(req):
            if req.url.path.endswith('/subscriptions'):
                barrier.wait(5)
            return self.serve_rc(req)
        with ThreadPoolExecutor(2) as jobs:
            results=list(jobs.map(lambda _: self.process(handler=handler),range(2)))
        self.assertCountEqual(results,['processed','retry'])
        self.assertEqual(self.state().snapshot.renewal,'cancelled')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)

    def test_rc_deleted_payer_rechecked(self):
        self.prepare_rc()
        self.purchase(sku='family_s',end=int(time.time()*1000)+1000)
        self.request([2])
        self.wait_end()
        self.period('family_s', start=int(time.time()*1000)-1)
        self.deliver('RENEWAL')
        self.c.execute('UPDATE families SET created_by_user_id=2 WHERE id=10')
        self.hook=lambda:self.c.execute('DELETE FROM users WHERE id=1')
        self.assertEqual(self.process(),'retry')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)
        self.c.execute("UPDATE billing_events SET next_attempt_at=now() WHERE processing_status='retry'")
        self.assertEqual(self.process(),'processed')
        self.assertTrue(self.grant(2).plus)
        self.assertEqual(self.one('SELECT status FROM billing_accounts'),'detached')
