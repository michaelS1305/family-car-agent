"""PostgreSQL lifecycle cases run through Notices. No real provider."""
from concurrent.futures import ThreadPoolExecutor
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import socket
import select
from uuid import uuid4

import httpx
import psycopg

import billing_processing as bp
import native_push_worker as worker
from tests.test_native_push import CONFIG


def restart_processor():
    """New interpreter, new pool. Interrupt the first pass after durable claim."""
    from psycopg_pool import ConnectionPool
    from tests.test_revenuecat_adapter import page
    dsn, sub, txs, crash = json.load(sys.stdin)
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    if params['host'] != '127.0.0.1' or params['dbname'] != 'fca_notices_synthetic':
        raise RuntimeError('requires local notices fixture')

    def reply(req):
        if crash:
            os._exit(73)
        return page(req, [sub] if req.url.path.endswith('/subscriptions') else txs)

    with ConnectionPool(dsn, min_size=1, max_size=1,
                        kwargs={'options':'-c role=service_role'}) as pool:
        pool.wait()
        async def run():
            async def step():
                return await bp.process_one(pool, transport=httpx.MockTransport(reply))
            first = await step()
            if crash or first is not None:
                raise RuntimeError('unexpected claim before lease expiry')
            with pool.connection() as c:
                delay = c.execute('SELECT extract(epoch FROM lease_until-clock_timestamp()) FROM billing_events').fetchone()[0]
            await asyncio.sleep(max(0, float(delay)))
            if await step() != 'processed' or await step() is not None:
                raise RuntimeError('expected exactly one recovered event')
        asyncio.run(run())


class RecoveryCases:
    def test_http_restart_after_lease(self):
        import test_billing_webhook as web
        self.http_setup()
        order = self.call('purchases', dict(product_id=str(self.products[1])))
        sub, tx = self.period(start=int(time.time()*1000), intent=False)
        data = web.body(web.event(type='INITIAL_PURCHASE', app_user_id=sub['customer_id'],
            product_id='personal', transaction_id=tx['id'], original_transaction_id='cycle',
            purchased_at_ms=tx['purchased_at'], expiration_at_ms=tx['expiration_date'],
            event_timestamp_ms=tx['purchased_at']))
        def deliver():
            self.assertEqual(self.http.post(web.wh.PATH, headers=web.headers(data), content=data).status_code, 200)
        deliver()
        env = {k:v for k,v in os.environ.items() if k.upper() in
               ('SYSTEMROOT','PATH','TEMP','TMP','PGPASSWORD','FCA_ENVIRONMENT',
                'FCA_REVENUECAT_DEVELOPMENT_PROJECT_ID','FCA_REVENUECAT_DEVELOPMENT_PRODUCT_IDS',
                'FCA_REVENUECAT_DEVELOPMENT_V2_SECRET')}
        env.update(FCA_BILLING_SALES_ENABLED='0', FCA_BILLING_PROCESSING_ENABLED='1')
        def run(crash):
            child = subprocess.run([sys.executable,'-B','-c',
                'from tests.test_billing_recovery import restart_processor; restart_processor()'],
                cwd=Path(__file__).resolve().parents[1], env=env, timeout=60, text=True,
                input=json.dumps([self.dsn,sub,[tx],crash]))
            self.assertEqual(child.returncode, 73 if crash else 0)
        run(True)
        self.assertTrue(self.one("SELECT processing_status='leased' AND lease_until>now() FROM billing_events"))
        self.assertFalse(self.call('status')['plus'])
        deliver()
        run(False)
        self.assertEqual(self.call('operations/'+order['id']+'/sync',{})['status'],'completed')
        self.assertTrue(self.call('status')['personal'])
        self.assertEqual(self.one("SELECT count(*) FROM billing_events WHERE processing_status='processed' AND attempt_count=2 AND lease_token IS NULL"),1)
        for table in ('billing_events','billing_transactions','billing_subscriptions'):
            self.assertEqual(self.one('SELECT count(*) FROM '+table),1)

    def test_recover_unconfirmed_change(self):
        self.http_setup()
        self.buy_http()
        source=self.call('status')['sources'][0]
        change=dict(source_id=source['id'],version=source['version'],members=[],
                    product_id=str(self.products[3]))
        op=self.call('changes',change)
        path='changes/'+op['id']+'/approve'
        approved=self.call(path,dict(version=op['version']))
        self.call(path,dict(version=approved['version'],dispatch=True))
        self.assertTrue(self.one("SELECT next_reconcile_at<access_until FROM billing_subscriptions"))
        self.c.execute("UPDATE billing_operations SET updated_at=now()-interval '6 minutes' WHERE id=%s",(op['id'],))
        self.c.execute('UPDATE billing_subscriptions SET next_reconcile_at=now()')
        self.assertEqual(self.process(True),'processed')
        self.assertEqual(self.call('operations/'+op['id'])['status'],'review_required')
        self.assertTrue(self.call('status')['personal'])
        self.assertIsNone(self.call('family')['period'])
        self.assertIsNone(self.process(True))
        self.assertEqual(self.call('changes',change,code=409)['detail'],'REVIEW_REQUIRED')

    def test_recover_restore_conflict(self):
        self.http_setup()
        self.buy_http()
        sid=self.call('status')['sources'][0]['id']
        op=self.call('restore',dict(store='app_store',source_id=sid))
        self.provider['cycle'][0]['customer_id']=str(uuid4())
        self.assertEqual(self.process(True),'review')
        path='operations/'+op['id']
        self.assertEqual(self.call(path)['status'],'review_required')
        self.call(path,uid=2,code=404)
        self.assertTrue(self.call('status')['personal'])

    def test_recover_expired_claim_and_alias(self):
        path=self.pending_order()
        sub,_=self.period(start=int(time.time()*1000),intent=False)
        self.hook=self.due
        self.assertEqual(self.process(True),'lost')
        self.assertIsNone(self.state())
        sub['original_customer_id']=str(uuid4())
        with self.session() as family:
            client=bp.rc.RevenueCat.from_catalog(family.ledger)
            owner=bp.rc.account(family.ledger,self.key.provider_user_id)
        created=self.one("SELECT created_at FROM billing_operations")
        with self.assertRaisesRegex(bp.rc.Unavailable,'ownership'):
            asyncio.run(client.read(owner,transport=httpx.MockTransport(self.serve_rc),
                                    purchase=('app_store',self.products[1],created)))
        self.assertEqual(self.process(True),'review')
        self.assertEqual(self.call(path)['status'],'review_required')
        self.assertFalse(self.grant(1).plus)

    def test_recover_exhaust_event(self):
        self.prepare_rc()
        self.period()
        self.deliver('INITIAL_PURCHASE')
        self.c.execute('UPDATE billing_events SET attempt_count=7')
        self.assertEqual(self.process(handler=lambda r:httpx.Response(503)),'review')
        self.assertEqual(self.one("SELECT attempt_count FROM billing_events WHERE processing_status='review'"),8)
        self.assertIsNone(self.process())
        self.assertIsNone(self.state())

    def test_recover_missing_commit_reply(self):
        path=self.pending_order()
        self.period(start=int(time.time()*1000),intent=False)
        params=psycopg.conninfo.conninfo_to_dict(self.dsn)
        self.assertIn(params['host'],('localhost','127.0.0.1'))
        self.assertEqual(params['dbname'],'fca_notices_synthetic')
        port=int(params.get('port',5432))

        def drop_commit(listener):
            # Withhold the final transaction's entire COMMIT
            # reply until the server reports CommandComplete and idle.
            commits=0
            with listener.accept()[0] as client,socket.create_connection(('127.0.0.1',port),5) as db:
                reply=bytearray()
                while True:
                    ready=select.select([client,db],[],[],8)[0]
                    if not ready:
                        raise TimeoutError()
                    for peer in ready:
                        data=peer.recv(65536)
                        if not data:
                            raise EOFError()
                        if peer is client:
                            db.sendall(data)
                            continue
                        reply.extend(data)
                        while len(reply)>=5:
                            n=1+int.from_bytes(reply[1:5],'big')
                            if len(reply)<n:
                                break
                            frame=bytes(reply[:n])
                            del reply[:n]
                            if frame==b'C\x00\x00\x00\x0bCOMMIT\x00':
                                commits+=1
                            if not commits:
                                client.sendall(frame)
                            elif frame==b'Z\x00\x00\x00\x05I':
                                return commits

        import asyncio
        with socket.socket() as listener,ThreadPoolExecutor(1) as executor:
            listener.bind(('127.0.0.1',0))
            listener.settimeout(8)
            listener.listen(1)
            future=executor.submit(drop_commit,listener)
            # Route only the final checkout through the one-shot proxy. A
            # replenishing pool must not try to reconnect to a spent listener.
            class Connections:
                def connection(inner,timeout):
                    if not self.calls:
                        return self.pool.connection(timeout=timeout)
                    return psycopg.connect(self.dsn,host='127.0.0.1',port=listener.getsockname()[1],
                        sslmode='disable',gssencmode='disable',options='-c role=service_role')
            with self.assertRaises(psycopg.OperationalError):
                asyncio.run(bp.process_one(Connections(),scheduled=True,transport=httpx.MockTransport(self.serve_rc)))
            self.assertEqual(future.result(timeout=10),1)
        self.assertEqual(self.call(path)['status'],'completed')
        self.assertTrue(self.call('status')['plus'])
        self.assertIsNone(self.process(True))
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)
        self.assertEqual(len(self.calls),2)

    def pending_order(self,cap=1,callback=False):
        self.http_setup()
        key=uuid4()
        data=dict(product_id=str(self.products[cap]))
        op=self.call('purchases',data,key=key)
        path='operations/'+op['id']
        if callback:
            self.assertEqual(self.call(path+'/sync',{})['status'],'verifying')
        self.assertEqual(self.call('purchases',data,key=key)['id'],op['id'])
        self.assertIsNone(self.process(True))
        self.due()
        return path

    def due(self):
        self.c.execute("""UPDATE billing_operations SET updated_at=clock_timestamp()-interval '6 minutes'
            WHERE operation_type='purchase' AND status IN ('store_pending','verifying')""")

    def test_recover_closed_app_and_late_delivery(self):
        path=self.pending_order(3)
        _,tx=self.period('family_s',start=int(time.time()*1000),intent=False)
        self.hook=lambda:self.assertEqual(self.pool.get_stats()['pool_available'],self.pool.get_stats()['pool_size'])
        self.assertEqual(self.process(True),'processed')
        self.assertEqual(self.call(path)['status'],'completed')
        self.assertEqual(self.call('family')['period']['seats'],[])
        self.assertFalse(self.call('status')['plus'])
        self.deliver('INITIAL_PURCHASE',original_transaction_id=tx['id'])
        self.assertEqual(self.process(),'processed')
        self.assertEqual(len(self.calls),2)
        for table in ('billing_subscriptions','billing_periods','billing_transactions'):
            self.assertEqual(self.one('SELECT count(*) FROM '+table),1)

    def test_recover_timeout_restart_and_contention(self):
        path=self.pending_order(callback=True)
        self.period(start=int(time.time()*1000),intent=False)
        def unavailable(req):
            raise httpx.ReadTimeout('synthetic')
        self.assertEqual(self.process(True,unavailable),'retry')
        self.assertIsNone(self.process(True))
        self.assertFalse(self.call('status')['plus'])
        self.due()
        # A process exited after its durable claim, before the provider call.
        claim=bp._transaction(self.pool,bp._prepare,'development',True)
        self.assertEqual(claim.kind,'DISCOVER')
        self.assertIsNone(self.process(True))
        self.due()
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(lambda _:self.process(True),range(2))),[None,'processed'])
        self.assertTrue(self.call('status')['plus'])
        self.assertEqual(self.call(path)['status'],'completed')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)

    def test_recover_empty_then_late_receipt(self):
        path=self.pending_order()
        for _ in range(8):
            result=self.process(True)
            if result=='review':
                break
            self.assertEqual(result,'retry')
            self.assertIsNone(self.process(True))
            self.due()
        self.assertEqual(self.call(path)['status'],'review_required')
        self.assertFalse(self.call('status')['plus'])
        self.call('purchases',dict(product_id=str(self.products[1])),code=409)
        self.assertIsNone(self.process(True))
        self.period(start=int(time.time()*1000),intent=False)
        self.deliver('INITIAL_PURCHASE')
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.call(path)['status'],'completed')

    def test_recover_ambiguous_sources(self):
        path=self.pending_order()
        for name in ('one','two'):
            self.period(root=name,start=int(time.time()*1000),intent=False)
        self.assertEqual(self.process(True),'review')
        self.assertEqual(self.call(path)['status'],'review_required')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),0)
        self.assertFalse(self.grant(1).plus)

    def test_recover_rate_limit(self):
        path=self.pending_order()
        self.assertEqual(self.process(True,lambda req:httpx.Response(429,headers={'Retry-After':'600'})),'review')
        self.assertIsNone(self.process(True))
        self.assertEqual(self.call(path)['status'],'review_required')
        self.assertFalse(self.grant(1).plus)

    def test_recover_concurrent_receipt(self):
        path=self.pending_order()
        _,tx=self.period(start=int(time.time()*1000),intent=False)
        def compete():
            self.deliver('INITIAL_PURCHASE',original_transaction_id=tx['id'])
            with ThreadPoolExecutor(1) as other:
                self.assertEqual(other.submit(self.process).result(timeout=5),'processed')
        self.hook=compete
        self.assertEqual(self.process(True),'retry')
        self.assertTrue(self.grant(1).plus)
        self.assertEqual(self.call(path)['status'],'completed')
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)

    def test_recover_deleted_payer(self):
        self.prepare_rc()
        self.purchase(sku='family_s',end=int(time.time()*1000)+2500)
        self.request([2,3])
        self.c.execute('UPDATE families SET created_by_user_id=2 WHERE id=10')
        self.install(1)
        self.request([], 'change',5,actor=2)
        claim=self.claim()
        self.remove(1)
        self.assertIsNone(worker.delivery_payload(self,CONFIG,claim))
        self.assertEqual(self.one('SELECT count(*) FROM native_push_events WHERE billing_recipient=1'),0)
        self.assertTrue(self.one("SELECT user_id IS NULL AND status='detached' FROM billing_accounts"))
        self.wait_end()
        self.period('family_s',start=int(time.time()*1000)-1)
        self.assertEqual(self.process(True),'processed')
        self.assertTrue(self.grant(2).plus)
        self.assertTrue(self.grant(3).plus)
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),2)
        with self.session() as f:
            other=f.ledger.identity(*self.actors[4],create=True)
        self.assertNotEqual(other,self.key.provider_user_id)
        self.deliver('RENEWAL',app_user_id=str(other))
        self.assertEqual(self.process(),'review')
        self.assertFalse(self.grant(4).plus)
        self.assertTrue(self.grant(2).plus)

    def test_recover_temporary_replay(self):
        self.prepare_rc()
        self.period('family_s')
        stamp=int(time.time()*1000)-5000
        data=dict(event_timestamp_ms=stamp,expiration_at_ms=stamp+172800000)
        eid=self.deliver('TEMPORARY_ENTITLEMENT_GRANT',**data)
        self.assertEqual(self.process(),'processed')
        row="SELECT ad_hold_until,ad_epoch FROM ad_user_state WHERE user_id=1"
        before=self.c.execute(row).fetchone()
        self.assertEqual(round(before[0].timestamp()*1000),stamp+86400000)
        self.deliver('TEMPORARY_ENTITLEMENT_GRANT',id=eid,**data)
        self.assertIsNone(self.process())
        self.deliver('TEMPORARY_ENTITLEMENT_GRANT',**data)
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.c.execute(row).fetchone(),before)
        self.assertEqual(self.one('SELECT count(*) FROM billing_periods'),0)
        self.assertFalse(self.grant(1).plus_quota)
        self.assertEqual(self.calls,[])

    def test_recover_temporary_with_paid(self):
        self.prepare_rc()
        self.purchase(end=int(time.time()*1000)+2000)
        end=self.grant(1).valid_until
        self.deliver('TEMPORARY_ENTITLEMENT_GRANT',expiration_at_ms=int(time.time()*1000)+3600000)
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.grant(1).valid_until,end)
        self.wait_end()
        self.assertFalse(self.grant(1).plus_quota)
        self.assertEqual(self.one('SELECT count(*) FROM billing_transactions'),1)
