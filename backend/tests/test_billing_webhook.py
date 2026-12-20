"""Synthetic V1 signatures, real loopback HTTP and a disposable PostgreSQL 17 DB."""
import hashlib
import hmac
import json
import os
import secrets
import socket
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

import revenuecat_webhook as wh
from test_billing_schema import BillingFixture


def settings():
    return dict(FCA_ENVIRONMENT='development', FCA_BILLING_WEBHOOKS_ENABLED='1',
                FCA_REVENUECAT_DEVELOPMENT_PROJECT_ID='projectLocal',
                FCA_REVENUECAT_DEVELOPMENT_APP_STORE_APP_ID='appleLocal',
                FCA_REVENUECAT_DEVELOPMENT_PLAY_STORE_APP_ID='googleLocal',
                FCA_REVENUECAT_DEVELOPMENT_WEBHOOK_AUTHORIZATION=secrets.token_hex(24),
                FCA_REVENUECAT_DEVELOPMENT_WEBHOOK_SIGNING_SECRET=secrets.token_hex(28))


def event(**changes):
    data = dict(type='RENEWAL', id=str(uuid4()), environment='SANDBOX', store='APP_STORE',
                app_id='appleLocal', app_user_id=str(uuid4()), transaction_id='receipt.12',
                original_transaction_id='root', product_id='personal.monthly',
                purchased_at_ms=1731000000000, expiration_at_ms=1731000300000,
                event_timestamp_ms=1731000000001, renewal_number=12)
    data.update(changes)
    return data


def body(data):
    return json.dumps({'api_version':'1.0', 'event':data}, indent=2).encode()


def headers(raw, signed=None):
    prefix = 'FCA_REVENUECAT_DEVELOPMENT_'
    stamp = str(int(time.time()) if signed is None else signed)
    key = os.environ[prefix+'WEBHOOK_SIGNING_SECRET'].encode()
    signature = hmac.new(key, stamp.encode()+b'.'+raw, hashlib.sha256).hexdigest()
    return [('Content-Type','application/json'), ('Authorization',os.environ[prefix+'WEBHOOK_AUTHORIZATION']),
            ('X-RevenueCat-Webhook-Signature',f't={stamp},v1={signature}')]


def app():
    api = FastAPI()
    api.include_router(wh.router)
    return api


class Security(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, settings()))
        self.enterContext(patch.object(wh, '_requests', 0))
        self.client = self.enterContext(TestClient(app()))
        self.storage = self.enterContext(patch.object(wh, '_pool'))

    def tearDown(self):
        self.storage.assert_not_called()

    def send(self, raw, h=None):
        return self.client.post(wh.PATH, content=raw, headers=h or headers(raw)).status_code

    def test_switch_and_missing_configuration(self):
        raw = body(event())
        with patch.dict(os.environ, FCA_BILLING_WEBHOOKS_ENABLED='0'):
            self.assertEqual(self.send(raw), 404)
        with patch.dict(os.environ, FCA_REVENUECAT_PRODUCTION_PROJECT_ID='projectLocal'):
            self.assertEqual(self.send(raw), 503)

    def test_signature_precedes_json_and_uses_original_bytes(self):
        raw = body(event())
        for bad in [b'{', raw+b' ', json.dumps(json.loads(raw)).encode()]:
            self.assertEqual(self.send(bad, headers(raw)), 401)
        self.assertEqual(self.send(b'{'), 400)
        self.assertEqual(self.send(b'{"event":{},"event":{},"api_version":"1.0"}'), 400)

    def test_missing_duplicate_and_forged_headers(self):
        raw = body(event())
        values = headers(raw)
        for i in (1,2):
            h = values.copy()
            h[i] = (h[i][0], 'fake')
            for invalid in (h, values+[values[i]], values[:i]+values[i+1:]):
                self.assertEqual(self.send(raw, invalid), 401)
        self.assertEqual(self.send(raw, values+[values[0]]), 415)
        self.assertEqual(self.send(raw, values+[('Content-Encoding','gzip')]), 415)

    def test_replay_window(self):
        raw = body(event())
        for delta in (-301, 302):
            self.assertEqual(self.send(raw, headers(raw, int(time.time())+delta)), 401)

    def test_fail_closed_scope(self):
        # Minimal outage grant from the public sample has no environment.
        sample = event(type='TEMPORARY_ENTITLEMENT_GRANT')
        fields = ('event_timestamp_ms','app_user_id','store','type','id','app_id')
        self.assertEqual(self.send(body({k:sample[k] for k in fields})), 403)
        for change in [dict(store='PLAY_STORE'), dict(app_id='unknown'), dict(project_id='wrong'),
                       dict(environment='PRODUCTION'), dict(type='TEMPORARY_ENTITLEMENT_GRANT',environment=None),
                       dict(type='TEST',store=None), dict(type='TRANSFER',app_id=None)]:
            self.assertEqual(self.send(body(event(**change))), 403)

    def test_main_router_requires_explicit_opt_in(self):
        import test_main_identity as startup
        with patch.object(startup.FakeFastAPI, 'include_router') as include:
            startup.load_main_module()
            self.assertFalse(any(c.args[0] is wh.router for c in include.call_args_list))
            startup.load_main_module({'FCA_BILLING_WEBHOOKS_ENABLED':'1'})
            self.assertEqual(sum(c.args[0] is wh.router for c in include.call_args_list), 1)

    def test_size_and_rate(self):
        self.assertEqual(self.send(b'a'*(wh._MAX+1)), 413)
        with patch.object(wh, '_current_window', int(time.monotonic())), patch.object(wh, '_requests', 60):
            with patch.object(wh, 'time') as clock:
                clock.monotonic.return_value = wh._current_window
                self.assertEqual(self.send(body(event())), 429)

    def test_invalid_facts(self):
        for change in (dict(event_timestamp_ms=True), dict(transaction_id='a@example.invalid'),
                       dict(renewal_number=-1), dict(product_id={}), dict(id='')):
            self.assertEqual(self.send(body(event(**change))), 400)

    def test_production_rejects_sandbox_even_with_valid_signature(self):
        cfg = {k.replace('DEVELOPMENT', 'PRODUCTION'):v for k,v in settings().items()}
        cfg['FCA_ENVIRONMENT'] = 'production'
        cfg['FCA_REVENUECAT_PRODUCTION_PROJECT_ID'] = 'anotherProject'
        cfg['FCA_REVENUECAT_PRODUCTION_APP_STORE_APP_ID'] = 'appleProduction'
        cfg['FCA_REVENUECAT_PRODUCTION_PLAY_STORE_APP_ID'] = 'googleProduction'
        with patch.dict(os.environ, cfg):
            raw = body(event(app_id='appleProduction'))
            stamp = str(int(time.time()))
            secret = cfg['FCA_REVENUECAT_PRODUCTION_WEBHOOK_SIGNING_SECRET']
            digest = hmac.new(secret.encode(), stamp.encode()+b'.'+raw, hashlib.sha256).hexdigest()
            self.assertEqual(self.send(raw, [('Content-Type','application/json'),
                ('Authorization', cfg['FCA_REVENUECAT_PRODUCTION_WEBHOOK_AUTHORIZATION']),
                ('X-RevenueCat-Webhook-Signature',f't={stamp},v1={digest}')]), 403)


@contextmanager
def server():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        config = uvicorn.Config(app(), log_config=None, access_log=False, lifespan='off',
                                ws='none', proxy_headers=False)
        worker = uvicorn.Server(config)
        thread = threading.Thread(target=worker.run, kwargs={'sockets':[sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not worker.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError('test server startup')
                time.sleep(.01)
            with httpx.Client(base_url='http://127.0.0.1:'+str(sock.getsockname()[1]),
                              trust_env=False, timeout=6) as client:
                yield client
        finally:
            worker.should_exit = True
            thread.join(5)
            assert not thread.is_alive()


class Receipt(BillingFixture):
    database = 'fca_webhooks_synthetic'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pool = cls.enterClassContext(ConnectionPool(cls.dsn, min_size=1, max_size=5,
            kwargs={'options':'-c role=service_role', 'prepare_threshold':None}))
        cls.enterClassContext(patch.object(wh, '_pool', lambda: cls.pool))
        cls.enterClassContext(patch.dict(os.environ, settings()))
        cls.client = cls.enterClassContext(server())

    def setUp(self):
        self.enterContext(patch.object(wh, '_requests', 0))
        self.c.execute('TRUNCATE billing_events CASCADE')

    def post(self, raw, h=None):
        response = self.client.post(wh.PATH, headers=h or headers(raw), content=raw)
        self.assertEqual(response.content, b'')
        return response.status_code

    def counts(self):
        return self.c.execute("""SELECT (SELECT count(*) FROM billing_events),count(*),
            coalesce(sum(delivery_count),0) FROM billing_deliveries""").fetchone()

    def test_signed_delivery_redaction_and_retry(self):
        data = event(subscriber_attributes={'email':'private@example.invalid'},
                     aliases=['hidden-alias'], original_app_user_id='hidden-original',
                     presented_offering_id='hidden-offering')
        raw = body(data)
        now = int(time.time())
        for stamp in (now, now, now-2):
            self.assertEqual(self.post(raw, headers(raw, stamp)), 200)
        self.assertEqual(self.counts(), (1,2,3))
        row = self.c.execute("""SELECT processing_status, billing_account_id,subscription_id,
            facts,event_at FROM billing_events""").fetchone()
        self.assertEqual(row[:3], ('pending',None,None))
        self.assertEqual(row[3]['identity_ref'], data['app_user_id'])
        self.assertEqual(row[3]['renewal_number'], 12)
        self.assertEqual(round(row[4].timestamp()*1000), data['event_timestamp_ms'])
        self.assertEqual(self.c.execute('SELECT delivery_kind,delivery_count FROM billing_deliveries ORDER BY 1').fetchall(),
                         [('first',2),('retry',1)])
        saved = str(self.c.execute('SELECT * FROM billing_events CROSS JOIN billing_deliveries').fetchall())
        for field in ('subscriber_attributes','private@example','hidden-', 'aliases',
                      'api_version', headers(raw)[1][1], headers(raw)[2][1],
                      os.environ['FCA_REVENUECAT_DEVELOPMENT_WEBHOOK_SIGNING_SECRET']):
            self.assertNotIn(field, saved)
        self.assertEqual(self.c.execute('SELECT count(*) FROM billing_subscriptions').fetchone()[0], 0)
        self.assertEqual(self.c.execute('SELECT count(*) FROM billing_accounts').fetchone()[0], 0)

    def test_real_http_invalid_and_chunked(self):
        raw = body(event())
        h = headers(raw)
        self.assertEqual(self.post(raw+b' ', h), 401)
        self.assertEqual(self.post(raw, h+[h[-1]]), 401)
        self.assertEqual(self.post(raw, h+[h[1]]), 401)
        self.assertEqual(self.post(raw, headers(raw, int(time.time())-310)), 401)
        self.assertEqual(self.post(body(event(environment='PRODUCTION'))), 403)
        self.assertEqual(self.post(b'{'), 400)
        self.assertEqual(self.post(b' '*(wh._MAX+1)), 413)
        self.assertEqual(self.post(iter([b'a'*wh._MAX,b'b']), h), 413)
        self.assertEqual(self.counts(), (0,0,0))

    def test_slow_body(self):
        raw = body(event())
        def stream():
            yield raw[:4]
            time.sleep(.25)
            yield raw[4:]
        with patch.object(wh, '_READ_SECONDS', .05):
            self.assertEqual(self.post(stream(), headers(raw)), 408)
        self.assertEqual(self.counts(), (0,0,0))

    def test_non_business_metadata_does_not_conflict(self):
        data = event()
        self.assertEqual(self.post(body(data)), 200)
        data.update(subscriber_attributes={'email':'redacted@example.invalid'}, aliases=['new'])
        self.assertEqual(self.post(body(data)), 200)
        self.assertEqual(self.counts(), (1,2,2))
        self.assertEqual(self.c.execute('SELECT processing_status FROM billing_events').fetchone(), ('pending',))

    def test_exceptional_events(self):
        test = event(type='TEST', app_user_id='random', app_id='googleLocal', store='PLAY_STORE')
        self.assertEqual(self.post(body(test)), 200)
        self.assertEqual(self.c.execute('SELECT processing_status,facts,store FROM billing_events').fetchone(),
                         ('processed',{},'play_store'))
        temporary = event(type='TEMPORARY_ENTITLEMENT_GRANT')
        for key in ['original_transaction_id','transaction_id','renewal_number']:
            temporary.pop(key)
        self.assertEqual(self.post(body(temporary)), 200)
        temporary.pop('environment')
        self.assertEqual(self.post(body(temporary)), 403)
        self.assertEqual(self.post(body(event(type='TRANSFER'))), 200)
        self.assertEqual(self.c.execute('SELECT processing_status FROM billing_events ORDER BY 1').fetchall(),
                         [('pending',),('processed',),('review',)])
        self.assertEqual(self.counts(), (3,3,3))

    def test_conflict_never_overwrites_original(self):
        data = event()
        self.assertEqual(self.post(body(data)), 200)
        self.c.execute("UPDATE billing_events SET processing_status='leased',lease_token=gen_random_uuid(),lease_until=now()")
        data['transaction_id'] = 'different'
        raw = body(data)
        h = headers(raw)
        for _ in range(2):
            self.assertEqual(self.post(raw, h), 409)
        self.assertEqual(self.counts(), (1,2,3))
        self.assertEqual(self.c.execute("""SELECT processing_status,lease_token,facts->>'transaction_ref'
            FROM billing_events""").fetchone(), ('review',None,'receipt.12'))
        self.assertEqual(self.c.execute("""SELECT delivery_count FROM billing_deliveries
            WHERE delivery_kind='conflict'""").fetchone(), (2,))

    def test_parallel_delivery(self):
        raw = body(event())
        h = headers(raw)
        barrier = threading.Barrier(8)
        def send(_):
            barrier.wait(timeout=5)
            return self.post(raw, h)
        with ThreadPoolExecutor(8) as group:
            self.assertEqual(list(group.map(send, range(8))), [200]*8)
        self.assertEqual(self.counts(), (1,1,8))

    def test_failure_in_delivery_rolls_back_event(self):
        self.c.execute("ALTER TABLE billing_deliveries ADD CONSTRAINT reject_test CHECK(false)")
        raw = body(event())
        try:
            self.assertEqual(self.post(raw), 503)
            self.assertEqual(self.counts(), (0,0,0))
        finally:
            self.c.execute("ALTER TABLE billing_deliveries DROP CONSTRAINT reject_test")
        self.assertEqual(self.post(raw), 200)
        self.assertEqual(self.counts(), (1,1,1))

    def test_lost_response_and_restart(self):
        raw = body(event())
        h = headers(raw)
        # Send the whole request but close before consuming its response.
        with server() as first, socket.create_connection(('127.0.0.1', first.base_url.port), timeout=3) as sock:
            head = (f'POST {wh.PATH} HTTP/1.1\r\nHost: localhost\r\nContent-Length: {len(raw)}\r\n'
                    + ''.join(f'{k}: {v}\r\n' for k,v in h) + '\r\n')
            sock.sendall(head.encode()+raw)
            deadline = time.monotonic()+3
            while self.counts() != (1,1,1):
                self.assertLess(time.monotonic(),deadline)
                time.sleep(.01)
        with ConnectionPool(self.dsn, min_size=1, max_size=1,
                            kwargs={'options':'-c role=service_role'}) as fresh, \
                patch.object(wh, '_pool', lambda: fresh), server() as restarted:
            self.assertEqual(restarted.post(wh.PATH, content=raw, headers=h).status_code, 200)
        self.assertEqual(self.counts(), (1,1,2))
