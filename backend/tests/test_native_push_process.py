"""Real local child-process supervision; never loads provider credentials/DB."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path
import time
import unittest
from unittest.mock import MagicMock, patch

from native_push_process import ChildConnections, Supervisor, child_pass
from native_push_cleanup import batch_size
from tests.native_push_process_support import command


class ConnectionTests(unittest.TestCase):
    def connection(self):
        from psycopg.pq import TransactionStatus
        conn = MagicMock(closed=False, broken=False)
        conn.info.transaction_status = TransactionStatus.IDLE
        return conn

    def test_idle_read_bypass_backup_and_error_boundaries(self):
        import psycopg
        pool = ChildConnections()
        conn = self.connection()
        conn.autocommit = False
        with patch('native_push_process.time.monotonic', return_value=120), \
                patch('native_push_reminders.work_possible', return_value=False) as possible:
            self.assertFalse(pool.idle('test'))
            pool._conn = conn
            pool.next_full = 120
            self.assertFalse(pool.idle('test'))
            pool.next_full = 121
            pool.urgent = True
            self.assertFalse(pool.idle('test'))
            pool.urgent = False
            pool.drain = True
            self.assertFalse(pool.idle('test'))
            possible.assert_not_called()
            pool.drain = False
            self.assertTrue(pool.idle('test'))
            possible.assert_called_once_with(conn, 'test')
            self.assertFalse(conn.autocommit)
            possible.side_effect = psycopg.DataError('bad date')
            self.assertFalse(pool.idle('test'))
            self.assertFalse(conn.autocommit)
            possible.side_effect = psycopg.OperationalError('lost')
            with self.assertRaises(psycopg.OperationalError):
                pool.idle('test')
            self.assertFalse(conn.autocommit)
            conn.info.transaction_status = psycopg.pq.TransactionStatus.INTRANS
            with self.assertRaises(RuntimeError):
                pool.idle('test')
            conn.commit.assert_not_called()

    def test_lazy_connection_reused_with_separate_transactions_and_closed_once(self):
        conn = self.connection()
        with patch.dict(os.environ, {'DATABASE_URL': 'synthetic'}), \
                patch('psycopg.connect', return_value=conn) as connect:
            pool = ChildConnections()
            connect.assert_not_called()
            for _ in range(5):
                with pool.connection() as borrowed:
                    self.assertIs(borrowed, conn)
            connect.assert_called_once_with('synthetic', connect_timeout=3, prepare_threshold=None,
                options='-c statement_timeout=3000 -c lock_timeout=1000')
            self.assertEqual(conn.transaction.call_count, 5)
            conn.close.assert_not_called()
            pool.close(); pool.close()
            conn.close.assert_called_once_with()

    def test_connection_failure_is_not_retried_inside_operation(self):
        import psycopg
        conn = self.connection()
        with patch.dict(os.environ, {'DATABASE_URL': 'synthetic'}), \
                patch('psycopg.connect', side_effect=[psycopg.OperationalError('synthetic'), conn]) as connect:
            pool = ChildConnections()
            with self.assertRaises(psycopg.OperationalError), pool.connection():
                self.fail('Connection failure must propagate')
            self.assertEqual(connect.call_count, 1)
            with pool.connection(): pass
            self.assertEqual(connect.call_count, 2)
            pool.close()

    def test_broken_connection_discarded_without_replaying_failed_transaction(self):
        import psycopg
        first, second = self.connection(), self.connection()
        with patch.dict(os.environ, {'DATABASE_URL': 'synthetic'}), \
                patch('psycopg.connect', side_effect=[first, second]) as connect:
            pool = ChildConnections()
            with self.assertRaises(psycopg.OperationalError):
                with pool.connection():
                    first.broken = True
                    raise psycopg.OperationalError('synthetic')
            self.assertEqual(connect.call_count, 1)
            first.close.assert_called_once_with()
            with pool.connection() as conn: self.assertIs(conn, second)
            pool.close()

    def test_pass_releases_both_resources_on_success_or_failure(self):
        for stage in ('success', 'worker', 'cleanup'):
            with self.subTest(stage=stage), patch('native_push_outbox.enabled', return_value=True), \
                    patch('native_push_security.Config.load'), patch('native_push_fcm.Fcm') as provider, \
                    patch.object(ChildConnections, 'close') as close, \
                    patch('native_push_worker.run_once') as run, patch('native_push_cleanup.cleanup') as cleanup:
                if stage == 'worker': run.side_effect = RuntimeError('synthetic')
                if stage == 'cleanup': cleanup.side_effect = RuntimeError('synthetic')
                self.assertEqual(child_pass(), 0 if stage == 'success' else 1)
                run.assert_called_once()
                close.assert_called_once_with()
                provider.return_value.close.assert_called_once_with()
                if stage == 'worker': cleanup.assert_not_called()


class ProcessTests(unittest.TestCase):
    def run_async(self, function):
        return asyncio.run(function())

    def test_success_and_fast_failure(self):
        async def check():
            for code, expected in [(0,'complete'),(1,'failed')]:
                supervisor=Supervisor(command(f'return {code}'),seconds=3)
                self.assertEqual(await supervisor.run(asyncio.Event()),expected)
                if code == 0:
                    self.assertIsNotNone(supervisor.child)
                await supervisor.close()
                self.assertIsNone(supervisor.child)
        self.run_async(check)

    def test_stalled_oauth_or_fcm_is_killed_and_reaped(self):
        async def check():
            for stage in ('oauth','fcm'):
                with self.subTest(stage=stage):
                    code = ("import time; from datetime import datetime,timedelta,timezone; "
                            "from unittest.mock import Mock; from native_push_fcm import Fcm; "
                            "p=Fcm(Mock(project='test-only'),transport=Mock()); ")
                    code += ("p._access_token=lambda: time.sleep(60); " if stage=='oauth' else
                             "p._token='mock'; p._until=float('inf'); p.http.post.side_effect=lambda *a,**k: time.sleep(60); ")
                    code += "p.send('mock',{'kind':'refresh','version':'1'},expires_at=datetime.now(timezone.utc)+timedelta(minutes=1),platform='android')"
                    supervisor=Supervisor(command(code + '; return 0'),seconds=2)
                    start=time.monotonic()
                    self.assertEqual(await supervisor.run(asyncio.Event()),'uncertain')
                    self.assertLess(time.monotonic()-start,5)
                    self.assertIsNone(supervisor.child)
                    self.assertFalse(supervisor.quarantined)
        self.run_async(check)

    def test_shutdown_interrupts_stalled_child(self):
        async def check():
            stop=asyncio.Event()
            supervisor=Supervisor([sys.executable,'-B','-c','import time; time.sleep(60)'])
            task=asyncio.create_task(supervisor.run(stop))
            await asyncio.sleep(.1)
            stop.set()
            self.assertEqual(await asyncio.wait_for(task,3),'uncertain')
            self.assertIsNone(supervisor.child)
        self.run_async(check)

    def test_no_parallel_replacement(self):
        async def check():
            stop=asyncio.Event()
            supervisor=Supervisor([sys.executable,'-B','-c','import time; time.sleep(60)'])
            task=asyncio.create_task(supervisor.run(stop))
            await asyncio.sleep(.1)
            self.assertEqual(await supervisor.run(stop),'stopped')
            stop.set()
            await task
        self.run_async(check)

    def test_timeout_leaves_no_delayed_child_side_effect(self):
        async def check():
            with tempfile.TemporaryDirectory(prefix='fca-process-test-') as directory:
                marker=Path(directory)/'must-not-exist'
                code=f"import time,pathlib; time.sleep(1); pathlib.Path({str(marker)!r}).touch()"
                supervisor=Supervisor([sys.executable,'-B','-c',code],seconds=.3)
                self.assertEqual(await supervisor.run(asyncio.Event()),'uncertain')
                await asyncio.sleep(1.2)
                self.assertFalse(marker.exists(), 'A descendant survived timeout')
        self.run_async(check)

    def test_quarantine_prohibits_restart(self):
        async def check():
            supervisor=Supervisor()
            supervisor.quarantined=True
            self.assertEqual(await supervisor.run(asyncio.Event()),'stopped')
        self.run_async(check)

    def test_disabled_child_does_not_read_credentials(self):
        with patch.dict(os.environ,{'NATIVE_PUSH_ENABLED':'false'}),patch('native_push_security.Config.load') as load:
            self.assertEqual(child_pass(),0)
        load.assert_not_called()

    def test_invalid_config_child_fails_sanitized(self):
        with patch.dict(os.environ,{'NATIVE_PUSH_ENABLED':'true'},clear=True):
            self.assertEqual(child_pass(),1)

    def test_cleanup_batch_bounds(self):
        for value,expected in [('0',1),('10000',100),('bad',50),('5',5)]:
            with patch.dict(os.environ,{'NATIVE_PUSH_CLEANUP_BATCH':value}):
                self.assertEqual(batch_size(),expected)
