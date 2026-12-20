"""V2 contract fixtures. No provider keys, app data or external network."""
import asyncio
from dataclasses import replace
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx

import revenuecat_adapter as rc
from billing_ledger import Source


def settings():
    return dict(FCA_ENVIRONMENT='development', FCA_REVENUECAT_DEVELOPMENT_PROJECT_ID='projExample',
                FCA_REVENUECAT_DEVELOPMENT_V2_SECRET='synthetic-only-' + uuid4().hex)


def sample(payer, store='app_store', periods=1, ref='subA'):
    # P24: 12 consecutive five-minute periods, latest store ID differs from root.
    start = int(time.time() * 1000) - (periods - 1) * 300000 - 30000
    txs = [dict(object='subscription_transaction', id=f'{ref}.{i}',
                purchased_at=start + i * 300000, product_store_identifier='personal',
                expiration_date=start + (i+1)*300000, effective_expiration_date=start + (i+1)*300000)
           for i in range(periods)]
    last = txs[-1]
    sub = dict(object='subscription', id=ref, store=store, environment='sandbox',
               original_customer_id=str(payer), customer_id=str(payer), ownership='purchased',
               product_id='prodA' if store == 'app_store' else 'prodG', starts_at=start,
               current_period_starts_at=last['purchased_at'], current_period_ends_at=last['expiration_date'],
               ends_at=last['expiration_date'], store_subscription_identifier=last['id'],
               status='active', auto_renewal_status='will_renew', gives_access=True, pending_payment=False)
    return sub, txs


def page(req, items, more=False):
    path = req.url.path
    return httpx.Response(200, json=dict(object='list', url=path, items=items,
                          next_page=path+'?starting_after='+items[-1]['id'] if more else None))


class Adapter(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = settings()
        self.a, self.g, self.payer = uuid4(), uuid4(), uuid4()
        self.products = [('prodA', 'app_store', 'personal', None, self.a),
                         ('prodG', 'play_store', 'personal', 'monthly', self.g)]
        self.client = rc.RevenueCat(self.products, environ=self.env)
        self.key = Source('sandbox', 'app_store', 'stable-root', self.payer)
        self.anchor = rc.Anchor(self.key, 'subA.0', 'subA')
        self.owner = rc.Account('development', self.payer, False, (self.anchor,))
        self.sub, self.txs = sample(self.payer, periods=12)
        self.calls = []

    def serve(self, req):
        self.assertEqual(req.method, 'GET')
        self.assertEqual(req.url.host, 'api.revenuecat.com')
        self.assertTrue(req.url.path.startswith('/v2/projects/projExample/'))
        self.assertTrue(req.headers['authorization'].startswith('Bearer synthetic-only-'))
        self.calls.append(req.url.path)
        if req.url.path.endswith('/subscriptions'):
            self.assertEqual(req.url.params['environment'], 'sandbox')
            self.assertIn(str(self.payer), req.url.path)
            return page(req, [self.sub])
        self.assertTrue(req.url.path.endswith('/subscriptions/subA/transactions'))
        if 'starting_after' in req.url.params:
            self.assertEqual(req.url.params['starting_after'], 'subA.3')
            return page(req, self.txs[4:])
        return page(req, self.txs[:4], True)

    async def read(self, handler=None, **kwargs):
        return await self.client.read(self.owner, transport=httpx.MockTransport(handler or self.serve), **kwargs)

    async def test_p24_alias_and_history(self):
        self.sub['original_customer_id'] = 'historical-alias'
        result, = await self.read()
        self.assertTrue(result.historical_identity_differs)
        self.assertEqual(result.source, self.key)
        self.assertEqual([p.transaction for p in result.purchases], [f'subA.{i}' for i in range(12)])
        self.assertEqual(result.snapshot.product_id, self.a)
        self.assertEqual(result.snapshot.access, 'active')
        self.assertEqual(result.snapshot.until, result.purchases[-1].expires_at)
        self.assertEqual(len(self.calls), 3)
        self.assertNotIn('historical-alias', repr(result))

    async def test_p08_two_independent_stores(self):
        g, txs = sample(self.payer, 'play_store', ref='subG')
        txs[0]['product_store_identifier'] = 'personal:monthly'
        google = rc.Anchor(replace(self.key, store='play_store'), 'subG.0')
        def serve(req):
            if req.url.path.endswith('/subscriptions'):
                self.assertEqual(req.url.params['environment'], 'sandbox')
                if 'starting_after' in req.url.params:
                    return page(req, [g])
                return page(req, [self.sub], True)
            if '/subG/' in req.url.path:
                return page(req, txs)
            return self.serve(req)
        apple, play = await self.read(serve, verified_new=(google,))
        self.assertEqual([apple.source, play.source], [self.key, google.source])
        self.assertEqual([apple.snapshot.product_id, play.snapshot.product_id], [self.a, self.g])

    async def test_failed_last_page_never_returns_prefix(self):
        for status, code in ((429,'rate_limit'), (503,'retry'), (401,'rejected'), (302,'rejected')):
            def serve(req):
                if 'starting_after' in req.url.params:
                    return httpx.Response(status, headers={'Retry-After':'31'}, text='private')
                return self.serve(req)
            with self.assertRaises(rc.Unavailable) as cm:
                await self.read(serve)
            self.assertEqual(str(cm.exception), code)
            self.assertEqual(cm.exception.retry_after, 31 if status == 429 else None)

    async def test_timeout_and_total_deadline(self):
        def fail(req):
            raise httpx.ReadTimeout('private')
        async def slow(req):
            await asyncio.sleep(1)
        for handler in (fail, slow):
            with patch.object(rc, '_DEADLINE', .02), self.assertRaisesRegex(rc.Unavailable, 'timeout') as cm:
                await self.read(handler)
            self.assertIsNone(cm.exception.__context__)

    async def test_wrong_scope_and_transfer(self):
        for field, value in (('environment','production'), ('customer_id',str(uuid4())),
                             ('ownership','family_shared'), ('store','play_store'), ('ownership','assigned')):
            with self.subTest(field=field), patch.dict(self.sub, {field:value, 'aliases':[str(self.payer)]}):
                with self.assertRaisesRegex(rc.Unavailable, 'scope'):
                    await self.read()
        self.assertTrue(all(path.endswith('/subscriptions') for path in self.calls))

    async def test_restore_or_alias_does_not_bind(self):
        self.owner = replace(self.owner, anchors=())
        self.sub['original_customer_id'] = 'old'
        self.sub['aliases'] = [str(self.payer)]
        with self.assertRaisesRegex(rc.Unavailable, 'ownership'):
            await self.read()

    async def test_replacement_needs_independent_evidence(self):
        self.owner = replace(self.owner, anchors=(replace(self.anchor, subscription='prior'),))
        with self.assertRaisesRegex(rc.Unavailable, 'chain'):
            await self.read()
        self.owner = replace(self.owner, anchors=(replace(self.anchor, transaction='prior'),))
        with self.assertRaisesRegex(rc.Unavailable, 'ownership'):
            await self.read()

    async def test_detached_existing_only(self):
        self.owner = replace(self.owner, detached=True, anchors=())
        with self.assertRaisesRegex(rc.Unavailable, 'scope'):
            await self.read(verified_new=(self.anchor,))
        self.assertFalse(self.calls)
        self.owner = replace(self.owner, anchors=(self.anchor,))
        self.assertEqual((await self.read())[0].source, self.key)

    async def test_unknown_or_conflicting_products(self):
        with patch.dict(self.sub, product_id='other'), self.assertRaisesRegex(rc.Unavailable, 'catalog'):
            await self.read()
        self.txs[1]['product_store_identifier'] = 'different'
        with self.assertRaisesRegex(rc.Unavailable, 'catalog'):
            await self.read()
        with self.assertRaisesRegex(rc.Unavailable, 'ambiguous_catalog'):
            rc.RevenueCat(self.products + [('new','play_store','personal','other',uuid4())], environ=self.env)

    async def test_transaction_scope_and_dates(self):
        for changes in (dict(environment='production'), dict(subscription_id='foreign'),
                        dict(store='play_store'), dict(customer_id=str(uuid4())),
                        dict(project_id='other')):
            with patch.dict(self.txs[1], changes), self.assertRaisesRegex(rc.Unavailable, 'scope'):
                await self.read()
        with patch.dict(self.txs[1], expiration_date=self.txs[1]['purchased_at']):
            with self.assertRaisesRegex(rc.Unavailable, 'invalid_response'):
                await self.read()

    async def test_expiration_and_cancellation(self):
        self.sub['auto_renewal_status'] = 'will_not_renew'
        active, = await self.read()
        self.assertEqual((active.snapshot.access, active.snapshot.renewal), ('active', 'cancelled'))
        for tx in self.txs:
            for field in ('purchased_at','expiration_date','effective_expiration_date'):
                tx[field] -= 3600000
        for field in ('starts_at','current_period_starts_at','current_period_ends_at','ends_at'):
            self.sub[field] -= 3600000
        self.sub.update(status='expired', gives_access=False)
        expired, = await self.read()
        self.assertEqual(expired.snapshot.access, 'expired')
        self.assertEqual(expired.snapshot.until, expired.purchases[-1].expires_at)

    async def test_replacement_with_separate_verified_root_retains_both(self):
        new, txs = sample(self.payer, ref='new')
        other = rc.Anchor(replace(self.key, chain='independent'), 'new.0', 'new')
        def serve(req):
            if req.url.path.endswith('/subscriptions'):
                return page(req, [self.sub, new])
            if '/new/' in req.url.path:
                return page(req, txs)
            return self.serve(req)
        with self.assertRaisesRegex(rc.Unavailable, 'ownership'):
            await self.read(serve)
        results = await self.read(serve, verified_new=(other,))
        self.assertEqual([r.source.chain for r in results], ['stable-root', 'independent'])

    async def test_project_and_credential_isolation(self):
        with patch.dict(self.sub, project_id='different'), self.assertRaisesRegex(rc.Unavailable, 'scope'):
            await self.read()
        with patch.dict(self.env, FCA_REVENUECAT_PRODUCTION_PROJECT_ID='projExample'):
            with self.assertRaisesRegex(rc.Unavailable, 'configuration'):
                rc.RevenueCat(self.products, environ=self.env)

    async def test_stream_failure_releases_response(self):
        closed = []
        class Broken(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"private":'
                raise httpx.ReadError('private')
            async def aclose(self):
                closed.append(True)
        with self.assertRaisesRegex(rc.Unavailable, 'transport') as cm:
            await self.read(lambda req: httpx.Response(200, stream=Broken()))
        self.assertEqual(closed, [True])
        self.assertIsNone(cm.exception.__context__)

    async def test_pagination_poisoning_and_duplicates(self):
        for link in ['https://foreign.invalid/','/v2/projects/other/', '?starting_after=x',
                     '?starting_after=subA&environment=production']:
            def serve(req):
                return httpx.Response(200, json=dict(object='list', url=req.url.path, items=[self.sub],
                    next_page=req.url.path+link if link.startswith('?') else link))
            with self.assertRaises(rc.Unavailable):
                await self.read(serve)
        self.txs.insert(4, self.txs[3].copy())
        with self.assertRaisesRegex(rc.Unavailable, 'duplicate'):
            await self.read()

    async def test_resource_limits(self):
        with patch.object(rc, '_MAX_PAGES', 2), self.assertRaisesRegex(rc.Unavailable, 'limit'):
            await self.read()
        self.assertEqual(len(self.calls), 2)
        with self.assertRaisesRegex(rc.Unavailable, 'limit'):
            await self.read(lambda req: httpx.Response(200, content=b' '*(rc._MAX_BYTES+1)))

    async def test_missing_history_and_bad_json(self):
        with self.assertRaisesRegex(rc.Unavailable, 'incomplete'):
            await self.read(lambda req: page(req, []))
        self.txs.pop()
        with self.assertRaisesRegex(rc.Unavailable, 'incomplete'):
            await self.read()
        for data in (b'{"object":"list","object":"list"}', b'private'):
            with self.assertRaisesRegex(rc.Unavailable, 'invalid_response'):
                await self.read(lambda req: httpx.Response(200, content=data))

    async def test_grace_pending_and_adjustments_require_review(self):
        for fields in [dict(status='in_grace_period'), dict(pending_payment=True),
                       dict(status='unknown'), dict(gives_access=False),
                       dict(pending_changes={'status':'expired'})]:
            with patch.dict(self.sub, fields):
                self.assertIsNone((await self.read())[0].snapshot)
        self.txs[-1]['effective_expiration_date'] -= 1
        result, = await self.read()
        self.assertIsNone(result.snapshot)
        self.assertEqual(result.adjusted_transactions[0][0], 'subA.11')

    async def test_scheduled_change_is_evidence_only(self):
        family = uuid4()
        self.client = rc.RevenueCat(self.products + [('s','app_store','small',None,family)], environ=self.env)
        self.sub.update(auto_renewal_status='will_change_product', pending_changes={'product':{'id':'s'}})
        result, = await self.read()
        self.assertIsNone(result.snapshot)
        self.assertEqual(result.pending_product, family)
        self.assertTrue(result.gives_access)
        self.assertEqual(result.period_end, result.purchases[-1].expires_at)
        self.sub['pending_changes']['product']['id'] = 'prodG'
        with self.assertRaisesRegex(rc.Unavailable, 'catalog'):
            await self.read()

    async def test_production_cannot_reuse_dev_config_or_source(self):
        self.env['FCA_ENVIRONMENT'] = 'production'
        with self.assertRaises(rc.Unavailable):
            rc.RevenueCat(self.products, environ=self.env)
        self.env.update(FCA_REVENUECAT_PRODUCTION_PROJECT_ID='prodExample',
                        FCA_REVENUECAT_PRODUCTION_V2_SECRET='synthetic-only-credentials')
        self.client = rc.RevenueCat(self.products, environ=self.env)
        with self.assertRaisesRegex(rc.Unavailable, 'scope'):
            await self.read()
        self.assertFalse(self.calls)
        self.owner = replace(self.owner, environment='production', anchors=(
            replace(self.anchor, source=replace(self.key, store_environment='production')),))
        def serve(req):
            self.assertIn('/projects/prodExample/', req.url.path)
            if req.url.path.endswith('/subscriptions'):
                self.assertEqual(req.url.params['environment'], 'production')
                return page(req, [self.sub])
            return page(req, self.txs)
        with self.assertRaisesRegex(rc.Unavailable, 'scope'):
            await self.read(serve)
        self.sub['environment'] = 'production'
        self.assertEqual((await self.read(serve))[0].source.store_environment, 'production')
