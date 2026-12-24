import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

import operational_checks as ops


class Readiness(unittest.TestCase):
    def setUp(self):
        ops._recent.clear()
        self.addCleanup(ops._recent.clear)

    def test_observations_are_not_guesses(self):
        with patch.object(ops.time,'monotonic',return_value=3) as clock:
            self.assertIsNone(ops.snapshot()['db'])
            ops.observed('pool')
            for kind, transition in [('retry','opened'),('accepted','already_ended'),
                                     ('terminal','returned'),('accepted','redundant_take')]:
                ops.transition(SimpleNamespace(kind=kind,admission_outcome='accepted',transition=transition))
            self.assertTrue(ops.snapshot()['db'])
            self.assertEqual(set(ops.snapshot()['evidence'].values()),{None})
            for value in ('opened','returned'):
                ops.transition(SimpleNamespace(kind='accepted',admission_outcome='accepted',transition=value))
            ops.observed('reservation')
            ops.observed('chat')
            self.assertEqual(set(ops.snapshot()['evidence'].values()),{True})
            clock.return_value=109
            self.assertFalse(ops.snapshot()['db'])
            clock.return_value=304
            self.assertEqual(set(ops.snapshot()['evidence'].values()),{None})
            ops.observed('pool',False)
            self.assertFalse(ops.snapshot()['db'])

    def test_tls_auth_no_pool(self):
        app=FastAPI()
        app.include_router(ops.router)
        path='/internal/v1/readiness'
        with patch.dict(os.environ,FCA_ENVIRONMENT='production',FCA_READINESS_KEY='x'*48):
            with TestClient(app,base_url='https://testserver') as client:
                for auth in [[],[('authorization','x')],[('authorization','Bearer '+'x'*48)]*2]:
                    self.assertEqual(client.get(path,headers=auth).status_code,403)
                headers={'authorization':'Bearer '+'x'*48}
                r=client.get(path,headers=headers)
                self.assertEqual(r.json(),ops.snapshot())
                self.assertIn('no-store',r.headers['cache-control'])
                self.assertEqual(client.get(path+'?a=1',headers=headers).status_code,403)
                os.environ['FCA_ENVIRONMENT']='development'
                self.assertEqual(client.get(path,headers=headers).status_code,403)
                os.environ['FCA_ENVIRONMENT']='production'
            with TestClient(app) as c:
                self.assertEqual(c.get(path,headers=headers).status_code,403)

    def test_development_key_isolated(self):
        app = FastAPI()
        app.include_router(ops.router)
        path = '/internal/v1/readiness'
        self.assertNotIn(path, app.openapi()['paths'])
        with patch.dict(os.environ, {'FCA_ENVIRONMENT':'development',
                                     'FCA_READINESS_KEY_DEVELOPMENT':'d'*48,
                                     'FCA_READINESS_KEY':'p'*48}, clear=True), TestClient(app,base_url='https://testserver') as client:
            def get(key):
                return client.get(path,headers={'Authorization':'Bearer '+key*48})
            self.assertEqual(get('p').status_code,403)
            self.assertIsNone(get('d').json()['db'])
            ops.observed('pool')
            ops.observed('take')
            self.assertEqual(get('d').json(),{'v':1,'db':True,'evidence':{'take':True,'return':None,'reservation':None,'chat':None}})
            os.environ['NATIVE_PUSH_ENVIRONMENT']='prod'
            self.assertEqual(get('d').status_code,403)
            os.environ['FCA_ENVIRONMENT']='production'
            self.assertEqual(get('d').status_code,403)
            self.assertEqual(get('p').status_code,200)
