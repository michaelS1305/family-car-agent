"""Real HTTP against the isolated Notices fixture. Only external identities/V2 are simulated."""
from concurrent.futures import ThreadPoolExecutor
import os
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import Header, HTTPException
import billing_api as api
from identity import AuthenticatedSupabaseUser
import test_billing_webhook as web


class ApiCases:
    def test_api_preexisting_receipt_cannot_bind(self):
        self.http_setup()
        self.period(intent=False)
        self.call('purchases',dict(product_id=str(self.products[1])))
        self.deliver('INITIAL_PURCHASE')
        self.assertEqual(self.process(),'review')
        self.assertFalse(self.call('status')['plus'])
        self.assertIsNone(self.state())

    def test_api_family_purchase_and_manager_race(self):
        import time
        self.http_setup()
        op=self.call('purchases',dict(product_id=str(self.products[3])))
        self.period('family_s',intent=False,start=int(time.time()*1000))
        self.deliver('INITIAL_PURCHASE')
        self.hook=lambda:self.c.execute('UPDATE families SET created_by_user_id=2 WHERE id=10')
        self.assertEqual(self.process(),'review')
        self.assertIsNone(self.state())
        self.assertIsNone(self.call('family',uid=2)['period'])
        self.assertNotEqual(self.call('operations/'+op['id'])['status'],'completed')

    def test_api_personal_upgrade(self):
        self.http_setup()
        self.buy_http()
        source=self.call('status')['sources'][0]
        data=dict(source_id=source['id'],version=source['version'],members=[],product_id=str(self.products[3]))
        key=uuid4()
        op=self.call('changes',data,key=key)
        self.assertEqual(self.call('changes',data,key=key),op)
        path='changes/'+op['id']+'/approve'
        authorized=self.call(path,dict(version=op['version']))
        self.assertEqual(authorized['status'],'authorized')
        self.assertEqual(self.call(path,dict(version=authorized['version'],dispatch=True))['status'],'store_pending')
        self.assertEqual(self.call('operations/'+op['id']+'/sync',{})['status'],'verifying')
        import time
        self.period('family_s',start=int(time.time()*1000))
        self.deliver('PRODUCT_CHANGE')
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.call('operations/'+op['id'])['status'],'completed')
        self.assertFalse(self.call('status')['plus'])
        self.assertEqual(self.call('family')['period']['seats'],[])

    def test_api_distinct_keys_and_wrong_store(self):
        self.http_setup()
        def purchase(_):
            return self.http.post(api.PREFIX+'/purchases',json={'product_id':str(self.products[1])},
                headers={'Authorization':'Bearer test1','Idempotency-Key':str(uuid4())}).status_code
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(purchase,range(2))),[200,409])
        self.period(store='play_store',intent=False)
        self.deliver('INITIAL_PURCHASE')
        self.assertEqual(self.process(),'review')
        self.assertFalse(self.call('status')['plus'])
        self.assertEqual(self.calls,[])

    def http_setup(self):
        self.prepare_rc()
        self.enterContext(patch.dict(os.environ,FCA_BILLING_API_ENABLED='1',
            FCA_BILLING_PROCESSING_ENABLED='1',FCA_BILLING_SALES_ENABLED='1'))
        self.enterContext(patch.object(api,'_pool',lambda:self.pool))
        self.enterContext(patch.object(web.wh,'_requests',0))
        self.c.execute('UPDATE billing_products SET enabled=true')
        self.addCleanup(self.c.execute,'UPDATE billing_products SET enabled=false')
        self.refs={u:str(ref) for u,ref in self.c.execute('SELECT id,member_public_id FROM users')}
        def principal(authorization:str=Header(default='')):
            for uid,(_,auth) in self.actors.items():
                if authorization=='Bearer test'+str(uid):
                    return AuthenticatedSupabaseUser(str(auth))
            raise HTTPException(401)
        app=web.app()
        app.include_router(api.router)
        app.add_middleware(api.PrivateBilling)
        app.dependency_overrides[api.get_authenticated_supabase_user]=principal
        with patch.object(web,'app',lambda:app):
            self.http=self.enterContext(web.server())

    def call(self,path,data=None,*,uid=1,key=None,code=200,method=None):
        headers={'Authorization':'Bearer test'+str(uid),'Idempotency-Key':str(key or uuid4())}
        r=self.http.request(method or ('GET' if data is None else 'POST'),api.PREFIX+'/'+path,
                            headers=headers,json=data)
        self.assertEqual(r.status_code,code,(path,r.status_code))
        self.assertIn('no-store',r.headers['cache-control'])
        return r.json()

    def buy_http(self,early=True):
        key=uuid4()
        pid=str(self.products[1])
        op=self.call('purchases',dict(product_id=pid),key=key)
        path='operations/'+op['id']
        self.assertEqual(op['status'],'store_pending')
        self.assertFalse(self.call('status')['plus'])
        if not early:
            self.assertEqual(self.call(path+'/sync',{})['status'],'verifying')
        import time
        _,tx=self.period(start=int(time.time()*1000),intent=False)
        data=web.body(web.event(type='INITIAL_PURCHASE',app_user_id=str(self.key.provider_user_id),
            product_id='personal',transaction_id=tx['id'],original_transaction_id='cycle',
            purchased_at_ms=tx['purchased_at'],expiration_at_ms=tx['expiration_date'],
            event_timestamp_ms=tx['purchased_at']))
        self.assertEqual(self.http.post(web.wh.PATH,headers=web.headers(data),content=data).status_code,200)
        self.assertFalse(self.call('status')['plus'])
        self.assertEqual(self.process(),'processed')
        self.assertEqual(self.call(path+'/sync',{})['status'],'completed')
        self.assertEqual(self.call('purchases',dict(product_id=pid),key=key)['id'],op['id'])
        self.assertTrue(self.call('status')['personal'])
        self.assertEqual(len(self.calls),2)
        return path

    def test_api_early_and_restore(self):
        self.http_setup()
        path=self.buy_http()
        self.call(path,uid=2,code=404)
        self.call(path+'/sync',{},uid=2,code=404)
        sid=self.call('status')['sources'][0]['id']
        data=dict(store='app_store',source_id=sid)
        self.call('restore',data,uid=2,code=404)
        self.call('restore',dict(data,store='play_store'),code=404)
        self.assertEqual(self.call('restore',dict(store='app_store'),uid=2)['status'],'review_required')
        self.assertFalse(self.call('status',uid=2)['plus'])
        key=uuid4()
        with patch.dict(os.environ,FCA_BILLING_SALES_ENABLED='0'):
            self.call('purchases',dict(product_id=str(self.products[1])),uid=8,code=403)
            self.call('purchases',dict(product_id=str(self.products[1])),code=403)
            op=self.call('restore',data,key=key)
            self.assertEqual(op,self.call('restore',data,key=key))
            self.assertEqual(self.process(True,lambda req:httpx.Response(503)),'retry')
            self.assertEqual(self.call('operations/'+op['id'])['status'],'verifying')
            self.assertTrue(self.call('status')['plus'])
            self.c.execute('UPDATE billing_subscriptions SET next_reconcile_at=now()')
            self.assertEqual(self.process(True),'processed')
            self.assertEqual(self.call('operations/'+op['id'])['status'],'completed')

    def test_api_callback_first_and_deleted(self):
        self.http_setup()
        path=self.buy_http(False)
        self.c.execute('UPDATE families SET created_by_user_id=2 WHERE id=10')
        self.c.execute('DELETE FROM users WHERE id=1')
        self.call(path,code=403)
        self.call('account',{},code=403)
        self.assertEqual(self.one('SELECT status FROM billing_accounts'),'detached')

    def test_api_identity_catalog_and_parallel(self):
        self.http_setup()
        self.call('status',uid=99,code=401)
        self.assertFalse(self.call('status',uid=2)['plus'])
        self.assertEqual(self.one('SELECT count(*) FROM billing_accounts WHERE user_id=2'),0)
        with ThreadPoolExecutor(2) as pool:
            ids=list(pool.map(lambda _:self.call('account',{},uid=2),range(2)))
        self.assertEqual(ids[0],ids[1])
        self.assertNotEqual(ids[0],self.call('account',{}))
        self.assertNotIn('app_user_id',self.call('status',uid=2))
        p=dict(product_id=str(self.products[1]))
        self.call('purchases',dict(p,user_id=1,capacity=5),code=422)
        self.call('purchases',dict(product_id=str(self.products[3])),uid=2,code=403)
        self.assertEqual(len(self.call('catalog?store=app_store')['products']),4)
        self.c.execute("UPDATE billing_products SET enabled=false WHERE id=%s",(self.products[5],))
        self.call('purchases',dict(product_id=str(self.products[5])),code=409)
        self.assertEqual(len(self.call('catalog?store=play_store')['products']),4)
        key=uuid4()
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda _:self.call('purchases',p,key=key),range(2)))
        self.assertEqual(results[0],results[1])
        self.call('purchases',dict(product_id=str(self.products[3])),key=key,code=409)
        self.call('purchases',p,code=409)
        self.assertEqual(self.one('SELECT count(*) FROM billing_operations'),1)
        self.assertFalse(self.call('status')['plus'])
        self.assertFalse(self.calls)

    def test_api_family_permissions(self):
        self.http_setup()
        self.start()
        self.call('family',uid=2,code=403)
        def choice(ref):
            period=self.call('family')['period']
            return dict(source_id=period['source_id'],version=period['version'],members=[self.refs[ref]])
        seat=choice(2)
        key=uuid4()
        self.call('family/seats',seat,uid=2,code=403)
        self.call('family/seats',dict(seat,members=seat['members']*2),code=409)
        self.c.execute('UPDATE users SET family_id=20 WHERE id=9')
        self.call('family/seats',choice(9),code=409)
        op=self.call('family/seats',seat,key=key)
        self.assertEqual(op,self.call('family/seats',seat,key=key))
        self.assertTrue(self.call('status',uid=2)['family'])
        self.call('purchases',dict(product_id=str(self.products[1])),uid=2,code=409)
        self.call('family/seats',dict(seat,members=[self.refs[3]]),code=409)
        self.call('family/next-period',choice(4),method='PUT')
        self.assertEqual(self.call('family')['period']['selected'],[self.refs[4]])
        self.assertFalse(self.call('status',uid=4)['plus'])
        self.c.execute('UPDATE families SET created_by_user_id=2 WHERE id=10')
        self.c.execute('UPDATE users SET family_id=NULL WHERE id=1')
        self.call('family',code=403)
        p=self.call('family',uid=2)['period']
        data=dict(source_id=p['source_id'],version=p['version'],members=[],product_id=str(self.products[5]))
        req=self.call('changes',data,uid=2)
        self.assertEqual(req['status'],'awaiting_payer')
        item='changes/'+req['id']
        view=self.call('operations/'+req['id'])
        self.assertNotIn('members',view)
        self.assertNotIn('family_id',view)
        self.call(item+'/approve',dict(version=view['version']),uid=2,code=404)
        approved=self.call(item+'/approve',dict(version=view['version']))
        self.assertEqual(approved['status'],'authorized')
        self.assertEqual(self.call(item+'/approve',dict(version=approved['version'],dispatch=True))['status'],'store_pending')
        self.call(item+'/cancel',dict(version=approved['version']),uid=2,code=409)

    def test_api_cancel_decline_replace_expiry(self):
        self.http_setup()
        self.start()
        def request():
            p=self.call('family')['period']
            return self.call('changes',dict(source_id=p['source_id'],version=p['version'],
                members=[],product_id=str(self.products[5])))
        for action in ('cancel','decline'):
            op=request()
            self.assertEqual(self.call('changes/'+op['id']+'/'+action,
                                       dict(version=op['version']))['status'],'cancelled')
        op=request()
        self.c.execute("""UPDATE billing_operations SET created_at=now()-interval '25 hours',
            expires_at=now()-interval '1 hour' WHERE id=%s""",(op['id'],))
        self.assertEqual(self.call('changes/'+op['id']+'/approve',dict(version=op['version']))['status'],'expired')
        op=request()
        self.c.execute('UPDATE families SET created_by_user_id=2 WHERE id=10')
        self.assertEqual(self.call('changes/'+op['id']+'/approve',dict(version=op['version']))['status'],'cancelled')
