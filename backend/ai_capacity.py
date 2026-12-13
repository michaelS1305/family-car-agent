"""PostgreSQL permits; a consent transaction lock fences each bounded provider call."""
from contextlib import ExitStack
from psycopg_pool import PoolTimeout
from psycopg import Error as DatabaseError
import logging
import time
from uuid import uuid4
from deletion_gate import require_request
from environment import resolve_environment
import ai_budget
import ai_consent
from agent_diagnostics import event, operational_logger


logger = operational_logger('fca.ai.capacity')
ATTEMPT_SECONDS = 75
FINALIZATION_RESERVE_SECONDS = 5
UNCERTAINTY_SECONDS = 45


class CapacityUnavailable(Exception):
    pass


class AttemptExpired(Exception):
    pass


def acquire(pool, request_id, token, environment, amount):
    permit_id = str(uuid4())
    with pool.connection() as conn:
        with conn.transaction():
            require_request(conn, request_id)
            # Consistent order: identity fence, budget policy/request, capacity policy.
            user=conn.execute('SELECT user_id FROM chat_requests WHERE id=%s',(request_id,)).fetchone()
            ai_consent.require(conn,user[0])
            ai_budget.reserve(conn, environment, request_id, token, permit_id, amount)
            ai_budget.cleanup(conn)
            policy = conn.execute(
                "SELECT max_concurrency FROM ai_capacity_policies "
                "WHERE capacity_pool = 'ai-default' FOR UPDATE"
            ).fetchone()
            if not policy:
                raise CapacityUnavailable()
            request = conn.execute(
                "SELECT EXTRACT(EPOCH FROM (lease_expires_at - INTERVAL '45 seconds' "
                "- clock_timestamp())) FROM chat_requests "
                "WHERE id = %s AND lease_token = %s AND status = 'processing' FOR UPDATE",
                (request_id, token),
            ).fetchone()
            if not request or float(request[0]) <= FINALIZATION_RESERVE_SECONDS:
                raise AttemptExpired()
            # Bounded cleanup; expired rows do not count even if not yet deleted.
            conn.execute(
                "DELETE FROM ai_call_permits WHERE permit_id IN "
                "(SELECT permit_id FROM ai_call_permits "
                "WHERE expires_at <= clock_timestamp() ORDER BY expires_at LIMIT 100) "
                "AND expires_at <= clock_timestamp()"
            )
            conn.execute(
                "DELETE FROM ai_call_permits WHERE chat_request_id = %s "
                "AND expires_at <= clock_timestamp()", (request_id,),
            )
            occupied = conn.execute(
                "SELECT count(*), COALESCE(bool_or(chat_request_id = %s), false) "
                "FROM ai_call_permits WHERE capacity_pool = 'ai-default' "
                "AND expires_at > clock_timestamp()", (request_id,),
            ).fetchone()
            if occupied[0] >= policy[0] or occupied[1]:
                raise CapacityUnavailable()
            conn.execute(
                "INSERT INTO ai_call_permits "
                "(permit_id, chat_request_id, attempt_token, capacity_pool, acquired_at, expires_at) "
                "SELECT %s, id, %s, 'ai-default', clock_timestamp(), lease_expires_at "
                "FROM chat_requests WHERE id = %s", (permit_id, token, request_id),
            )
    return permit_id, float(request[0])


def finish(pool, permit_id, token, uncertain=False):
    with pool.connection() as conn:
        if uncertain:
            conn.execute(
                "UPDATE ai_call_permits SET expires_at = GREATEST(expires_at, "
                "clock_timestamp() + INTERVAL '45 seconds') "
                "WHERE permit_id = %s AND attempt_token = %s", (permit_id, token),
            )
        else:
            conn.execute(
                "DELETE FROM ai_call_permits WHERE permit_id = %s AND attempt_token = %s",
                (permit_id, token),
            )


class ProviderCalls:
    def __init__(self, pool, request_id, token, public_request_id, started):
        self.pool, self.request_id, self.token = pool, request_id, token
        self.public_request_id = public_request_id
        self.deadline = started + ATTEMPT_SECONDS

    def __call__(self, generate, **kwargs):
        environment = resolve_environment()
        event('admission','started',request_id=self.public_request_id)
        amount = ai_budget.reservation(kwargs)
        if self.deadline - time.monotonic() <= FINALIZATION_RESERVE_SECONDS:
            raise AttemptExpired()
        permit_id, db_remaining = acquire(self.pool, self.request_id, self.token, environment, amount)
        event('budget','reserved',request_id=self.public_request_id,count=amount)
        event('capacity','accepted',request_id=self.public_request_id,count=int(db_remaining),level=logging.DEBUG)
        remaining = min(db_remaining, self.deadline - time.monotonic())
        if remaining <= FINALIZATION_RESERVE_SECONDS:
            ai_budget.finish(self.pool, permit_id, not_sent=True)
            finish(self.pool, permit_id, self.token)
            raise AttemptExpired()
        kwargs['timeout'] = min(30.0, remaining - FINALIZATION_RESERVE_SECONDS)
        started = time.monotonic()
        outcome = 'uncertain'
        status = None
        response = None
        dispatch_attempted = False
        def mark_dispatched(conn):
            nonlocal dispatch_attempted
            dispatch_attempted = True
            ai_budget.dispatched_on_connection(conn, permit_id)
        try:
            try:
                # Borrow ledger capacity before the fence, with bounded waits.
                # Commit and RETURN the ledger slot before provider I/O. This
                # avoids every provider holder waiting for another pool slot.
                with ExitStack() as ledger_scope:
                    ledger=ledger_scope.enter_context(self.pool.connection(timeout=1))
                    with ai_consent.dispatch_guard(self.pool,self.request_id):
                        remaining = self.deadline - time.monotonic()
                        if remaining <= FINALIZATION_RESERVE_SECONDS:
                            raise AttemptExpired()
                        kwargs['timeout'] = min(kwargs['timeout'], remaining - FINALIZATION_RESERVE_SECONDS)
                        mark_dispatched(ledger)
                        ledger_scope.close()
                        event('provider','started',request_id=self.public_request_id)
                        response = generate(**kwargs)
            except Exception as error:
                if not dispatch_attempted:
                    ai_budget.finish(self.pool,permit_id,not_sent=True)
                    outcome='not_sent'
                    if isinstance(error,(PoolTimeout,DatabaseError)):
                        raise CapacityUnavailable() from error
                raise
            outcome = 'completed'
            status = 200
            return response
        except Exception as error:
            # HTTP error response is definite; unknown transport/SDK failures are not.
            if type(error).__module__.startswith('openai') and isinstance(getattr(error, 'status_code', None), int):
                outcome = 'provider_error'
                value=error.status_code
                status=value if 100<=value<=599 else None
            raise
        finally:
            event('provider','completed' if outcome=='completed' else 'failed' if outcome=='provider_error' else 'blocked' if outcome=='not_sent' else 'unknown',request_id=self.public_request_id,
                  elapsed_ms=int((time.monotonic()-started)*1000))
            logger.info(
                'operation=ai_call request_id=%s latency_ms=%d outcome=%s http_status=%s provider=openai model=gpt-6.1-sol reasoning=low service_tier=default',
                self.public_request_id, int((time.monotonic() - started) * 1000), outcome, status,
            )
            try:
                ai_budget.finish(self.pool, permit_id, response)
            finally:
                finish(self.pool, permit_id, self.token, uncertain=outcome == 'uncertain')
