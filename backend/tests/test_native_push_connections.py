"""Per-pass connection reuse against the existing loopback-only PostgreSQL fixture."""
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import psycopg
from psycopg.pq import TransactionStatus

from native_push_process import ChildConnections
from native_push_cleanup import cleanup
from native_push_fcm import Result
import native_push_worker as worker
from tests import test_native_push as base
from tests import test_native_push_reminders as reminders


@unittest.skipUnless(os.getenv('AI_TEST_DATABASE_URL') or os.getenv('GEMINI_TEST_DATABASE_URL'),
                     'Requires disposable local PostgreSQL')
class ReusePostgresTests(unittest.TestCase):
    connection = reminders.ReminderTests.connection
    cleanup = reminders.ReminderTests.cleanup
    query = reminders.ReminderTests.query
    begin = reminders.ReminderTests.begin
    nonce = reminders.ReminderTests.nonce
    confirm = reminders.ReminderTests.confirm
    activate = reminders.ReminderTests.activate
    reservation = reminders.ReminderTests.reservation
    event = base.PostgresTests.event
    produce = base.PostgresTests.produce

    def setUp(self):
        reminders.ReminderTests.setUp(self)
        self.query('CREATE TABLE reuse_probe(value integer)')
        self.raw_connect = psycopg.connect
        self.opened, self.commands = [], []
        owner = self

        class FixtureConnection(psycopg.Connection):
            def execute(self, query, params=None, **kwargs):
                # Same auth-table adaptation as the established local fixture.
                owner.commands.append(query)
                return super().execute(query.replace('auth.users', 'auth_users'), params, **kwargs)

        def connect(*args, **kwargs):
            if kwargs.get('options') != '-c statement_timeout=3000 -c lock_timeout=1000':
                return self.raw_connect(*args, **kwargs)
            kwargs['options'] += ' -c search_path=' + self.schema + ',pg_catalog'
            conn = FixtureConnection.connect(*args, **kwargs)
            self.opened.append(conn)
            return conn

        env = patch.dict(os.environ, {'DATABASE_URL': self.dsn})
        env.start(); self.addCleanup(env.stop)
        connector = patch('psycopg.connect', side_effect=connect)
        connector.start(); self.addCleanup(connector.stop)
        self.pool = ChildConnections()
        self.addCleanup(self.pool.close)

    def provider(self, result='accepted', retry_after=0):
        provider = Mock()
        def idle(*args, **kwargs):
            self.assertEqual(self.pool._conn.info.transaction_status, TransactionStatus.IDLE)
            return Result(result, retry_after=retry_after)
        provider.prepare.side_effect = idle
        provider.send.side_effect = idle
        return provider

    def test_idle_uses_one_connection_and_original_twenty_four_commands(self):
        provider = self.provider()
        worker.run_once(self.pool, reminders.CONFIG, provider)
        cleanup(self.pool)
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(len(self.commands), 24)
        self.assertEqual(sum(q.startswith('SET LOCAL') for q in self.commands), 10)
        self.assertEqual(self.opened[0].info.transaction_status, TransactionStatus.IDLE)
        provider.prepare.assert_not_called(); provider.send.assert_not_called()
        self.pool.close()
        self.assertTrue(self.opened[0].closed)

    def test_commit_rollback_local_settings_and_locks_do_not_leak(self):
        with self.pool.connection() as conn:
            pid = conn.info.backend_pid
            first = conn.execute('SELECT txid_current()').fetchone()[0]
            conn.execute('INSERT INTO reuse_probe VALUES(1)')
            conn.execute("SET LOCAL statement_timeout='17ms'")
            conn.execute('SELECT pg_advisory_xact_lock(7654321)')
        self.assertEqual(self.query('SELECT value FROM reuse_probe'), [(1,)])
        with self.connection() as observer:
            self.assertTrue(observer.execute('SELECT pg_try_advisory_xact_lock(7654321)').fetchone()[0])
        with self.assertRaises(ValueError):
            with self.pool.connection() as conn:
                conn.execute('INSERT INTO reuse_probe VALUES(2)')
                raise ValueError('synthetic rollback')
        with self.pool.connection() as conn:
            self.assertEqual(conn.info.backend_pid, pid)
            self.assertNotEqual(conn.execute('SELECT txid_current()').fetchone()[0], first)
            self.assertEqual(conn.execute('SHOW statement_timeout').fetchone()[0], '3s')
            self.assertEqual(conn.execute('SELECT value FROM reuse_probe').fetchall(), [(1,)])
        self.assertEqual(len(self.opened), 1)

    def test_repeated_transactions_do_not_create_named_prepared_statements(self):
        for _ in range(8):
            with self.pool.connection() as conn:
                self.assertEqual(conn.execute('SELECT %s::integer', (1,)).fetchone()[0], 1)
        with self.pool.connection() as conn:
            self.assertIsNone(conn.prepare_threshold)
            self.assertEqual(conn.execute('SELECT count(*) FROM pg_prepared_statements').fetchone()[0], 0)
        self.assertEqual(len(self.opened), 1)

    def test_sql_timeout_rolls_back_and_connection_remains_usable(self):
        with self.assertRaises(psycopg.errors.QueryCanceled):
            with self.pool.connection() as conn:
                conn.execute('INSERT INTO reuse_probe VALUES(1)')
                conn.execute("SET LOCAL statement_timeout='10ms'")
                conn.execute('SELECT pg_sleep(1)')
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM reuse_probe').fetchone()[0], 0)
            self.assertEqual(conn.execute('SHOW statement_timeout').fetchone()[0], '3s')
        self.assertEqual(len(self.opened), 1)

    def test_commit_failure_does_not_leak_a_transaction_or_partial_write(self):
        self.query('ALTER TABLE reuse_probe ADD UNIQUE(value) DEFERRABLE INITIALLY DEFERRED')
        with self.assertRaises(psycopg.errors.UniqueViolation):
            with self.pool.connection() as conn:
                conn.execute('INSERT INTO reuse_probe VALUES(1),(1)')
        self.assertEqual(self.query('SELECT count(*) FROM reuse_probe'), [(0,)])
        with self.pool.connection() as conn:
            conn.execute('INSERT INTO reuse_probe VALUES(2)')
        self.assertEqual(self.query('SELECT value FROM reuse_probe'), [(2,)])
        self.assertEqual(self.pool._conn.info.transaction_status, TransactionStatus.IDLE)
        self.pool.close()
        self.assertTrue(all(conn.closed for conn in self.opened))

    def test_terminated_connection_is_not_replayed_and_next_operation_reconnects(self):
        with self.assertRaises(psycopg.OperationalError):
            with self.pool.connection() as conn:
                conn.execute('INSERT INTO reuse_probe VALUES(1)')
                with self.raw_connect(self.dsn, autocommit=True) as control:
                    control.execute('SELECT pg_terminate_backend(%s)', (conn.info.backend_pid,))
                conn.execute('SELECT 1')
        self.assertEqual(len(self.opened), 1)
        self.assertIsNone(self.pool._conn)
        with self.pool.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM reuse_probe').fetchone()[0], 0)
        self.assertEqual(len(self.opened), 2)

    def test_reminder_failure_rolls_back_without_poisoning_remaining_pass(self):
        def failed_schedule(pool, project):
            with pool.connection() as conn:
                conn.execute('INSERT INTO reuse_probe VALUES(1)')
                raise ValueError('synthetic reminder failure')
        with patch.object(worker.reminders, 'schedule', side_effect=failed_schedule), \
                self.assertLogs('native_push_worker', level='ERROR'):
            worker.run_once(self.pool, reminders.CONFIG, self.provider())
        cleanup(self.pool)
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.query('SELECT count(*) FROM reuse_probe'), [(0,)])

    def test_reminder_delivery_and_provider_io_outside_transactions(self):
        self.reservation(minutes=30)
        provider = self.provider()
        worker.run_once(self.pool, reminders.CONFIG, provider)
        cleanup(self.pool)
        provider.send.assert_called_once()
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.query('SELECT status,attempt_count FROM native_push_deliveries'), [('accepted', 1)])
        worker.run_once(self.pool, reminders.CONFIG, provider)
        self.assertEqual(provider.send.call_count, 1)

    def test_vehicle_delivery_uses_reused_connection(self):
        self.activate(2)
        self.produce()
        provider = self.provider()
        worker.run_once(self.pool, reminders.CONFIG, provider)
        cleanup(self.pool)
        provider.send.assert_called_once()
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.query('SELECT status,attempt_count FROM native_push_deliveries'), [('accepted', 1)])

    def test_registration_challenge_provider_io_and_confirmation(self):
        installation, reply = self.begin(user=2)
        challenge = reply['challenge_ref']
        provider = self.provider()
        worker.run_once(self.pool, reminders.CONFIG, provider)
        provider.send.assert_called_once()
        self.assertEqual(self.confirm(installation, challenge, self.nonce(challenge, user=2), user=2)['code'], 'ACTIVE')
        worker.run_once(self.pool, reminders.CONFIG, provider)
        self.assertEqual(provider.send.call_count, 1)
        self.assertEqual(len(self.opened), 1)

    def test_connection_loss_after_send_does_not_repeat_delivery(self):
        self.reservation(minutes=30)
        provider = self.provider()
        def accepted_then_lost(*args, **kwargs):
            conn = self.pool._conn
            self.assertEqual(conn.info.transaction_status, TransactionStatus.IDLE)
            with self.raw_connect(self.dsn, autocommit=True) as control:
                control.execute('SELECT pg_terminate_backend(%s)', (conn.info.backend_pid,))
            return Result('accepted')
        provider.send.side_effect = accepted_then_lost
        with self.assertRaises(psycopg.OperationalError):
            worker.run_once(self.pool, reminders.CONFIG, provider)
        provider.send.assert_called_once()
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.query('SELECT status,attempt_count FROM native_push_deliveries'), [('leased', 1)])
        self.query("UPDATE native_push_deliveries SET created_at=clock_timestamp()-interval '1 minute',"
                   "lease_until=clock_timestamp()-interval '1 second'")
        worker.run_once(self.pool, reminders.CONFIG, provider)
        self.assertEqual(provider.send.call_count, 1)
        self.assertEqual(self.query('SELECT status,last_error_code FROM native_push_deliveries'),
                         [('failed', 'transport_uncertain')])
        self.assertEqual(len(self.opened), 2)

    def test_retry_after_and_uncertain_delivery_are_not_replayed(self):
        self.reservation(minutes=30)
        provider = self.provider('rate_limited', retry_after=120)
        worker.run_once(self.pool, reminders.CONFIG, provider)
        state, attempts, delay = self.query('SELECT status,attempt_count,extract(epoch FROM next_attempt_at-updated_at) '
                                            'FROM native_push_deliveries')[0]
        self.assertEqual((state, attempts), ('retry_wait', 1))
        self.assertGreaterEqual(delay, 119)
        worker.run_once(self.pool, reminders.CONFIG, provider)
        self.assertEqual(provider.send.call_count, 1)
        self.query('UPDATE native_push_deliveries SET next_attempt_at=created_at')
        uncertain = self.provider('transport_uncertain')
        worker.run_once(self.pool, reminders.CONFIG, uncertain)
        worker.run_once(self.pool, reminders.CONFIG, uncertain)
        uncertain.send.assert_called_once()
        self.assertEqual(self.query('SELECT status,attempt_count,last_error_code FROM native_push_deliveries'),
                         [('failed', 2, 'transport_uncertain')])
        self.assertEqual(len(self.opened), 1)

    def test_two_processes_cannot_claim_the_same_delivery(self):
        self.reservation(minutes=30)
        worker.reminders.schedule(self.pool, reminders.CONFIG.project)
        code = '''import json,os,psycopg
from native_push_process import ChildConnections
from native_push_worker import claim_delivery
original=psycopg.connect
def connect(*args,**kwargs):
    kwargs['options'] += ' -c search_path=' + os.environ['FCA_TEST_SCHEMA'] + ',pg_catalog'
    return original(*args,**kwargs)
psycopg.connect=connect
pool=ChildConnections()
try:
    claim=claim_delivery(pool,os.environ['FCA_TEST_PROJECT'])
    print(json.dumps(bool(claim)))
finally:pool.close()
'''
        env = {**os.environ, 'FCA_TEST_SCHEMA': self.schema, 'FCA_TEST_PROJECT': reminders.CONFIG.project}
        children = []
        try:
            for _ in range(2):
                children.append(subprocess.Popen([sys.executable, '-B', '-c', code], env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)))
            results = []
            for child in children:
                stdout, stderr = child.communicate(timeout=15)
                self.assertEqual(child.returncode, 0, stderr)
                results.append(json.loads(stdout))
            self.assertEqual(sorted(results), [False, True])
            self.assertEqual(self.query('SELECT status,attempt_count FROM native_push_deliveries'), [('leased', 1)])
        finally:
            for child in children:
                if child.poll() is None: child.kill()
                child.wait(timeout=5)
