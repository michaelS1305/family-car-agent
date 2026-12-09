"""Local ASGI only; no accounts, database connections or provider calls."""
import sys
import unittest
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
import ai_consent_api as api
from identity import AuthenticatedSupabaseUser


class ConsentApiTests(unittest.TestCase):
    def setUp(self):
        self.app=FastAPI();self.app.include_router(api.router)
        self.client=TestClient(self.app)
        self.auth=str(uuid4())
        self.body={'state':'granted','notice_version':'openai-1','expected_revision':0,'operation_id':str(uuid4())}

    def authorized(self):
        self.app.dependency_overrides[api.get_authenticated_supabase_user]=lambda:AuthenticatedSupabaseUser(self.auth)

    def test_read_and_write_require_authentication(self):
        self.assertEqual(self.client.get('/api/chat/ai-consent').status_code,401)
        self.assertEqual(self.client.post('/api/chat/ai-consent',json=self.body).status_code,401)

    def test_account_comes_from_verified_identity_not_payload(self):
        self.authorized()
        with patch.dict(sys.modules,{'database':SimpleNamespace(pool='synthetic')}), \
             patch.object(api.ai_consent,'change',return_value={'state':'granted'}) as change:
            response=self.client.post('/api/chat/ai-consent',json=self.body)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers['cache-control'],'no-store')
            self.assertEqual(change.call_args.args[:2],('synthetic',self.auth))
            self.assertEqual(self.client.post('/api/chat/ai-consent',json={**self.body,'auth_user_id':str(uuid4())}).status_code,422)
            self.assertEqual(change.call_count,1)

    def test_conflict_and_unavailable_are_not_successful_withdrawals(self):
        self.authorized()
        for error,status in [(ValueError('AI_CONSENT_REVISION_CONFLICT'),409),(RuntimeError('private-sentinel'),503)]:
            with patch.dict(sys.modules,{'database':SimpleNamespace(pool='synthetic')}),patch.object(api.ai_consent,'change',side_effect=error):
                response=self.client.post('/api/chat/ai-consent',json={**self.body,'state':'revoked'})
                self.assertEqual(response.status_code,status)
                self.assertEqual(response.headers['cache-control'],'no-store')
                self.assertNotIn('private-sentinel',response.text)

    def test_unknown_explanation_version_rejected(self):
        self.authorized()
        self.assertEqual(self.client.post('/api/chat/ai-consent',json={**self.body,'notice_version':'future'}).status_code,422)
