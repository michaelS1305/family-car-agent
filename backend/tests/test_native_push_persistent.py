"""Persistent child safety: real IPC/processes and loopback-only PostgreSQL."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import urlsplit
from uuid import uuid4

from native_push_process import PASS_SECONDS, Supervisor, _encode, _decode
from tests.native_push_process_support import command


def after_ready(body):
    # The first round proves IPC readiness without performing the side effect.
    return "if not hasattr(pool, 'ready'):\n    pool.ready = True\n    return 0\n" + body


class PersistentTests(unittest.IsolatedAsyncioTestCase):
    async def make(self, body='return 0', seconds=3):
        supervisor = Supervisor(command(body), seconds=seconds)
        self.addAsyncCleanup(supervisor.close)
        return supervisor

    async def test_commit_hint_is_consumed_for_one_pass_only(self):
        supervisor = await self.make('''
i = getattr(pool, "calls", 0)
assert pool.urgent == (i == 1)
pool.calls = i + 1
return 0''')
        stop = asyncio.Event()
        for urgent in (False, True, False):
            self.assertEqual(await supervisor.run(stop, urgent=urgent), 'complete')

    async def test_reuses_pid_and_old_watchdog_cannot_end_new_round(self):
        supervisor = await self.make(after_ready('import time; time.sleep(.05); return 0'), seconds=PASS_SECONDS)
        stop = asyncio.Event()
        self.assertEqual(await supervisor.run(stop), 'complete')
        pid = supervisor.child.pid
        supervisor.seconds = .7
        self.assertEqual(await supervisor.run(stop), 'complete')
        self.assertEqual(supervisor.child.pid, pid)
        # Cross several earlier deadlines while issuing distinct rounds.
        for _ in range(18):
            self.assertEqual(await supervisor.run(stop), 'complete')
            self.assertEqual(supervisor.child.pid, pid)
        await asyncio.sleep(.8)
        self.assertIsNone(supervisor.child.returncode)
        self.assertEqual(await supervisor.run(stop), 'complete')

    async def test_config_changes_recycle_without_environment_leak(self):
        supervisor = await self.make("import os; assert os.environ['FCA_SYNTHETIC_SCOPE']=='dev'; return 0")
        with patch.dict(os.environ, {'FCA_SYNTHETIC_SCOPE': 'dev'}):
            self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
            pid = supervisor.child.pid
        supervisor.command = command("import os; assert os.environ['FCA_SYNTHETIC_SCOPE']=='prod'; return 0")
        with patch.dict(os.environ, {'FCA_SYNTHETIC_SCOPE': 'prod'}):
            self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
            self.assertNotEqual(pid, supervisor.child.pid)

    async def test_diagnostics_are_fresh_each_round(self):
        body = """import os
from native_push_diagnostics import KEY
key=os.environ[KEY]
assert key != getattr(pool, 'previous_key', None)
pool.previous_key=key
return 0"""
        supervisor = await self.make(body)
        with patch.dict(os.environ, {'NATIVE_PUSH_ENVIRONMENT': 'prod'}):
            for _ in range(8):
                self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')

    async def test_failure_retires_child_without_replay(self):
        supervisor = await self.make('return 1')
        self.assertEqual(await supervisor.run(asyncio.Event()), 'failed')
        self.assertIsNone(supervisor.child)
        supervisor.command = command()
        self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')

    async def test_crash_retires_child(self):
        supervisor = await self.make('import os; os._exit(2)')
        self.assertIn(await supervisor.run(asyncio.Event()), ('failed', 'uncertain'))
        self.assertIsNone(supervisor.child)
        self.assertFalse(supervisor.quarantined)

    async def test_lost_done_does_not_replay_side_effect(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory)/'effects'
            body = f"import time\nwith open({str(marker)!r}, 'a') as f:\n    f.write('one')\ntime.sleep(60)\nreturn 0"
            supervisor = await self.make(after_ready(body), seconds=PASS_SECONDS)
            self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
            self.assertFalse(marker.exists())
            supervisor.seconds = .6
            self.assertEqual(await supervisor.run(asyncio.Event()), 'uncertain')
            self.assertEqual(marker.read_text(), 'one')
            self.assertIsNone(supervisor.child)

    async def test_stale_duplicate_and_oversize_done_fail_closed(self):
        for change in ("done['generation']='old'", "done['round']=0", "done['round']=True", "done['extra']='bad'", "done['result']='0'"):
            code = """import json,os,sys
print(json.dumps({'type':'READY','generation':os.environ['_FCA_PUSH_GENERATION']}),flush=True)
run=json.loads(input())
done={'type':'DONE','generation':run['generation'],'round':run['round'],'result':0}
""" + change + "\nprint(json.dumps(done),flush=True)\nimport time;time.sleep(60)"
            supervisor = Supervisor([sys.executable, '-B', '-c', code], seconds=1)
            self.assertEqual(await supervisor.run(asyncio.Event()), 'uncertain')
            self.assertIsNone(supervisor.child)
        code = "import sys,time;sys.stdout.write('x'*4096+'\\n');sys.stdout.flush();time.sleep(60)"
        supervisor = Supervisor([sys.executable,'-B','-c',code],seconds=1)
        self.assertEqual(await supervisor.run(asyncio.Event()), 'uncertain')
        self.assertIsNone(supervisor.child)

    async def test_idle_stop_closes_process_and_pipes(self):
        supervisor = await self.make()
        self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
        child = supervisor.child
        self.assertTrue(await supervisor.close())
        self.assertEqual(child.returncode, 0)
        self.assertTrue(child.stdin.is_closing())
        self.assertTrue(await supervisor.close())

    async def test_failed_reap_quarantines_and_prevents_new_work(self):
        supervisor = Supervisor()
        child = Mock(returncode=None)
        supervisor.child = child
        supervisor._running = True
        with patch.object(supervisor, '_wait_exit', new=AsyncMock(return_value=False)):
            self.assertFalse(await supervisor.close())
        child.terminate.assert_called_once()
        child.kill.assert_called_once()
        self.assertTrue(supervisor.quarantined)
        self.assertEqual(await supervisor.run(asyncio.Event()), 'stopped')
        self.assertIs(supervisor.child, child)

    async def test_slow_spawn_deadline_and_late_child_are_quarantined(self):
        gate = asyncio.Event()
        child = Mock(returncode=None)
        async def spawn(*args, **kwargs):
            await gate.wait()
            return child
        supervisor = Supervisor(seconds=.05)
        with patch('native_push_process.asyncio.create_subprocess_exec', side_effect=spawn):
            self.assertEqual(await supervisor.run(asyncio.Event()), 'uncertain')
            self.assertTrue(supervisor.quarantined)
            self.assertEqual(await supervisor.run(asyncio.Event()), 'stopped')
            gate.set()
            await asyncio.sleep(.02)
            child.kill.assert_called_once()

    async def test_parent_pipe_eof_kills_blocked_child(self):
        supervisor = await self.make('import time;time.sleep(60);return 0')
        task = asyncio.create_task(supervisor.run(asyncio.Event()))
        while supervisor._round == 0:
            await asyncio.sleep(.01)
        supervisor.child.stdin.close()
        self.assertIn(await asyncio.wait_for(task, 2), ('failed', 'uncertain'))
        self.assertIsNone(supervisor.child)

    async def test_two_supervisors_have_distinct_children(self):
        first, second = await self.make(), await self.make()
        self.assertEqual(await asyncio.gather(first.run(asyncio.Event()), second.run(asyncio.Event())), ['complete', 'complete'])
        self.assertNotEqual(first.child.pid, second.child.pid)
        self.assertNotEqual(first._generation, second._generation)

    async def test_elapsed_startup_deadline_terminates_without_run(self):
        env = {**os.environ, '_FCA_PUSH_GENERATION':'expired',
               '_FCA_PUSH_START_DEADLINE':str(time.monotonic())}
        child = await asyncio.create_subprocess_exec(*command(), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env)
        try:
            self.assertEqual(await asyncio.wait_for(child.wait(), PASS_SECONDS), 124)
        finally:
            child.stdin.close()

    async def test_independent_watchdog_without_parent_supervision(self):
        generation = 'synthetic'
        # Use the normal startup budget. Measure the blocked RUN only once
        # the interpreter is ready, independently of import and spawn cost.
        env = {**os.environ, '_FCA_PUSH_GENERATION': generation,
               '_FCA_PUSH_START_DEADLINE': str(time.monotonic() + PASS_SECONDS)}
        child = await asyncio.create_subprocess_exec(*command('import time;time.sleep(60);return 0'),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env)
        self.assertEqual(_decode(await child.stdout.readline())['type'], 'READY')
        deadline = time.monotonic() + .5
        child.stdin.write(_encode({'type':'RUN','generation':generation,'round':1,'deadline':deadline,'diagnostics':{}}))
        await child.stdin.drain()
        self.assertEqual(await asyncio.wait_for(child.wait(),2),124)
        self.assertGreaterEqual(time.monotonic(), deadline)
        child.stdin.close()

    async def test_duplicate_run_is_terminal_no_queue(self):
        generation = 'synthetic'
        deadline = time.monotonic() + 3
        env = {**os.environ, '_FCA_PUSH_GENERATION':generation, '_FCA_PUSH_START_DEADLINE':str(deadline)}
        child = await asyncio.create_subprocess_exec(*command('import time;time.sleep(1);return 0'),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env)
        self.assertEqual(_decode(await child.stdout.readline())['type'], 'READY')
        message=_encode({'type':'RUN','generation':generation,'round':1,'deadline':deadline,'diagnostics':{}})
        child.stdin.write(message+message)
        await child.stdin.drain()
        self.assertEqual(await asyncio.wait_for(child.wait(),2),1)
        child.stdin.close()

    async def test_config_provider_lifetime_is_per_pass_connection_is_not(self):
        from native_push_process import ChildConnections, child_pass
        pool=ChildConnections()
        with patch('native_push_outbox.enabled',return_value=True), patch('native_push_security.Config.load') as config, \
                patch('native_push_fcm.Fcm') as fcm, patch('native_push_worker.run_once') as run, \
                patch('native_push_cleanup.cleanup'), patch.object(pool,'close') as close:
            for _ in range(3):
                self.assertEqual(child_pass(pool=pool),0)
            self.assertEqual(config.call_count,3)
            self.assertEqual(fcm.call_count,3)
            self.assertEqual(fcm.return_value.close.call_count,3)
            self.assertTrue(all(call.args[0] is pool for call in run.call_args_list))
            close.assert_not_called()

    async def test_actual_parent_death_ends_child_during_work(self):
        # A separate local reaper avoids leaving an orphan zombie in Linux CI.
        # The control pipe's only writer belongs to the process that dies.
        parent = """import os,subprocess,time
from tests.native_push_process_support import command
from native_push_process import _decode,_encode
generation='orphan-test';deadline=time.monotonic()+20
env={**os.environ,'_FCA_PUSH_GENERATION':generation,'_FCA_PUSH_START_DEADLINE':str(deadline)}
p=subprocess.Popen(command('import time;time.sleep(60);return 0'),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env)
assert _decode(p.stdout.readline())['type']=='READY'
p.stdin.write(_encode({'type':'RUN','generation':generation,'round':1,'deadline':deadline,'diagnostics':{}}));p.stdin.flush()
print(p.pid,flush=True)
os._exit(0)
"""
        reaper = f"""import os,sys,subprocess,time,ctypes
if sys.platform.startswith('linux'):
 assert ctypes.CDLL(None).prctl(36,1,0,0,0)==0
p=subprocess.Popen([sys.executable,'-B','-c',{parent!r}],stdout=subprocess.PIPE)
pid=int(p.stdout.readline());assert p.wait(timeout=3)==0
end=time.monotonic()+3
if sys.platform.startswith('linux'):
 while time.monotonic()<end:
  found,status=os.waitpid(pid,os.WNOHANG)
  if found:
   assert os.waitstatus_to_exitcode(status)==124
   break
  time.sleep(.01)
 else:raise AssertionError('Orphan child survived parent death')
elif os.name=='nt':
 kernel=ctypes.windll.kernel32
 handle=kernel.OpenProcess(0x100000,False,pid)
 if handle:
  assert kernel.WaitForSingleObject(handle,3000)==0
  kernel.CloseHandle(handle)
else:
 while time.monotonic()<end:
  try:os.kill(pid,0)
  except ProcessLookupError:break
  time.sleep(.01)
 else:raise AssertionError('Orphan child survived parent death')
"""
        proc=await asyncio.create_subprocess_exec(sys.executable,'-B','-c',reaper,
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        out,err=await asyncio.wait_for(proc.communicate(),6)
        self.assertEqual(proc.returncode,0,err.decode())

    def test_protocol_framing(self):
        for bad in (b'', b'{}', b'[]\n', b'x'*2049+b'\n'):
            with self.assertRaises(ValueError):
                _decode(bad)
        with self.assertRaises(ValueError):
            _encode({'x': 'x'*2048})


@unittest.skipUnless(os.getenv('AI_TEST_DATABASE_URL'), 'Disposable local PostgreSQL required')
class PersistentPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import psycopg
        self.dsn = os.environ['AI_TEST_DATABASE_URL']
        parsed = urlsplit(self.dsn)
        self.assertIn(parsed.hostname, ('127.0.0.1', 'localhost', '::1'))
        self.assertEqual(parsed.path, '/test_gemini')
        self.table = 'persistent_probe_' + uuid4().hex
        self.db = psycopg.connect(self.dsn, autocommit=True)
        self.db.execute(f'CREATE TABLE {self.table}(n integer, pid integer)')
        self.env = patch.dict(os.environ, {'DATABASE_URL': self.dsn})
        self.env.start()
        self.supervisors = []

    async def asyncTearDown(self):
        for supervisor in self.supervisors:
            await supervisor.close()
        self.db.execute(f'DROP TABLE {self.table}')
        self.db.close()
        self.env.stop()

    def supervisor(self, body, seconds=3):
        supervisor = Supervisor(command(body), seconds=seconds)
        self.supervisors.append(supervisor)
        return supervisor

    def insert(self):
        return f"with pool.connection() as conn:\n    conn.execute('INSERT INTO {self.table} VALUES(1,pg_backend_pid())')\nreturn 0"

    async def test_same_pid_connection_idle_and_local_settings_reset(self):
        body = f"""with pool.connection() as conn:
    assert conn.prepare_threshold is None
    assert conn.execute('SHOW lock_timeout').fetchone()[0]=='1s'
    conn.execute("SET LOCAL lock_timeout='100ms'")
    conn.execute('INSERT INTO {self.table} VALUES(1,pg_backend_pid())')
return 0"""
        supervisor = self.supervisor(body)
        for _ in range(12):
            self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
        rows = self.db.execute(f'SELECT count(*),count(distinct pid),min(pid) FROM {self.table}').fetchone()
        self.assertEqual(rows[:2], (12,1))
        self.assertEqual(self.db.execute('SELECT state,xact_start FROM pg_stat_activity WHERE pid=%s',(rows[2],)).fetchone(), ('idle',None))

    async def test_disconnect_between_passes_never_replays_and_next_child_recovers(self):
        supervisor = self.supervisor(self.insert())
        self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
        pid = self.db.execute(f'SELECT pid FROM {self.table}').fetchone()[0]
        self.db.execute('SELECT pg_terminate_backend(%s)', (pid,))
        self.assertEqual(await supervisor.run(asyncio.Event()), 'failed')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],1)
        self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],2)

    async def test_database_stall_rolls_back_and_releases_locks(self):
        body = f"with pool.connection() as conn:\n    conn.execute('INSERT INTO {self.table} VALUES(1,pg_backend_pid())')\n    conn.execute('SELECT pg_sleep(60)')\nreturn 0"
        supervisor = self.supervisor(after_ready(body), seconds=PASS_SECONDS)
        self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],0)
        supervisor.seconds = .8
        self.assertEqual(await supervisor.run(asyncio.Event()), 'uncertain')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],0)
        with self.db.transaction():
            # A terminated client cannot cancel a server query instantly. The
            # unchanged 3000ms statement_timeout bounds release of its locks.
            self.db.execute("SET LOCAL lock_timeout='3500ms'")
            self.db.execute(f'LOCK TABLE {self.table} IN ACCESS EXCLUSIVE MODE')

    async def test_committed_effect_lost_done_not_replayed(self):
        body = self.insert().replace('return 0','import time\ntime.sleep(60)\nreturn 0')
        supervisor = self.supervisor(after_ready(body), seconds=PASS_SECONDS)
        self.assertEqual(await supervisor.run(asyncio.Event()), 'complete')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],0)
        supervisor.seconds = .8
        self.assertEqual(await supervisor.run(asyncio.Event()), 'uncertain')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],1)

    async def test_disconnect_during_transaction_rolls_back(self):
        body = f"with pool.connection() as conn:\n    conn.execute('INSERT INTO {self.table} VALUES(1,pg_backend_pid())')\n    conn.execute('SELECT pg_terminate_backend(pg_backend_pid())')\nreturn 0"
        supervisor=self.supervisor(body)
        self.assertEqual(await supervisor.run(asyncio.Event()),'failed')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],0)
        self.assertIsNone(supervisor.child)

    async def test_commit_failure_is_not_replayed(self):
        self.db.execute(f'ALTER TABLE {self.table} ADD CONSTRAINT unique_n UNIQUE(n) DEFERRABLE INITIALLY DEFERRED')
        body = f"with pool.connection() as conn:\n    conn.execute('INSERT INTO {self.table} VALUES(1,pg_backend_pid()),(1,pg_backend_pid())')\nreturn 0"
        supervisor=self.supervisor(body)
        self.assertEqual(await supervisor.run(asyncio.Event()),'failed')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],0)
        self.assertIsNone(supervisor.child)

    async def test_unknown_commit_result_does_not_replay(self):
        # Commit really reaches local PostgreSQL, but the transaction adapter
        # reports a lost acknowledgement. The Supervisor must not repeat RUN.
        body = f"""import psycopg
from contextlib import contextmanager
original=psycopg.connect
class Uncertain(psycopg.Connection):
    @contextmanager
    def transaction(self,*args,**kwargs):
        with super().transaction(*args,**kwargs) as tx:
            yield tx
        raise psycopg.OperationalError('Synthetic lost commit acknowledgement')
psycopg.connect=Uncertain.connect
with pool.connection() as conn:
    conn.execute('INSERT INTO {self.table} VALUES(1,pg_backend_pid())')
return 0"""
        supervisor=self.supervisor(body)
        self.assertEqual(await supervisor.run(asyncio.Event()),'failed')
        self.assertEqual(self.db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0],1)
        self.assertIsNone(supervisor.child)

    async def test_two_workers_claim_once_with_skip_locked(self):
        self.db.execute(f'INSERT INTO {self.table} VALUES(0,0)')
        body = f"""with pool.connection() as conn:
    row=conn.execute('SELECT n FROM {self.table} WHERE n=0 FOR UPDATE SKIP LOCKED').fetchone()
    if row:
        conn.execute('UPDATE {self.table} SET n=1,pid=pg_backend_pid() WHERE n=0')
return 0"""
        a,b=self.supervisor(body),self.supervisor(body)
        self.assertEqual(await asyncio.gather(a.run(asyncio.Event()),b.run(asyncio.Event())), ['complete','complete'])
        self.assertEqual(self.db.execute(f'SELECT n FROM {self.table}').fetchall(),[(1,)])
