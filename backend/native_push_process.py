"""Persistent, deadline-bounded Native Push child. Unknown work is never replayed."""
import asyncio
from contextlib import contextmanager, redirect_stdout
import json
import logging
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time

from native_push_diagnostics import Channel, PORT, KEY, PASS

PASS_SECONDS = 20.0
REAP_SECONDS = 1.0
MAX_MESSAGE = 2048
DIAGNOSTICS = (PORT, KEY, PASS)
log = logging.getLogger(__name__)


def _encode(value):
    data = (json.dumps(value, separators=(',', ':'), allow_nan=False) + '\n').encode('ascii')
    if len(data) > MAX_MESSAGE:
        raise ValueError('IPC size')
    return data


def _decode(data):
    if not data or len(data) > MAX_MESSAGE or not data.endswith(b'\n'):
        raise ValueError('IPC framing')
    value = json.loads(data)
    if type(value) is not dict:
        raise ValueError('IPC schema')
    return value


class Supervisor:
    def __init__(self, command=None, seconds=PASS_SECONDS):
        self.command = command or [sys.executable, '-B', '-m', 'native_push_process', '--serve']
        self.seconds = min(seconds, PASS_SECONDS)
        self.child = None
        self.quarantined = False
        self._running = False
        self._spawn = None
        self._environment = None
        self._generation = None
        self._round = 0

    async def _bounded(self, awaitable, deadline, stop):
        task = asyncio.ensure_future(awaitable)
        try:
            while not task.done():
                if stop.is_set() or time.monotonic() >= deadline:
                    raise TimeoutError
                await asyncio.wait({task}, timeout=min(.025, max(0, deadline-time.monotonic())))
            if stop.is_set() or time.monotonic() >= deadline:
                raise TimeoutError
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                # Reads/drains are cancellable; process creation itself is shielded.
                await asyncio.gather(task, return_exceptions=True)

    async def _wait_exit(self, seconds):
        end = time.monotonic() + seconds
        while self.child.returncode is None and time.monotonic() < end:
            await asyncio.sleep(.025)
        return self.child.returncode is not None

    async def close(self):
        if self._spawn is not None:
            # Do not cancel spawn: an OS child may exist before the await returns.
            done, _ = await asyncio.wait({self._spawn}, timeout=REAP_SECONDS)
            if not done:
                self.quarantined = True
                return False
            try:
                self.child = self._spawn.result()
            except (OSError, asyncio.CancelledError):
                pass
            self._spawn = None
        if self.child is None:
            return True
        child = self.child
        if self.quarantined and child.returncode is None:
            return False
        if child.returncode is None and not self._running:
            try:
                child.stdin.write(_encode({'type': 'STOP', 'generation': self._generation}))
                child.stdin.close()
                await self._wait_exit(REAP_SECONDS)
            except (OSError, RuntimeError):
                pass
        if child.returncode is None:
            try:
                child.terminate()
            except ProcessLookupError:
                pass
            if not await self._wait_exit(REAP_SECONDS):
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
                if not await self._wait_exit(REAP_SECONDS):
                    self.quarantined = True
                    log.error('native_push_child_quarantined')
                    return False
        if child.stdin is not None:
            child.stdin.close()
        await child.wait()  # Exit was already observed; reap and release pipe transports.
        self.child = None
        return True

    def _late_spawn(self, task):
        # A timed-out creation can complete later. Quarantine remains permanent.
        if self.quarantined and not task.cancelled() and task.exception() is None:
            child = task.result()
            if child.returncode is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass

    async def run(self, stop, *, urgent=False):
        if self.quarantined or self._running or stop.is_set():
            return 'stopped'
        self._running = True
        deadline = time.monotonic() + self.seconds
        diagnostics = Channel()
        termination = 'child_failed'
        healthy = False
        try:
            env = diagnostics.environment()
            base = {k: v for k, v in env.items() if k not in DIAGNOSTICS}
            if self.child is not None and (self.child.returncode is not None or base != self._environment):
                if not await self.close():
                    return 'failed'
            if self.child is None:
                self._generation = secrets.token_hex(16)
                self._round = 0
                self._environment = base
                spawn_env = {**base, '_FCA_PUSH_GENERATION': self._generation,
                             '_FCA_PUSH_START_DEADLINE': str(deadline)}
                self._spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                    *self.command, cwd=str(Path(__file__).resolve().parent),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, limit=MAX_MESSAGE,
                    env=spawn_env, close_fds=True,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)))
                self._spawn.add_done_callback(self._late_spawn)
                self.child = await self._bounded(asyncio.shield(self._spawn), deadline, stop)
                self._spawn = None
                ready = _decode(await self._bounded(self.child.stdout.readline(), deadline, stop))
                if ready != {'type': 'READY', 'generation': self._generation}:
                    raise ValueError('IPC ready')
            self._round += 1
            command = {'type': 'WAKE' if urgent else 'RUN', 'generation': self._generation, 'round': self._round,
                       'deadline': deadline, 'diagnostics': {k: env[k] for k in DIAGNOSTICS if k in env}}
            self.child.stdin.write(_encode(command))
            await self._bounded(self.child.stdin.drain(), deadline, stop)
            done = _decode(await self._bounded(self.child.stdout.readline(), deadline, stop))
            if set(done) != {'type', 'generation', 'round', 'result'} or done['type'] != 'DONE' or \
                    done['generation'] != self._generation or type(done['round']) is not int or \
                    done['round'] != self._round or type(done['result']) is not int or done['result'] not in (0, 1):
                raise ValueError('IPC done')
            healthy = done['result'] == 0
            termination = 'completed' if healthy else 'child_failed'
            return 'complete' if healthy else 'failed'
        except TimeoutError:
            termination = 'shutdown' if stop.is_set() else 'deadline'
            return 'uncertain'
        except (OSError, ValueError, RuntimeError):
            code = self.child.returncode if self.child is not None else None
            termination = 'deadline' if code == 124 else 'child_failed'
            return 'uncertain' if self.child is not None and (code is None or code == 124 or code < 0) else 'failed'
        finally:
            try:
                if not healthy:
                    await self.close()
                diagnostics.report()
                diagnostics.summary(termination)
            finally:
                self._running = False
                diagnostics.close()


class ChildConnections:
    """One lazy connection owned by the child, with independent transactions."""
    def __init__(self):
        self._conn = None
        self.urgent = False
        self.drain = False
        self.next_full = 0.0

    def idle(self, project):
        from native_push_reminders import work_possible
        from psycopg import DataError
        from psycopg.pq import TransactionStatus

        conn = self._conn
        if self.urgent or self.drain or conn is None or time.monotonic() >= self.next_full:
            return False
        # A single read-only statement. Never commit another operation's work.
        if conn.info.transaction_status != TransactionStatus.IDLE:
            raise RuntimeError('Push connection not idle')
        conn.autocommit = True
        try:
            return not work_possible(conn, project)
        except DataError:
            # A malformed reminder must not block independent vehicle deliveries.
            return False
        finally:
            if not conn.closed:
                conn.autocommit = False

    def close(self):
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.close()

    @contextmanager
    def connection(self):
        import psycopg
        from psycopg.pq import TransactionStatus
        if self._conn is None:
            # Reuse must not introduce named statement state across transactions
            # on a transaction-mode shared pooler.
            self._conn = psycopg.connect(os.environ['DATABASE_URL'], connect_timeout=3, prepare_threshold=None,
                options='-c statement_timeout=3000 -c lock_timeout=1000')
        conn = self._conn
        try:
            # Commit/rollback at the original boundary, never around provider I/O.
            with conn.transaction():
                yield conn
        finally:
            # Never replay a failed transaction. A later independent operation may
            # acquire a replacement, as it could before connection reuse.
            if conn.closed or conn.broken or conn.info.transaction_status != TransactionStatus.IDLE:
                self.close()


def child_pass(platform="android", *, pool=None):
    from native_push_outbox import enabled
    if not enabled():
        return 0
    from native_push_security import Config
    from native_push_fcm import Fcm
    from native_push_worker import run_once
    from native_push_cleanup import cleanup
    provider = None
    owned = pool is None
    try:
        config = Config.load(platform)
        provider = Fcm(config)
        if pool is None:
            pool = ChildConnections()
        if pool.idle(config.project):
            return 0
        active = run_once(pool, config, provider)
        full_batch = cleanup(pool)
        pool.drain = active or full_batch
        if time.monotonic() >= pool.next_full:
            pool.next_full = time.monotonic() + 120
        return 0
    except Exception:
        # Never serialize child exception/connection/provider content to parent.
        return 1
    finally:
        try:
            if owned and pool is not None:
                pool.close()
        finally:
            if provider is not None:
                provider.close()




def serve(run_pass=None):
    """One owner thread for DB; independent control reader and deadline watchdog.

    Parent EOF is observed even while DB/provider code is blocked. State and the
    watchdog share a condition, so an expired old round cannot kill a new round.
    """
    generation = os.environ.pop('_FCA_PUSH_GENERATION')
    startup = float(os.environ.pop('_FCA_PUSH_START_DEADLINE'))
    if not math.isfinite(startup) or startup > time.monotonic() + PASS_SECONDS:
        return 2
    source, sink = sys.stdin.buffer, sys.stdout.buffer
    condition = threading.Condition()
    state = {'command': None, 'busy': False, 'round': 0, 'stop': False, 'deadline': startup}

    def watchdog():
        with condition:
            while True:
                deadline = state['deadline']
                if deadline is None:
                    condition.wait()
                elif time.monotonic() >= deadline:
                    os._exit(124)
                else:
                    condition.wait(deadline - time.monotonic())

    def reader():
        try:
            while True:
                raw = source.readline(MAX_MESSAGE + 1)
                with condition:
                    if not raw:
                        if state['busy']:
                            os._exit(124)
                        state['stop'] = True
                        state['deadline'] = time.monotonic() + REAP_SECONDS
                        condition.notify_all()
                        return
                    command = _decode(raw)
                    if command == {'type': 'STOP', 'generation': generation}:
                        if state['busy']:
                            os._exit(124)
                        state['stop'] = True
                        state['deadline'] = time.monotonic() + REAP_SECONDS
                        condition.notify_all()
                        return
                    if set(command) != {'type', 'generation', 'round', 'deadline', 'diagnostics'} or \
                            command['type'] not in ('RUN', 'WAKE') or command['generation'] != generation or \
                            type(command['round']) is not int or command['round'] != state['round'] + 1 or \
                            state['busy'] or state['stop']:
                        raise ValueError('IPC command')
                    deadline = command['deadline']
                    if type(deadline) not in (float, int) or not math.isfinite(deadline) or \
                            not time.monotonic() < deadline <= time.monotonic() + PASS_SECONDS:
                        raise ValueError('IPC deadline')
                    values = command['diagnostics']
                    if type(values) is not dict or not set(values) <= set(DIAGNOSTICS) or \
                            any(type(v) is not str or len(v) > 128 for v in values.values()):
                        raise ValueError('IPC diagnostics')
                    state.update(command=command, busy=True, round=command['round'], deadline=deadline)
                    condition.notify_all()
        except Exception:
            os._exit(1)  # Protocol failure is terminal, never a replay request.

    threading.Thread(target=watchdog, name='push-deadline', daemon=True).start()
    threading.Thread(target=reader, name='push-control', daemon=True).start()
    pool = ChildConnections()
    if run_pass is None:
        run_pass = lambda pool: child_pass(pool=pool)
    try:
        sink.write(_encode({'type': 'READY', 'generation': generation})); sink.flush()
        while True:
            with condition:
                while state['command'] is None and not state['stop']:
                    condition.wait()
                if state['stop']:
                    return 0
                command = state['command']
                state['command'] = None
            for key in DIAGNOSTICS:
                os.environ.pop(key, None)
            os.environ.update(command['diagnostics'])
            try:
                # stdout is reserved for IPC; incidental library output remains private.
                with redirect_stdout(sys.stderr):
                    pool.urgent = command['type'] == 'WAKE'
                    result = run_pass(pool)
                if pool._conn is not None:
                    from psycopg.pq import TransactionStatus
                    if pool._conn.closed or pool._conn.broken or pool._conn.info.transaction_status != TransactionStatus.IDLE:
                        raise RuntimeError('Non-idle connection at boundary')
                if result not in (0, 1):
                    raise ValueError('Invalid pass result')
            except Exception:
                result = 1
            finally:
                for key in DIAGNOSTICS:
                    os.environ.pop(key, None)
            with condition:
                state['busy'] = False
            # Never hold the watchdog lock during pipe I/O. Keep this round's
            # deadline until DONE is flushed; a next RUN may arrive immediately.
            sink.write(_encode({'type': 'DONE', 'generation': generation,
                                'round': command['round'], 'result': result})); sink.flush()
            with condition:
                if state['round'] == command['round'] and not state['stop']:
                    state['deadline'] = None if result == 0 else time.monotonic() + REAP_SECONDS
                condition.notify_all()
            if result:
                return 1
    finally:
        pool.close()


if __name__ == '__main__':
    if sys.argv[1:] == ['--serve']:
        raise SystemExit(serve())
    # Kept for focused one-pass diagnostics/tests, not the production Supervisor.
    watchdog = threading.Timer(PASS_SECONDS, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    raise SystemExit(child_pass('ios') if sys.argv[1:] == ['--run-pass-ios'] else
                     child_pass() if sys.argv[1:] == ['--run-pass'] else 2)
