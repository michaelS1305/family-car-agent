"""Deterministic scheduling: no sleeps, database or provider connections."""
import asyncio
from contextlib import contextmanager
from unittest.mock import Mock, patch
import unittest

import ai_budget
import deletion_receipts
import chat_recovery
import test_account_deletion_api as api_tests


class MaintenanceScheduleTests(unittest.TestCase):
    def run_passes(self, times, *, receipts=None, budget=None, deletion=None, duration=0):
        api = api_tests.load_api()
        now = [times[0]]
        index = [0]
        calls = {name: [] for name in ('deletion', 'receipts', 'budget', 'chat')}
        class Stop:
            def is_set(self):
                return index[0] >= len(times)
            async def wait(self):
                index[0] += 1
                if not self.is_set():
                    now[0] = times[index[0]]
        stop = Stop()
        def action(name, outcomes):
            values = iter(outcomes) if outcomes is not None else None
            def run(*args):
                calls[name].append(now[0])
                result = next(values) if values is not None else True
                if isinstance(result, Exception):
                    raise result
                if name == 'budget':
                    now[0] += duration
                return result
            return run
        async def wait(awaitable, *, timeout):
            self.assertEqual(timeout, 5)
            await awaitable
        with patch.object(api.deletion, 'run_due', side_effect=action('deletion', deletion)), \
             patch.object(api.deletion, '_log'), \
             patch.object(api.receipts, 'expire', side_effect=action('receipts', receipts)), \
             patch.object(ai_budget, 'maintain', side_effect=action('budget', budget)), \
             patch.object(chat_recovery, 'maintain', side_effect=action('chat', None)), \
             patch.object(api.asyncio, 'wait_for', side_effect=wait):
            asyncio.run(api._recover(stop, clock=lambda: now[0]))
        self.assertEqual(len(calls['deletion']), len(times))
        self.assertEqual(len(calls['chat']), len(times))
        return calls

    def test_startup_and_exact_boundaries(self):
        calls = self.run_passes([0, 59.999, 60, 299.999, 300])
        self.assertEqual(calls['receipts'], [0, 60, 299.999])
        self.assertEqual(calls['budget'], [0, 300])

    def test_restart_is_immediately_due(self):
        for _ in range(2):
            calls = self.run_passes([17, 22])
            self.assertEqual(calls['receipts'], [17])
            self.assertEqual(calls['budget'], [17])

    def test_full_batches_continue_once_each_fast_pass(self):
        calls = self.run_passes([0, 5, 10, 15, 70, 310],
                               receipts=[False, False, True, True, True],
                               budget=[False, False, True, True])
        self.assertEqual(calls['receipts'], [0, 5, 10, 70, 310])
        self.assertEqual(calls['budget'], [0, 5, 10, 310])

    def test_receipt_failure_does_not_delay_budget_or_fast_work(self):
        calls = self.run_passes([0, 5, 10, 65], receipts=[RuntimeError(), True, True])
        self.assertEqual(calls['receipts'], [0, 5, 65])
        self.assertEqual(calls['budget'], [0])

    def test_budget_failure_result_retries_on_fast_pass(self):
        calls = self.run_passes([0, 5, 10, 305], budget=[False, True, True])
        self.assertEqual(calls['budget'], [0, 5, 305])

    def test_deletion_failure_does_not_starve_maintenance(self):
        calls = self.run_passes([0, 5], deletion=[RuntimeError(), True])
        self.assertEqual(calls['receipts'], [0])
        self.assertEqual(calls['budget'], [0])

    def test_deadline_starts_after_completion_and_missed_intervals_do_not_burst(self):
        calls = self.run_passes([0, 300, 307, 10000], duration=7)
        self.assertEqual(calls['budget'], [0, 307, 10000])

    def test_idle_hour_has_expected_job_counts(self):
        calls = self.run_passes(list(range(0, 3600, 5)))
        self.assertEqual(len(calls['receipts']), 60)
        self.assertEqual(len(calls['budget']), 12)

    def test_stopped_loop_does_not_start_work(self):
        api = api_tests.load_api()
        stop = asyncio.Event()
        stop.set()
        with patch.object(api.deletion, 'run_due') as run:
            asyncio.run(api._recover(stop))
        run.assert_not_called()


class MaintenanceCompletionTests(unittest.TestCase):
    def test_budget_all_three_batch_counts_are_checked(self):
        for counts, drained in [((0, 0, 0), True), ((99, 99, 99), True),
                                ((100, 0, 0), False), ((0, 100, 0), False),
                                ((0, 0, 100), False)]:
            conn = Mock()
            conn.execute.side_effect = [Mock(rowcount=n) for n in counts]
            self.assertIs(ai_budget.cleanup(conn), drained)
            self.assertEqual(conn.execute.call_count, 3)

    def test_receipt_success_only_after_commit_and_connection_release(self):
        for count in (0, 99, 100):
            events = []
            @contextmanager
            def connection():
                events.append('borrow')
                yield Mock(execute=Mock(return_value=Mock(rowcount=count)))
                events.append('commit_release')
            self.assertIs(deletion_receipts.expire(Mock(connection=connection)), count < 100)
            self.assertEqual(events, ['borrow', 'commit_release'])

    def test_receipt_commit_failure_propagates(self):
        @contextmanager
        def connection():
            yield Mock(execute=Mock(return_value=Mock(rowcount=0)))
            raise RuntimeError('commit failed')
        with self.assertRaises(RuntimeError):
            deletion_receipts.expire(Mock(connection=connection))

    def test_budget_connection_or_commit_failure_remains_due(self):
        for fail_before in (False, True):
            @contextmanager
            def connection():
                if fail_before:
                    raise RuntimeError('connection failed')
                conn = Mock()
                conn.transaction.return_value.__enter__ = Mock()
                conn.transaction.return_value.__exit__ = Mock(return_value=False)
                yield conn
                raise RuntimeError('commit failed')
            with patch.object(ai_budget, 'cleanup', return_value=True), self.assertLogs(ai_budget.logger):
                self.assertIs(ai_budget.maintain(Mock(connection=connection)), False)

    def test_budget_success_releases_connection_before_return(self):
        events = []
        @contextmanager
        def connection():
            conn = Mock()
            conn.transaction.return_value.__enter__ = Mock()
            conn.transaction.return_value.__exit__ = Mock(return_value=False)
            yield conn
            events.append('commit_release')
        with patch.object(ai_budget, 'cleanup', return_value=True):
            self.assertIs(ai_budget.maintain(Mock(connection=connection)), True)
        self.assertEqual(events, ['commit_release'])
