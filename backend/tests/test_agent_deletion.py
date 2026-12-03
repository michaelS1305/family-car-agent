"""Real existing deletion orchestration with the corrected proposal migration."""
import os
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from tests import test_account_deletion as fixtures
import account_deletion

@unittest.skipUnless((os.environ.get('AI_TEST_DATABASE_URL') or os.environ.get('GEMINI_TEST_DATABASE_URL')), 'Disposable local PostgreSQL required')
class AgentDeletionTests(unittest.TestCase):
    connection=fixtures.AccountDeletionPostgresTests.connection
    drop_schema=fixtures.AccountDeletionPostgresTests.drop_schema
    query=fixtures.AccountDeletionPostgresTests.query
    person=fixtures.AccountDeletionPostgresTests.person
    request=fixtures.AccountDeletionPostgresTests.request
    delete=fixtures.AccountDeletionPostgresTests.delete

    def setUp(self):
        fixtures.AccountDeletionPostgresTests.setUp(self)
        self.query("""ALTER TABLE chat_tool_actions ADD COLUMN action_type text,
            ADD CONSTRAINT chat_tool_actions_type_check CHECK(action_type IN ('create_reservation','update_reservation','cancel_reservation'));""")
        # Same reviewed migration, namespace substitution only for the existing
        # isolated fixture. The dedicated suite applies it verbatim to public.
        sql=(Path(__file__).parents[2]/'supabase/manual_migrations/2026112901_agent_proposals.sql').read_text()
        self.query(sql.replace('public.',self.schema+'.').replace('BEGIN;','').replace('COMMIT;',''))

    def evidence(self, person):
        origin=self.request(person[1]); decision=self.request(person[1]); proposal=uuid4()
        self.query("""INSERT INTO chat_action_proposals(proposal_id,user_id,family_id,origin_request_id,revision,action_type,
            arguments,target_snapshot,presentation,reference_at,created_at,expires_at,status,terminal_at)
            VALUES(%s,%s,%s,%s,1,'create_reservation','{}','{}','{}',now(),now(),now()+interval '10 minutes','completed',now())""",
            (proposal,person[1],self.family,origin))
        self.query("INSERT INTO chat_tool_actions(chat_request_id,action_type,proposal_id) VALUES(%s,'create_reservation',%s)",(decision,proposal))
        self.query("INSERT INTO chat_context(user_id,family_id) VALUES(%s,%s)",(person[1],self.family))
        self.query("UPDATE chat_requests SET status='completed' WHERE id IN (%s,%s)",(origin,decision))
        return proposal

    def test_real_worker_account_cleanup_preserves_other_member_evidence(self):
        member=self.person(self.family); self.evidence(member); other=self.evidence(self.creator)
        self.assertTrue(self.delete(member))
        self.assertEqual(self.query('SELECT proposal_id FROM chat_action_proposals'),[(other,)])
        self.assertEqual(self.query('SELECT proposal_id FROM chat_tool_actions'),[(other,)])
        self.assertEqual(self.query('SELECT user_id FROM chat_context'),[(self.creator[1],)])

    def test_real_worker_last_family_cleanup_and_rollback(self):
        proposal=self.evidence(self.creator)
        account_deletion.confirm(self.pool,self.creator[0])
        with patch.object(account_deletion,'_checkpoint_vehicle_identity',side_effect=RuntimeError('injected')):
            with self.assertRaises(RuntimeError):account_deletion.cleanup(self.pool,self.creator[0])
        self.assertEqual(self.query('SELECT proposal_id FROM chat_tool_actions'),[(proposal,)])
        self.assertEqual(self.query('SELECT count(*) FROM chat_requests'),[(2,)])
        self.assertTrue(account_deletion.cleanup(self.pool,self.creator[0]))
        for table in ('chat_tool_actions','chat_action_proposals','chat_context','chat_requests','families','users'):
            self.assertEqual(self.query('SELECT count(*) FROM '+table),[(0,)])
