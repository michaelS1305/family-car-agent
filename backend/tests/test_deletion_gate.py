"""Identity snapshots and actual lock races on the existing disposable local DB."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
import threading
import unittest
from unittest.mock import Mock
from urllib.parse import urlsplit
from uuid import uuid4

import deletion_gate as gate


class IdentityQueryTests(unittest.TestCase):
    def test_user_uses_one_post_lock_snapshot(self):
        auth = uuid4()
        conn = Mock()
        conn.execute.return_value.fetchone.side_effect = [(auth,), (True, False, True)]
        gate.require_user(conn, 7)
        calls = conn.execute.call_args_list
        self.assertEqual(len(calls), 3)
        self.assertIn('pg_advisory_xact_lock_shared', calls[1].args[0])
        self.assertIn('auth.users', calls[2].args[0])
        self.assertIn('account_deletion_jobs', calls[2].args[0])
        self.assertEqual(calls[2].args[1], (auth, auth, 7, auth))

    def test_every_failed_post_lock_condition_rejects(self):
        for state in (None, (False, False, True), (True, True, True), (True, False, False)):
            with self.subTest(state=state):
                conn = Mock()
                conn.execute.return_value.fetchone.side_effect = [(uuid4(),), state]
                with self.assertRaises(gate.IdentityUnavailable):
                    gate.require_user(conn, 7)


@unittest.skipUnless(os.getenv('AI_TEST_DATABASE_URL'), 'Local PostgreSQL not configured')
class IdentityPostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.pg = psycopg
        self.dsn = os.environ['AI_TEST_DATABASE_URL']
        target = urlsplit(self.dsn)
        if target.hostname not in ('localhost', '127.0.0.1', '::1') or target.path != '/test_gemini':
            raise RuntimeError('Disposable local test_gemini required')
        self.schema = 'identity_probe_' + uuid4().hex
        self.auth, self.other = uuid4(), uuid4()
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute(f'CREATE SCHEMA {self.schema}')
            conn.execute(f'SET search_path TO {self.schema}')
            conn.execute('CREATE TABLE auth_users(id uuid PRIMARY KEY); '
                         'CREATE TABLE users(id int PRIMARY KEY,auth_user_id uuid,family_id int); '
                         'CREATE TABLE account_deletion_jobs(auth_user_id uuid PRIMARY KEY); '
                         'CREATE TABLE chat_requests(id int PRIMARY KEY,user_id int)')
            conn.execute('INSERT INTO auth_users VALUES(%s),(%s)', (self.auth, self.other))
            conn.execute('INSERT INTO users VALUES(1,%s,10)', (self.auth,))
            conn.execute('INSERT INTO chat_requests VALUES(2,1)')
        self.addCleanup(self.drop)

    def drop(self):
        with self.pg.connect(self.dsn) as conn:
            conn.execute(f'DROP SCHEMA {self.schema} CASCADE')

    @contextmanager
    def connection(self, observed=None):
        with self.pg.connect(self.dsn) as raw:
            raw.execute(f'SET search_path TO {self.schema}')
            raw.execute("SET statement_timeout='5s'")
            raw.commit()
            class Adapter:
                def execute(inner, query, params=None):
                    if observed and 'pg_advisory_xact_lock_shared' in query:
                        observed.set()  # Lookup completed; the real lock still blocks.
                    return raw.execute(query.replace('auth.users', 'auth_users'), params)
            yield Adapter()

    def race(self, mutation, params=(), *, request=False):
        attempted = threading.Event()
        def reader():
            with self.connection(attempted) as conn:
                with self.assertRaises(gate.IdentityUnavailable):
                    (gate.require_request if request else gate.require_user)(conn, 2 if request else 1)
        with ThreadPoolExecutor(1) as executor:
            with self.connection() as writer:
                gate.lock_identity(writer, self.auth, exclusive=True)
                future = executor.submit(reader)
                self.assertTrue(attempted.wait(3))
                self.assertFalse(future.done())
                writer.execute(mutation, params)
            future.result(timeout=6)

    def test_deletion_committed_while_waiting_is_rechecked(self):
        self.race('INSERT INTO account_deletion_jobs VALUES(%s)', (self.auth,))

    def test_auth_removed_while_waiting_is_rechecked(self):
        self.race('DELETE FROM auth_users WHERE id=%s', (self.auth,))

    def test_user_remapped_while_waiting_is_rechecked(self):
        self.race('UPDATE users SET auth_user_id=%s WHERE id=1', (self.other,))

    def test_request_mapping_change_is_rejected(self):
        self.race('UPDATE users SET auth_user_id=%s WHERE id=1', (self.other,), request=True)

    def test_missing_mapping_is_rejected_after_wait(self):
        self.race('DELETE FROM users WHERE id=1')

    def test_vehicle_consumer_rechecks_family_after_identity_wait(self):
        from types import SimpleNamespace
        from vehicle_identity import _scope, VehicleIdentityError
        attempted = threading.Event()
        def reader():
            with self.connection(attempted) as conn:
                with self.assertRaises(VehicleIdentityError) as error:
                    _scope(conn, SimpleNamespace(user_id=1, family_id=10))
                self.assertEqual(error.exception.code, 'FAMILY_ACCESS_DENIED')
        with ThreadPoolExecutor(1) as executor:
            with self.connection() as writer:
                gate.lock_identity(writer, self.auth, exclusive=True)
                future = executor.submit(reader)
                self.assertTrue(attempted.wait(3))
                writer.execute('UPDATE users SET family_id=20 WHERE id=1')
            future.result(timeout=6)

    def test_no_identity_or_family_cache_between_transactions(self):
        with self.connection() as conn:
            gate.require_user(conn, 1)
            self.assertEqual(conn.execute('SELECT family_id FROM users WHERE id=1').fetchone(), (10,))
        with self.connection() as conn:
            conn.execute('UPDATE users SET family_id=20 WHERE id=1')
        with self.connection() as conn:
            gate.require_user(conn, 1)
            self.assertEqual(conn.execute('SELECT family_id FROM users WHERE id=1').fetchone(), (20,))
        with self.connection() as conn:
            conn.execute('INSERT INTO account_deletion_jobs VALUES(%s)', (self.auth,))
        with self.connection() as conn:
            with self.assertRaises(gate.IdentityUnavailable):
                gate.require_user(conn, 1)
