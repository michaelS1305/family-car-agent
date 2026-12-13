"""Exact migration and real concurrent transactions; fixed disposable local target."""
import os
from pathlib import Path
import unittest
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import ai_consent
import ai_budget
import ai_capacity
from test_ai_usage import response

DSN='postgresql://micha@127.0.0.1:55480/test_ai_budget'


@unittest.skipUnless(os.getenv('FCA_AI_LOCAL_POSTGRES')=='1','Explicit disposable PostgreSQL opt-in required')
class BudgetPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool
        cls.conn=psycopg.connect(DSN,autocommit=True)
        row=cls.conn.execute("SELECT current_database(),current_setting('server_version_num')::integer").fetchone()
        if row[0]!='test_ai_budget' or not 170000<=row[1]<180000 or cls.conn.info.host!='127.0.0.1' or cls.conn.info.port!=55480:
            raise RuntimeError('REFUSING_NON_DISPOSABLE_DATABASE')
        if cls.conn.execute("SELECT to_regclass('public.chat_requests')").fetchone()[0]:
            raise RuntimeError('FRESH_DISPOSABLE_DATABASE_REQUIRED')
        for role in ('anon','authenticated','service_role'):
            if not cls.conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():
                cls.conn.execute('CREATE ROLE '+role+(' BYPASSRLS' if role=='service_role' else ''))
        cls.conn.execute('''CREATE SCHEMA auth; CREATE TABLE auth.users(id uuid PRIMARY KEY);
            CREATE TABLE users(id serial PRIMARY KEY,auth_user_id uuid REFERENCES auth.users);
            CREATE TABLE account_deletion_jobs(auth_user_id uuid PRIMARY KEY);
            CREATE TABLE chat_requests(id bigserial PRIMARY KEY,user_id integer REFERENCES users,
                lease_token uuid,status text,lease_expires_at timestamptz);
            CREATE TABLE gemini_capacity_policies(capacity_pool text PRIMARY KEY,max_concurrency integer,updated_at timestamptz DEFAULT now());
            INSERT INTO gemini_capacity_policies VALUES('gemini-default',50,now());
            CREATE TABLE gemini_call_permits(permit_id uuid PRIMARY KEY,chat_request_id bigint UNIQUE REFERENCES chat_requests ON DELETE RESTRICT,
                attempt_token uuid,capacity_pool text REFERENCES gemini_capacity_policies ON DELETE RESTRICT,
                acquired_at timestamptz,expires_at timestamptz);
            CREATE INDEX gemini_call_permits_pool_expiry_idx ON gemini_call_permits(capacity_pool,expires_at);
            ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO PUBLIC,anon,authenticated,service_role;
            GRANT USAGE ON SCHEMA public TO anon,authenticated,service_role;''')
        migration=(Path(__file__).parents[2]/'supabase/manual_migrations/2026120301_ai_provider_budget.sql').read_text(encoding='utf-8')
        # Prove failure after the renames rolls back the entire exact migration.
        cls.conn.execute('CREATE TABLE ai_budget_policies(conflict integer)')
        try:
            cls.conn.execute(migration)
            raise AssertionError('Expected migration conflict')
        except psycopg.errors.DuplicateTable:
            cls.conn.execute('ROLLBACK')
        if not cls.conn.execute("SELECT to_regclass('public.gemini_call_permits')").fetchone()[0]:
            raise AssertionError('Migration did not roll back')
        cls.conn.execute('DROP TABLE ai_budget_policies')
        cls.conn.execute(migration)
        cls.conn.execute((Path(__file__).parents[2]/'supabase/manual_migrations/2026120901_ai_consent.sql').read_text(encoding='utf-8'))
        cls.pool=ConnectionPool(DSN,min_size=1,max_size=8)

    @classmethod
    def tearDownClass(cls):
        cls.pool.close();cls.conn.close()

    def setUp(self):
        self.conn.execute('TRUNCATE ai_provider_calls,ai_budget_periods,ai_budget_policies,ai_call_permits,chat_requests,users,auth.users,account_deletion_jobs RESTART IDENTITY CASCADE')
        self.conn.execute("INSERT INTO ai_budget_policies VALUES('development',true,3000000000,200,3000,now())")
        identity=uuid4();self.conn.execute('INSERT INTO auth.users VALUES(%s)',(identity,))
        self.user=self.conn.execute('INSERT INTO users(auth_user_id) VALUES(%s) RETURNING id',(identity,)).fetchone()[0]
        self.auth=identity
        ai_consent.change(self.pool,identity,SimpleNamespace(state='granted',notice_version=ai_consent.VERSION,
            expected_revision=0,operation_id=uuid4()))

    def request(self):
        token=uuid4()
        rid=self.conn.execute("INSERT INTO chat_requests(user_id,lease_token,status,lease_expires_at) VALUES(%s,%s,'processing',now()+INTERVAL '120 seconds') RETURNING id",(self.user,token)).fetchone()[0]
        return rid,token

    def admit(self,amount=1000000,req=None):
        rid,token=req or self.request()
        permit,_=ai_capacity.acquire(self.pool,rid,token,'development',amount)
        return permit,token,rid

    def test_revoked_consent_prevents_reservation(self):
        ai_consent.change(self.pool,self.auth,SimpleNamespace(state='revoked',notice_version=ai_consent.VERSION,
            expected_revision=1,operation_id=uuid4()))
        with self.assertRaises(ai_consent.ConsentRequired):self.admit()
        for table in ('ai_provider_calls','ai_call_permits','ai_budget_periods'):
            self.assertEqual(self.conn.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_admission_starts_root_transaction_before_identity(self):
        import psycopg
        from unittest.mock import patch
        original = psycopg.Connection.transaction
        states = []
        def transaction(conn, *args, **kwargs):
            states.append(conn.info.transaction_status)
            return original(conn, *args, **kwargs)
        with patch.object(psycopg.Connection, 'transaction', transaction):
            self.admit()
        self.assertEqual(states, [psycopg.pq.TransactionStatus.IDLE])

    def test_admission_deferred_commit_failure_rolls_back_all_accounting(self):
        self.conn.execute("CREATE FUNCTION fail_admission_commit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic'; END $$")
        self.conn.execute('CREATE CONSTRAINT TRIGGER fail_admission_commit AFTER INSERT ON ai_call_permits DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fail_admission_commit()')
        try:
            with self.assertRaises(Exception):
                self.admit()
            for table in ('ai_provider_calls', 'ai_call_permits', 'ai_budget_periods'):
                self.assertEqual(self.conn.execute('SELECT count(*) FROM '+table).fetchone()[0], 0)
        finally:
            self.conn.execute('DROP TRIGGER fail_admission_commit ON ai_call_permits; DROP FUNCTION fail_admission_commit()')
        self.admit()
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0], 1)

    def test_migration_permissions_and_rename(self):
        self.assertIsNone(self.conn.execute("SELECT to_regclass('public.gemini_call_permits')").fetchone()[0])
        self.assertEqual(self.conn.execute('SELECT capacity_pool,max_concurrency FROM ai_capacity_policies').fetchone(),('ai-default',50))
        for table in ('ai_budget_policies','ai_budget_periods','ai_provider_calls'):
            self.assertTrue(self.conn.execute('SELECT relrowsecurity FROM pg_class WHERE oid=%s::regclass',(table,)).fetchone()[0])
            for role in ('anon','authenticated'):
                self.assertFalse(self.conn.execute("SELECT has_table_privilege(%s,%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')",(role,table)).fetchone()[0])
            self.assertTrue(self.conn.execute("SELECT has_table_privilege('service_role',%s,'SELECT,INSERT,UPDATE,DELETE')",(table,)).fetchone()[0])
            self.assertFalse(self.conn.execute("SELECT has_table_privilege('service_role',%s,'TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')",(table,)).fetchone()[0])

    def test_concurrent_last_budget_slot(self):
        self.conn.execute('UPDATE ai_budget_policies SET monthly_budget_nano=100')
        requests=[self.request() for _ in range(6)]
        def one(req):
            try:self.admit(100,req);return True
            except ai_budget.BudgetUnavailable:return False
        with ThreadPoolExecutor(max_workers=6) as workers:
            self.assertEqual(sum(workers.map(one,requests)),1)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_call_permits').fetchone()[0],1)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],1)

    def test_settlement_idempotent_reasoning_and_unknown_preserved(self):
        call,token,rid=self.admit()
        ai_budget.dispatched(self.pool,call)
        ai_budget.finish(self.pool,call)
        self.assertEqual(self.conn.execute('SELECT state FROM ai_provider_calls').fetchone()[0],'unknown')
        ai_budget.finish(self.pool,call,response(r=20));ai_budget.finish(self.pool,call,response(r=20))
        self.assertEqual(self.conn.execute('SELECT settled_nano FROM ai_budget_periods').fetchone()[0],400000)

    def test_retry_charged_but_logical_message_counted_once(self):
        self.conn.execute('UPDATE ai_budget_policies SET daily_messages=1,monthly_messages=1')
        call,token,rid=self.admit()
        ai_budget.finish(self.pool,call,response());ai_capacity.finish(self.pool,call,token)
        new_token=uuid4();self.conn.execute('UPDATE chat_requests SET lease_token=%s WHERE id=%s',(new_token,rid))
        self.admit(req=(rid,new_token))
        with self.assertRaises(ai_budget.BudgetUnavailable):self.admit()
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],2)

    def test_missing_disabled_environment_policy_no_fallback(self):
        rid,token=self.request()
        with self.assertRaises(ai_budget.BudgetUnavailable):
            ai_capacity.acquire(self.pool,rid,token,'production',100)
        self.conn.execute('UPDATE ai_budget_policies SET enabled=false')
        with self.assertRaises(ai_budget.BudgetUnavailable):self.admit()
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],0)

    def test_transaction_rollback_leaves_no_reservation(self):
        self.conn.execute('UPDATE ai_capacity_policies SET max_concurrency=1')
        first=self.admit()
        try:
            with self.assertRaises(ai_capacity.CapacityUnavailable):self.admit()
            self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],1)
        finally:self.conn.execute('UPDATE ai_capacity_policies SET max_concurrency=50')

    def test_deletion_keeps_cost_and_pending_obligation(self):
        call,token,rid=self.admit();ai_budget.dispatched(self.pool,call);ai_budget.finish(self.pool,call)
        ai_capacity.finish(self.pool,call,token)
        self.conn.execute('DELETE FROM chat_requests WHERE id=%s',(rid,))
        self.conn.execute('DELETE FROM users WHERE id=%s',(self.user,))
        self.assertEqual(self.conn.execute('SELECT user_id,chat_request_id,state,reserved_nano FROM ai_provider_calls').fetchone(),(None,None,'unknown',1000000))
        ai_budget.finish(self.pool,call,response())
        self.assertEqual(self.conn.execute('SELECT settled_nano FROM ai_budget_periods').fetchone()[0],400000)

    def test_expired_permit_does_not_release_money(self):
        self.conn.execute('UPDATE ai_budget_policies SET monthly_budget_nano=1000000')
        call,token,rid=self.admit()
        self.conn.execute("UPDATE ai_call_permits SET expires_at=now()-INTERVAL '1 second'")
        with self.assertRaises(ai_budget.BudgetUnavailable):self.admit()
        self.assertEqual(self.conn.execute('SELECT reserved_nano FROM ai_provider_calls').fetchone()[0],1000000)

    def test_retention_preserves_unknown_and_removes_old_terminal(self):
        first=self.admit()[0];second=self.admit()[0]
        ai_budget.finish(self.pool,first,response())
        self.conn.execute("UPDATE ai_provider_calls SET created_at=now()-INTERVAL '14 months',finished_at=CASE WHEN state='settled' THEN now()-INTERVAL '13 months' ELSE NULL END")
        with self.conn.transaction():ai_budget.cleanup(self.conn)
        self.assertEqual(self.conn.execute('SELECT call_id,state FROM ai_provider_calls').fetchall(),[( __import__('uuid').UUID(second),'reserved')])

    def test_constraints_reject_inconsistent_completion(self):
        import psycopg
        call=self.admit()[0]
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.conn.execute("UPDATE ai_provider_calls SET state='settled' WHERE call_id=%s",(call,))

    def test_month_rollover_carries_unknown_obligation(self):
        call,token,rid=self.admit()
        self.conn.execute("INSERT INTO ai_budget_periods SELECT environment,(month-INTERVAL '1 month')::date,0 FROM ai_budget_periods ON CONFLICT DO NOTHING")
        self.conn.execute("UPDATE ai_provider_calls SET budget_month=(budget_month-INTERVAL '1 month')::date")
        self.conn.execute('UPDATE ai_budget_policies SET monthly_budget_nano=1000000')
        with self.assertRaises(ai_budget.BudgetUnavailable):self.admit()

    def test_cancel_before_send_is_not_a_quota_bypass(self):
        self.conn.execute('UPDATE ai_budget_policies SET daily_messages=1')
        call,token,rid=self.admit();ai_budget.finish(self.pool,call,not_sent=True);ai_capacity.finish(self.pool,call,token)
        self.admit()
        token=uuid4();self.conn.execute('UPDATE chat_requests SET lease_token=%s WHERE id=%s',(token,rid))
        with self.assertRaises(ai_budget.BudgetUnavailable):self.admit(req=(rid,token))

    def test_settlement_uses_original_rates_after_code_change(self):
        from unittest.mock import patch
        call=self.admit()[0]
        with patch('ai_budget.OUTPUT_RATE',999999):ai_budget.finish(self.pool,call,response())
        self.assertEqual(self.conn.execute('SELECT settled_nano FROM ai_provider_calls').fetchone()[0],400000)

    def test_no_cancellation_after_dispatch_or_duplicate_attempt(self):
        import psycopg
        call,token,rid=self.admit();ai_budget.dispatched(self.pool,call)
        with self.assertRaises(ai_budget.BudgetUnavailable):ai_budget.finish(self.pool,call,not_sent=True)
        ai_capacity.finish(self.pool,call,token)
        with self.assertRaises(psycopg.errors.UniqueViolation):self.admit(req=(rid,token))

    def test_terminal_history_becomes_unlinked_after_quota_window(self):
        call,token,rid=self.admit()
        self.conn.execute("UPDATE chat_requests SET status='completed' WHERE id=%s",(rid,))
        self.conn.execute("UPDATE ai_provider_calls SET quota_month=(quota_month-INTERVAL '1 month')::date")
        with self.conn.transaction():ai_budget.cleanup(self.conn)
        self.assertEqual(self.conn.execute('SELECT user_id,chat_request_id,attempt_token,state FROM ai_provider_calls').fetchone(),(None,None,None,'reserved'))


    def reconciliation_case(self, amount=0):
        call,token,rid=self.admit()
        ai_budget.dispatched(self.pool,call);ai_budget.finish(self.pool,call)
        ai_capacity.finish(self.pool,call,token)
        self.conn.execute("UPDATE chat_requests SET status='failed' WHERE id=%s",(rid,))
        return dict(operation_id=str(uuid4()),environment='development',call_id=call,
            expected_reserved_nano=1000000,amount_nano=amount,
            decision='verified_charge' if amount else 'verified_no_charge',
            reason='VERIFIED_PROVIDER_CHARGE' if amount else 'VERIFIED_PROVIDER_NO_CHARGE',
            operator='owner',evidence_type='provider_statement',evidence_ref='synthetic-001',evidence_sha256='a'*64)

    def settle_decision(self, decision):
        from tools.reconcile_ai_budget import reconcile
        preview=reconcile(self.conn,decision)
        return reconcile(self.conn,decision,execute=True,confirm=preview['confirmation'])

    def test_reconciliation_preview_zero_and_idempotency(self):
        from tools.reconcile_ai_budget import reconcile,ReconciliationError
        d=self.reconciliation_case()
        before=self.conn.execute('SELECT * FROM ai_provider_calls').fetchone()
        preview=reconcile(self.conn,d)
        self.assertEqual(before,self.conn.execute('SELECT * FROM ai_provider_calls').fetchone())
        with self.assertRaises(ReconciliationError):reconcile(self.conn,d,execute=True,confirm='bad')
        result=self.settle_decision(d);self.assertEqual(result['outcome'],'settled')
        self.assertEqual(self.settle_decision(d)['outcome'],'already_settled')
        ai_budget.finish(self.pool,d['call_id'],response())
        self.assertEqual(self.conn.execute('SELECT settled_nano FROM ai_budget_periods').fetchone()[0],0)
        state,reserved,amount,usage,finished=self.conn.execute('SELECT state,reserved_nano,settled_nano,usage,finished_at FROM ai_provider_calls').fetchone()
        self.assertEqual((state,reserved,amount),('settled',1000000,0))
        self.assertEqual(set(usage),{'reconciliation'})
        self.assertEqual(usage['reconciliation']['decision'],d)
        self.assertEqual(usage['reconciliation']['decided_at'],finished.isoformat())
        with self.assertRaises(ReconciliationError):self.settle_decision({**d,'operation_id':str(uuid4())})

    def test_reconciliation_original_month_and_overrun(self):
        d=self.reconciliation_case(1200000)
        self.conn.execute("INSERT INTO ai_budget_periods SELECT environment,(month-INTERVAL '1 month')::date,0 FROM ai_budget_periods")
        self.conn.execute("UPDATE ai_provider_calls SET budget_month=(budget_month-INTERVAL '1 month')::date")
        self.settle_decision(d)
        self.assertEqual(self.conn.execute('SELECT settled_nano FROM ai_budget_periods ORDER BY month').fetchall(),[(1200000,),(0,)])
        self.assertFalse(self.conn.execute('SELECT enabled FROM ai_budget_policies').fetchone()[0])
        self.assertEqual(self.conn.execute('SELECT count(DISTINCT chat_request_id) FROM ai_provider_calls').fetchone()[0],1)

    def test_reconciliation_rejections_and_no_automatic_release(self):
        from tools.reconcile_ai_budget import reconcile,ReconciliationError
        d=self.reconciliation_case()
        for changes in ({'environment':'production'},{'expected_reserved_nano':1},{'amount_nano':-1}):
            with self.assertRaises(ReconciliationError):reconcile(self.conn,{**d,**changes})
        self.conn.execute("UPDATE chat_requests SET status='processing',lease_expires_at=now()-INTERVAL '1 day'")
        with self.assertRaises(ReconciliationError):reconcile(self.conn,d)
        self.conn.execute("UPDATE chat_requests SET status='failed'")
        self.conn.execute("INSERT INTO ai_call_permits SELECT call_id,chat_request_id,attempt_token,'ai-default',now(),now()+INTERVAL '1 minute' FROM ai_provider_calls")
        with self.assertRaises(ReconciliationError):reconcile(self.conn,d)
        self.conn.execute("UPDATE ai_call_permits SET expires_at=now()-INTERVAL '1 day'")
        with self.conn.transaction():ai_budget.cleanup(self.conn)
        self.assertEqual(self.conn.execute('SELECT state FROM ai_provider_calls').fetchone()[0],'unknown')
        for state in ('reserved','dispatched'):
            self.conn.execute('UPDATE ai_provider_calls SET state=%s',(state,))
            with self.assertRaises(ReconciliationError):reconcile(self.conn,d)

    def test_reconciliation_rollback_after_call_update(self):
        import psycopg
        d=self.reconciliation_case(100)
        self.conn.execute("CREATE FUNCTION reject_reconciliation_period() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic rollback'; END $$")
        self.conn.execute('CREATE TRIGGER reject_period BEFORE UPDATE ON ai_budget_periods FOR EACH ROW EXECUTE FUNCTION reject_reconciliation_period()')
        try:
            with self.assertRaises(psycopg.Error):self.settle_decision(d)
            self.assertEqual(self.conn.execute('SELECT state,settled_nano,usage FROM ai_provider_calls').fetchone(),('unknown',None,None))
            self.assertEqual(self.conn.execute('SELECT settled_nano FROM ai_budget_periods').fetchone()[0],0)
        finally:
            self.conn.execute('DROP TRIGGER reject_period ON ai_budget_periods');self.conn.execute('DROP FUNCTION reject_reconciliation_period()')

    def test_reconciliation_concurrent_duplicate_and_conflict(self):
        import psycopg
        from tools.reconcile_ai_budget import reconcile,ReconciliationError
        d=self.reconciliation_case(100)
        confirm=reconcile(self.conn,d)['confirmation']
        def one(_):
            with psycopg.connect(DSN,autocommit=True) as conn:return reconcile(conn,d,execute=True,confirm=confirm)['outcome']
        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertCountEqual(list(workers.map(one,range(2))),['settled','already_settled'])
        self.assertEqual(self.conn.execute('SELECT settled_nano FROM ai_budget_periods').fetchone()[0],100)
        with self.assertRaises(ReconciliationError):self.settle_decision({**d,'amount_nano':101})

    def test_reconciliation_race_with_provider_finish(self):
        import psycopg
        from tools.reconcile_ai_budget import reconcile,ReconciliationError
        d=self.reconciliation_case(100)
        confirm=reconcile(self.conn,d)['confirmation']
        def manual():
            with psycopg.connect(DSN,autocommit=True) as conn:
                try:return reconcile(conn,d,execute=True,confirm=confirm)['outcome']
                except ReconciliationError:return 'provider_won'
        with ThreadPoolExecutor(max_workers=2) as workers:
            a=workers.submit(manual);b=workers.submit(ai_budget.finish,self.pool,d['call_id'],response())
            a.result();b.result()
        total=self.conn.execute('SELECT settled_nano FROM ai_budget_periods').fetchone()[0]
        self.assertIn(total,(100,400000))
        self.assertEqual(total,self.conn.execute('SELECT settled_nano FROM ai_provider_calls').fetchone()[0])

    def test_reconciliation_race_with_admission(self):
        import psycopg
        from tools.reconcile_ai_budget import reconcile
        d=self.reconciliation_case();confirm=reconcile(self.conn,d)['confirmation']
        self.conn.execute('UPDATE ai_budget_policies SET monthly_budget_nano=1000000')
        req=self.request()
        def manual():
            with psycopg.connect(DSN,autocommit=True) as conn:reconcile(conn,d,execute=True,confirm=confirm)
        def admit():
            try:self.admit(1000000,req);return True
            except ai_budget.BudgetUnavailable:return False
        with ThreadPoolExecutor(max_workers=2) as workers:
            a=workers.submit(manual);b=workers.submit(admit);a.result();b.result()
        held=self.conn.execute("SELECT COALESCE(sum(reserved_nano),0) FROM ai_provider_calls WHERE state IN ('reserved','dispatched','unknown')").fetchone()[0]
        self.assertLessEqual(held,1000000)

    def test_reconciliation_retention_and_account_unlinking(self):
        d=self.reconciliation_case()
        self.conn.execute("UPDATE ai_provider_calls SET created_at=now()-INTERVAL '14 months',quota_month=(quota_month-INTERVAL '1 month')::date")
        self.settle_decision(d)
        with self.conn.transaction():ai_budget.cleanup(self.conn)
        self.assertEqual(self.conn.execute('SELECT user_id,chat_request_id,attempt_token FROM ai_provider_calls').fetchone(),(None,None,None))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],1)
        self.conn.execute("UPDATE ai_provider_calls SET finished_at=now()-INTERVAL '12 months'+INTERVAL '1 day'")
        with self.conn.transaction():ai_budget.cleanup(self.conn)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],1)
        self.conn.execute("UPDATE ai_provider_calls SET finished_at=now()-INTERVAL '12 months'-INTERVAL '1 day'")
        with self.conn.transaction():ai_budget.cleanup(self.conn)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],0)

    def seed_retention_backlog(self, count):
        call,token,rid=self.admit()
        ai_budget.finish(self.pool,call,not_sent=True)
        ai_capacity.finish(self.pool,call,token)
        self.conn.execute("UPDATE chat_requests SET status='completed' WHERE id=%s",(rid,))
        self.conn.execute("""UPDATE ai_provider_calls SET created_at=now()-interval '14 months',
            finished_at=now()-interval '13 months',quota_month=(quota_month-interval '1 month')::date""")
        self.conn.execute("""INSERT INTO ai_provider_calls
            (call_id,environment,budget_month,quota_day,quota_month,reserved_nano,pricing_version,
             input_rate,read_rate,write_rate,output_rate,state,created_at,finished_at)
            SELECT gen_random_uuid(),environment,budget_month,quota_day,quota_month,reserved_nano,pricing_version,
             input_rate,read_rate,write_rate,output_rate,state,created_at,finished_at
            FROM ai_provider_calls CROSS JOIN generate_series(1,%s) WHERE call_id=%s""",(count-1,call))

    def test_maintenance_full_batches_continue_until_drained(self):
        self.seed_retention_backlog(205)
        for drained, remaining in ((False,105),(False,5),(True,0)):
            self.assertIs(ai_budget.maintain(self.pool),drained)
            self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],remaining)

    def test_maintenance_concurrent_workers_eventually_drain_without_accounting_change(self):
        self.seed_retention_backlog(205)
        before=self.conn.execute('SELECT environment,month,settled_nano FROM ai_budget_periods').fetchall()
        with ThreadPoolExecutor(2) as workers:
            results=list(workers.map(lambda _:ai_budget.maintain(self.pool),range(2)))
        self.assertEqual(len(results),2)
        for _ in range(4):
            if ai_budget.maintain(self.pool):break
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],0)
        self.assertEqual(self.conn.execute('SELECT environment,month,settled_nano FROM ai_budget_periods').fetchall(),before)

    def test_maintenance_sql_failure_rolls_back_and_remains_due(self):
        self.seed_retention_backlog(3)
        self.conn.execute("CREATE FUNCTION fail_cleanup() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'injected'; END $$; CREATE TRIGGER fail_cleanup BEFORE DELETE ON ai_provider_calls FOR EACH ROW EXECUTE FUNCTION fail_cleanup()")
        try:
            with self.assertLogs(ai_budget.logger):
                self.assertFalse(ai_budget.maintain(self.pool))
            self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],3)
            self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls WHERE user_id IS NOT NULL').fetchone()[0],1)
        finally:
            self.conn.execute('DROP TRIGGER fail_cleanup ON ai_provider_calls; DROP FUNCTION fail_cleanup()')
        self.assertTrue(ai_budget.maintain(self.pool))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],0)
