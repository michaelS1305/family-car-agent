"""No provider I/O. PostgreSQL opt-in targets one disposable local database only."""
import os
import time
import unittest
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import Mock, MagicMock, patch
import ai_consent
import ai_capacity


def decision(state, revision, operation=None):
    return SimpleNamespace(state=state, notice_version=ai_consent.VERSION,
                           expected_revision=revision, operation_id=operation or uuid4())


class ConsentBoundaryTests(unittest.TestCase):
    def test_consent_precedes_budget_reservation(self):
        pool=MagicMock()
        pool.connection.return_value.__enter__.return_value.execute.return_value.fetchone.return_value=(1,)
        with patch.object(ai_capacity,'require_request'),patch.object(ai_consent,'require',side_effect=ai_consent.ConsentRequired), \
             patch.object(ai_capacity.ai_budget,'reserve') as reserve:
            with self.assertRaises(ai_consent.ConsentRequired):ai_capacity.acquire(pool,1,'lease','development',1)
        reserve.assert_not_called()
    def test_new_request_denied_before_request_insert_or_rate_count(self):
        from test_chat_service import load_chat_service, Cursor
        from identity import CurrentUser
        chat=load_chat_service()
        connection=MagicMock()
        connection.transaction.return_value=nullcontext()
        connection.execute.return_value=Cursor(None)
        chat.pool.connection.return_value=nullcontext(connection)
        with patch.object(chat,'require_user'),patch('chat_recovery.enabled',return_value=False), \
             patch('ai_consent.require',side_effect=ai_consent.ConsentRequired):
            with self.assertRaises(chat.ChatError) as error:
                chat._claim_request(CurrentUser(1,'synthetic',2),uuid4(),'synthetic',uuid4(),requires_ai=True)
        self.assertEqual(error.exception.code,'AI_CONSENT_REQUIRED')
        statements=[call.args[0] for call in connection.execute.call_args_list]
        self.assertFalse(any('INSERT' in sql or 'count(*)' in sql for sql in statements))

    def test_completed_response_replays_without_consent_lookup(self):
        from test_chat_service import load_chat_service, Cursor
        from identity import CurrentUser
        chat=load_chat_service();connection=MagicMock()
        connection.transaction.return_value=nullcontext()
        response={'status':'completed'}
        connection.execute.side_effect=lambda sql,*args: Cursor((1,2,'synthetic','completed',response,None,None,False,1) if 'SELECT id, family_id' in sql else None)
        chat.pool.connection.return_value=nullcontext(connection)
        with patch.object(chat,'require_user'),patch('chat_recovery.enabled',return_value=False),patch('ai_consent.require') as gate:
            result=chat._claim_request(CurrentUser(1,'synthetic',2),uuid4(),'synthetic',uuid4(),requires_ai=True)
        self.assertEqual(result,{'outcome':'completed','response':response});gate.assert_not_called()

    def test_no_provider_and_reservation_cancelled_when_dispatch_denied(self):
        provider=Mock()
        with patch.object(ai_capacity,'resolve_environment',return_value='development'), \
             patch.object(ai_capacity,'acquire',return_value=('permit',75)), \
             patch.object(ai_capacity,'finish'), \
             patch.object(ai_capacity.ai_budget,'reservation',return_value=1), \
             patch.object(ai_capacity.ai_budget,'dispatched_on_connection') as dispatched, \
             patch.object(ai_capacity.ai_budget,'finish') as finish, \
             patch.object(ai_consent,'dispatch_guard',side_effect=ai_consent.ConsentRequired):
            with self.assertRaises(ai_consent.ConsentRequired):
                ai_capacity.ProviderCalls(MagicMock(),1,'token','request',time.monotonic())(provider)
            provider.assert_not_called();dispatched.assert_not_called()
            self.assertTrue(any(c.kwargs.get('not_sent') for c in finish.call_args_list))

    def test_gate_failure_before_dispatch_does_not_charge_unknown_usage(self):
        provider=Mock()
        with patch.object(ai_capacity,'resolve_environment',return_value='development'), \
             patch.object(ai_capacity,'acquire',return_value=('permit',75)), \
             patch.object(ai_capacity,'finish') as capacity_finish, \
             patch.object(ai_capacity.ai_budget,'reservation',return_value=1), \
             patch.object(ai_capacity.ai_budget,'finish') as finish, \
             patch.object(ai_consent,'dispatch_guard',side_effect=RuntimeError('unavailable')):
            with self.assertRaises(RuntimeError):
                ai_capacity.ProviderCalls(MagicMock(),1,'token','request',time.monotonic())(provider)
            provider.assert_not_called()
            self.assertTrue(any(c.kwargs.get('not_sent') for c in finish.call_args_list))
            capacity_finish.assert_called_once_with(unittest.mock.ANY,'permit','token',uncertain=False)


@unittest.skipUnless(os.getenv('FCA_CONSENT_LOCAL_POSTGRES')=='1','Explicit disposable local PostgreSQL opt-in required')
class ConsentPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool
        cls.psycopg=psycopg
        dsn='postgresql://micha@127.0.0.1:55489/test_ai_consent'
        cls.conn=psycopg.connect(dsn,autocommit=True,connect_timeout=3)
        assert cls.conn.info.dbname=='test_ai_consent' and cls.conn.info.port==55489 and cls.conn.info.host=='127.0.0.1'
        if not cls.conn.execute("SELECT to_regclass('public.ai_consents')").fetchone()[0]:
            for role in ('anon','authenticated','service_role'):
                if not cls.conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():
                    cls.conn.execute('CREATE ROLE '+role+(' BYPASSRLS' if role=='service_role' else ''))
            cls.conn.execute('''CREATE SCHEMA auth; CREATE TABLE auth.users(id uuid PRIMARY KEY);
                CREATE TABLE users(id integer PRIMARY KEY,auth_user_id uuid REFERENCES auth.users ON DELETE CASCADE);
                CREATE TABLE chat_requests(id integer PRIMARY KEY,user_id integer REFERENCES users ON DELETE CASCADE);
                CREATE TABLE account_deletion_jobs(auth_user_id uuid PRIMARY KEY);
                GRANT USAGE ON SCHEMA public TO anon,authenticated,service_role;''')
            cls.conn.execute((Path(__file__).parents[2]/'supabase/manual_migrations/2026120901_ai_consent.sql').read_text(encoding='utf-8'))
        cls.pool=ConnectionPool(dsn,min_size=1,max_size=5)

    @classmethod
    def tearDownClass(cls):
        cls.pool.close();cls.conn.close()

    def setUp(self):
        self.conn.execute('TRUNCATE auth.users,account_deletion_jobs CASCADE')
        self.auth=uuid4()
        self.conn.execute('INSERT INTO auth.users VALUES(%s)',(self.auth,))
        self.conn.execute('INSERT INTO users VALUES(1,%s)',(self.auth,))
        self.conn.execute('INSERT INTO chat_requests VALUES(1,1)')

    def change(self,state,revision,operation=None):
        return ai_consent.change(self.pool,self.auth,decision(state,revision,operation))

    def test_absence_and_decline_fail_closed_no_backfill(self):
        self.assertEqual(ai_consent.read(self.pool,self.auth)['state'],'undecided')
        with self.assertRaises(ai_consent.ConsentRequired), ai_consent.dispatch_guard(self.pool,1): pass
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_consents').fetchone()[0],0)
        self.assertFalse(self.change('declined',0)['allowed'])
        with self.assertRaises(ai_consent.ConsentRequired), ai_consent.dispatch_guard(self.pool,1): pass

    def test_lost_reply_idempotency_and_old_grant_cannot_undo_revoke(self):
        operation=uuid4()
        first=self.change('granted',0,operation)
        self.assertEqual(first,self.change('granted',0,operation))
        self.change('revoked',1)
        self.assertEqual(self.change('granted',0,operation)['state'],'revoked')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_consent_events').fetchone()[0],2)
        with self.assertRaises(ValueError): self.change('granted',0)
        with self.assertRaises(ValueError): self.change('declined',0,operation)

    def test_two_devices_same_revision_only_one_transition(self):
        def submit(state):
            try:return self.change(state,0)['state']
            except ValueError:return 'conflict'
        with ThreadPoolExecutor(2) as threads:
            results=list(threads.map(submit,['granted','declined']))
        self.assertEqual(results.count('conflict'),1)
        self.assertEqual(ai_consent.read(self.pool,self.auth)['revision'],1)

    def test_dispatch_first_revoke_cannot_ack_until_provider_releases(self):
        self.change('granted',0)
        with ThreadPoolExecutor(1) as threads:
            with ai_consent.dispatch_guard(self.pool,1):
                result=threads.submit(self.change,'revoked',1)
                with self.assertRaises(self.psycopg.errors.LockNotAvailable):result.result(timeout=4)
                self.assertTrue(ai_consent.read(self.pool,self.auth)['allowed'])
            self.assertFalse(self.change('revoked',1)['allowed'])
        with self.assertRaises(ai_consent.ConsentRequired),ai_consent.dispatch_guard(self.pool,1): pass

    def test_revoke_first_all_future_provider_calls_denied(self):
        self.change('granted',0);self.change('revoked',1)
        for _ in range(3):
            with self.assertRaises(ai_consent.ConsentRequired),ai_consent.dispatch_guard(self.pool,1): pass
        self.assertEqual(ai_consent.read(self.pool,self.auth)['revision'],2)

    def test_failed_dispatch_transaction_releases_lock(self):
        self.change('granted',0)
        with self.assertRaises(RuntimeError),ai_consent.dispatch_guard(self.pool,1):
            raise RuntimeError('synthetic provider failure')
        self.assertFalse(self.change('revoked',1)['allowed'])

    def test_ledger_commit_and_return_precede_provider_under_two_slot_pool(self):
        from psycopg_pool import ConnectionPool
        self.change('granted',0)
        self.conn.execute('CREATE TABLE IF NOT EXISTS dispatch_evidence(value integer)')
        self.conn.execute('TRUNCATE dispatch_evidence')
        with ConnectionPool('postgresql://micha@127.0.0.1:55489/test_ai_consent',min_size=1,max_size=2) as two:
            def provider(**kwargs):
                # Would time out if the ledger slot were still borrowed.
                with two.connection(timeout=1) as observer:
                    self.assertEqual(observer.execute('SELECT count(*) FROM dispatch_evidence').fetchone()[0],1)
                return 'synthetic'
            with patch.object(ai_capacity,'resolve_environment',return_value='development'), \
                 patch.object(ai_capacity,'acquire',return_value=('permit',75)),patch.object(ai_capacity,'finish'), \
                 patch.object(ai_capacity.ai_budget,'reservation',return_value=1),patch.object(ai_capacity.ai_budget,'finish'), \
                 patch.object(ai_capacity.ai_budget,'dispatched_on_connection',side_effect=lambda conn,_:conn.execute('INSERT INTO dispatch_evidence VALUES(1)')):
                self.assertEqual(ai_capacity.ProviderCalls(two,1,'token','request',time.monotonic())(provider),'synthetic')
        self.assertFalse(self.change('revoked',1)['allowed'])

    def test_version_mismatch_denies_and_account_deletion_cascades_audit(self):
        self.change('granted',0)
        self.conn.execute("UPDATE ai_consents SET notice_version='older' WHERE auth_user_id=%s",(self.auth,))
        with self.assertRaises(ai_consent.ConsentRequired),ai_consent.dispatch_guard(self.pool,1): pass
        self.conn.execute('DELETE FROM auth.users WHERE id=%s',(self.auth,))
        for table in ('ai_consents','ai_consent_events'):
            self.assertEqual(self.conn.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_rls_privileges_and_state_constraint(self):
        for table in ('ai_consents','ai_consent_events'):
            self.assertTrue(self.conn.execute('SELECT relrowsecurity FROM pg_class WHERE oid=%s::regclass',(table,)).fetchone()[0])
            for role in ('anon','authenticated'):
                self.assertFalse(self.conn.execute("SELECT has_table_privilege(%s,%s,'SELECT,INSERT,UPDATE,DELETE')",(role,table)).fetchone()[0])
        with self.assertRaises(self.psycopg.errors.CheckViolation):
            self.conn.execute("INSERT INTO ai_consents(auth_user_id,state) VALUES(%s,'granted')",(self.auth,))

