"""One spawned interpreter per pass: no inherited DB sockets or detached sends.

The hard deadline covers process startup, DB acquisition, OAuth, FCM and commit.
No work is replayed when termination leaves an ambiguous committed lease.
"""
import asyncio
from contextlib import contextmanager
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from native_push_diagnostics import Channel

PASS_SECONDS = 20.0
REAP_SECONDS = 1.0
log = logging.getLogger(__name__)


class Supervisor:
    def __init__(self, command=None, seconds=PASS_SECONDS):
        self.command = command or [sys.executable, '-B', '-m', 'native_push_process', '--run-pass']
        self.seconds = seconds
        self.child = None
        self.quarantined = False

    async def _wait_exit(self, seconds):
        end = time.monotonic() + seconds
        while self.child.poll() is None and time.monotonic() < end:
            await asyncio.sleep(.025)
        return self.child.poll() is not None

    async def close(self):
        if self.child is None:
            return True
        if self.quarantined and self.child.poll() is None:
            return False
        if self.child.poll() is None:
            try:
                self.child.terminate()
            except OSError:
                pass
            if not await self._wait_exit(REAP_SECONDS):
                try:
                    self.child.kill()
                except OSError:
                    pass
                if not await self._wait_exit(REAP_SECONDS):
                    # Fail closed: never spawn a replacement while a child may live.
                    self.quarantined = True
                    log.error('native_push_child_quarantined')
                    return False
        self.child = None  # poll() reaps the exited child; no unbounded wait().
        return True

    async def run(self, stop):
        if self.quarantined or self.child is not None or stop.is_set():
            return 'stopped'
        deadline = time.monotonic() + self.seconds
        diagnostics = Channel()
        termination = 'child_failed'
        try:
            # One trusted project per environment; each pass handles both native platforms.
            command = self.command
            self.child = subprocess.Popen(command, cwd=str(Path(__file__).resolve().parent),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=diagnostics.environment(), close_fds=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            while self.child.poll() is None:
                if stop.is_set() or time.monotonic() >= deadline:
                    termination = 'shutdown' if stop.is_set() else 'deadline'
                    return 'uncertain'
                await asyncio.sleep(.025)
            code = self.child.returncode
            termination = 'completed' if code == 0 else 'deadline' if code == 124 else 'child_failed'
            return 'complete' if code == 0 else ('uncertain' if code == 124 or code < 0 else 'failed')
        except OSError:
            return 'failed'
        finally:
            try:
                await self.close()
                diagnostics.report()
                diagnostics.summary(termination)
            finally:
                diagnostics.close()


class ChildConnections:
    """One lazy connection per child pass, with independent transactions."""
    def __init__(self):
        self._conn = None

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


def child_pass(platform="android"):
    from native_push_outbox import enabled
    if not enabled():
        return 0
    from native_push_security import Config
    from native_push_fcm import Fcm
    from native_push_worker import run_once
    from native_push_cleanup import cleanup
    provider = pool = None
    try:
        config = Config.load(platform)
        provider = Fcm(config)
        pool = ChildConnections()
        run_once(pool, config, provider)
        cleanup(pool)
        return 0
    except Exception:
        # Never serialize child exception/connection/provider content to parent.
        return 1
    finally:
        try:
            if pool is not None:
                pool.close()
        finally:
            if provider is not None:
                provider.close()


if __name__ == '__main__':
    # Also bound an orphan if the supervising web process dies abruptly.
    watchdog = threading.Timer(PASS_SECONDS, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    raise SystemExit(child_pass('ios') if sys.argv[1:] == ['--run-pass-ios'] else
                     child_pass() if sys.argv[1:] == ['--run-pass'] else 2)
