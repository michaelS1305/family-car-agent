"""Run separately with the Agent PostgreSQL opt-in on a fresh disposable fixture."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import test_agent_postgres as agent


@unittest.skipUnless(agent.ENABLED, 'Requires the disposable Agent cluster')
class PlusProposalChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        agent.AgentPostgresTests.setUpClass()
        cls.addClassCleanup(agent.AgentPostgresTests.tearDownClass)
        c = agent.AgentPostgresTests.conn
        root = Path(__file__).parents[2]/'supabase/manual_migrations'
        c.execute("ALTER TABLE chat_requests ADD COLUMN content_removed_at timestamptz")
        c.execute("SET fca.billing_environment='development'")
        for migration in ('2026120601_chat_ads.sql','2026121801_billing.sql'):
            c.execute((root/migration).read_text())
        c.execute("""UPDATE billing_plus_limits SET enabled=true,daily_messages=400,monthly_messages=6000;
            INSERT INTO billing_products(environment,store_environment,store,store_product_id,plan_code,capacity)
            VALUES('development','sandbox','app_store','synthetic','personal',1)""")

    def test_decisions_under_verified_plus(self):
        from agent_contracts import Decision
        from agent_api import decision
        from fastapi import Response
        from billing_entitlements import resolve
        from billing_ledger import Ledger, Source, Purchase, Snapshot
        from datetime import timedelta
        fixture = agent.AgentPostgresTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        c = fixture.conn
        with c.transaction():
            ledger=Ledger(c,'development')
            payer=ledger.identity(fixture.uid,fixture.auth,create=True)
            key=Source('sandbox','app_store','synthetic',payer)
            product,now=c.execute('SELECT id,clock_timestamp() FROM billing_products').fetchone()
            end=now+timedelta(days=1)
            ledger.record(key,Purchase('initial',product,now,end,now))
            ledger.apply(key,ledger.state(key).version,Snapshot(product,'active','renewing',end,now))
            # The future adapter's binding is a fixture prerequisite.
            c.execute("UPDATE billing_subscriptions SET ownership_status='bound' WHERE id=%s",
                      (ledger.state(key).subscription_id,))
            self.assertTrue(resolve(c,'development',fixture.uid,fixture.auth).plus_quota)
        with patch.dict(os.environ,SMART_AGENT_ENABLED='true',FCA_BILLING_QUOTAS_ENABLED='1'):
            for choice,status in [('approve','completed'),('cancel','cancelled')]:
                proposal=fixture.propose()
                c.execute("""UPDATE chat_requests SET status='completed',completed_at=now()
                    WHERE id=(SELECT origin_request_id FROM chat_action_proposals WHERE proposal_id=%s)""",
                    (proposal['proposal_id'],))
                decision(Decision(request_id=uuid4(),proposal_id=proposal['proposal_id'],
                    revision=proposal['revision'],decision=choice,protocol='agent-proposals-v1'),
                    Response(),fixture.user)
                self.assertEqual(c.execute('SELECT status FROM chat_action_proposals WHERE proposal_id=%s',
                    (proposal['proposal_id'],)).fetchone()[0],status)
                self.assertEqual(c.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],0)
