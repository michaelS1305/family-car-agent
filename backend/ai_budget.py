"""Atomic inference reservations on the existing admission transaction."""
import json
import os
import logging
from ai_usage import PRICING_VERSION, INPUT_RATE, READ_RATE, WRITE_RATE, OUTPUT_RATE, usage
from agent_diagnostics import event
from ai_request_encoding import MAX_REQUEST_BYTES, request_bytes

logger = logging.getLogger('fca.ai.budget')


class BudgetUnavailable(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def maintain(pool):
    """True only after a committed, drained batch; otherwise retry next pass."""
    try:
        with pool.connection() as conn:
            with conn.transaction():
                conn.execute("SET LOCAL lock_timeout='1s'")
                conn.execute("SET LOCAL statement_timeout='5s'")
                drained = cleanup(conn)
        return drained
    except Exception:
        logger.warning('operation=ai_retention outcome=retry reason=MAINTENANCE_UNAVAILABLE')
        return False


def reservation(kwargs):
    raw = request_bytes(kwargs)
    if len(raw) > MAX_REQUEST_BYTES or kwargs.get('max_output_tokens') != 2048:
        raise BudgetUnavailable('AI_INPUT_LIMIT')
    if (kwargs.get('model') != 'gpt-6.1-sol' or kwargs.get('reasoning') != {'effort':'low'}
            or kwargs.get('service_tier') != 'default' or kwargs.get('store') is not False
            or kwargs.get('parallel_tool_calls') is not False or kwargs.get('tool_choice') != 'required'
            or kwargs.get('prompt_cache_options') != {'mode':'explicit','ttl':'30m'}):
        raise BudgetUnavailable('AI_PROVIDER_CONFIGURATION_INVALID')
    # Byte upper bound plus framing allowance, doubled; never assume a cache hit.
    return 2 * ((len(raw) + 4096) * WRITE_RATE + 2048 * OUTPUT_RATE)


def _billing_enabled():
    return os.getenv('FCA_BILLING_QUOTAS_ENABLED') == '1'


def reserve(conn, environment, request_id, token, call_id, amount, *, principal=None):
    policy = conn.execute('''SELECT enabled,monthly_budget_nano,daily_messages,monthly_messages
        FROM ai_budget_policies WHERE environment=%s FOR UPDATE''', (environment,)).fetchone()
    if not policy or not policy[0]:
        raise BudgetUnavailable('AI_POLICY_UNAVAILABLE')
    row = conn.execute('''SELECT user_id FROM chat_requests
        WHERE id=%s AND lease_token=%s AND status='processing' FOR UPDATE''', (request_id, token)).fetchone()
    # The locked attempt must still belong to the identity whose consent was checked.
    if not row or (principal is not None and principal[0] != row[0]):
        raise BudgetUnavailable('AI_ATTEMPT_UNAVAILABLE')
    user = row[0]
    day, month = conn.execute("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date, date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date").fetchone()
    prior = conn.execute('''SELECT quota_day,quota_month FROM ai_provider_calls
        WHERE environment=%s AND chat_request_id=%s AND state<>'cancelled' ORDER BY created_at LIMIT 1''', (environment, request_id)).fetchone()
    needs_plus = False
    if not prior:
        counts = quota_usage(conn, environment, user, day, month)
        needs_plus = counts[0] >= policy[2] or counts[1] >= policy[3]
        if needs_plus and not _billing_enabled():
            raise BudgetUnavailable('AI_USER_QUOTA_EXCEEDED')
    conn.execute('INSERT INTO ai_budget_periods(environment,month) VALUES(%s,%s) ON CONFLICT DO NOTHING', (environment, month))
    # One snapshot while holding the policy lock. Holds span all months.
    settled, held = conn.execute("""
        SELECT p.settled_nano, (SELECT COALESCE(sum(c.reserved_nano),0)
            FROM ai_provider_calls c WHERE c.environment=p.environment
            AND c.state IN ('reserved','dispatched','unknown'))
        FROM ai_budget_periods p WHERE p.environment=%s AND p.month=%s
    """, (environment, month)).fetchone()
    if settled + held + amount > policy[1]:
        raise BudgetUnavailable('AI_BUDGET_EXHAUSTED')
    insert = '''INSERT INTO ai_provider_calls
        (call_id,environment,chat_request_id,user_id,attempt_token,budget_month,quota_day,quota_month,reserved_nano,pricing_version,
         input_rate,read_rate,write_rate,output_rate)'''
    args = (call_id, environment, request_id, user, token, month, *(prior or (day, month)),
            amount, PRICING_VERSION, INPUT_RATE, READ_RATE, WRITE_RATE, OUTPUT_RATE)
    values = ','.join(['%s'] * len(args))
    if not needs_plus:
        conn.execute(insert + ' VALUES(' + values + ')', args)
        return

    from psycopg import Error
    from deletion_gate import IdentityUnavailable
    try:
        _reserve_plus(conn, environment, user, principal, policy, counts, day, insert, values, args)
    except (Error, IdentityUnavailable) as exc:
        # Leave the failed transaction for the caller to roll back. No fallback
        # reservation or provider dispatch on a concurrent update or DB failure.
        raise BudgetUnavailable('AI_POLICY_UNAVAILABLE') from exc


def _reserve_plus(conn, environment, user, principal, policy, counts, day, insert, values, args):
    from billing_entitlements import QUOTA_SQL, fence_quota_sources, quota_params
    if not principal or principal[0] != user or not principal[1]:
        raise BudgetUnavailable('AI_ATTEMPT_UNAVAILABLE')
    fence_quota_sources(conn, user, principal[1], environment)
    # Recheck the UTC window and expiry at admission, after any budget waits.
    result = conn.execute(insert + ' SELECT ' + values + ' FROM (' + QUOTA_SQL + """
        ) q WHERE q.until_at>clock_timestamp()
        AND (clock_timestamp() AT TIME ZONE 'UTC')::date=%s
        AND greatest(q.daily_messages,%s)>%s AND greatest(q.monthly_messages,%s)>%s
        RETURNING call_id""",
        args + quota_params(user, principal[1], environment)
        + (day, policy[2], counts[0], policy[3], counts[1]))
    if not result.fetchone():
        raise BudgetUnavailable('AI_USER_QUOTA_EXCEEDED')


def dispatched(pool, call_id):
    with pool.connection() as conn:
        dispatched_on_connection(conn, call_id)


def dispatched_on_connection(conn, call_id):
    row = conn.execute("UPDATE ai_provider_calls SET state='dispatched' WHERE call_id=%s AND state='reserved' RETURNING call_id", (call_id,)).fetchone()
    if not row:
        raise BudgetUnavailable('AI_LEDGER_INVALID')


def finish(pool, call_id, response=None, *, not_sent=False):
    values = usage(response)
    with pool.connection() as conn:
        with conn.transaction():
            identity = conn.execute('SELECT environment FROM ai_provider_calls WHERE call_id=%s', (call_id,)).fetchone()
            if not identity:
                raise BudgetUnavailable('AI_LEDGER_INVALID')
            conn.execute('SELECT environment FROM ai_budget_policies WHERE environment=%s FOR UPDATE', identity)
            row = conn.execute('SELECT state,budget_month,reserved_nano,input_rate,read_rate,write_rate,output_rate FROM ai_provider_calls WHERE call_id=%s FOR UPDATE', (call_id,)).fetchone()
            if row[0] in ('settled', 'cancelled'):
                return
            if not_sent:
                if row[0] != 'reserved':
                    raise BudgetUnavailable('AI_LEDGER_INVALID')
                conn.execute("UPDATE ai_provider_calls SET state='cancelled',finished_at=clock_timestamp() WHERE call_id=%s", (call_id,))
            elif values is None:
                conn.execute("UPDATE ai_provider_calls SET state='unknown' WHERE call_id=%s", (call_id,))
            else:
                amount = ((values['input']-values['cached']-values['written'])*row[3]
                          + values['cached']*row[4]+values['written']*row[5]+values['output']*row[6])
                conn.execute('''UPDATE ai_provider_calls SET state='settled',settled_nano=%s,
                    usage=%s::jsonb,finished_at=clock_timestamp() WHERE call_id=%s''', (amount, json.dumps(values), call_id))
                updated = conn.execute('UPDATE ai_budget_periods SET settled_nano=settled_nano+%s WHERE environment=%s AND month=%s RETURNING month', (amount, identity[0], row[1])).fetchone()
                if not updated:
                    raise BudgetUnavailable('AI_LEDGER_INVALID')
                if amount > row[2]:
                    conn.execute('UPDATE ai_budget_policies SET enabled=false WHERE environment=%s', identity)
                    logger.error('operation=ai_budget reason=RESERVATION_EXCEEDED')
    event('budget','cancelled' if not_sent else 'settled' if values is not None else 'unknown')


def cleanup(conn):
    """Bounded retention. Unknown obligations never expire or release automatically."""
    # After quota expiry and terminal chat state, financial history no longer
    # needs account/request/attempt linkage. Open recovery keeps its linkage.
    unlinked = conn.execute('''UPDATE ai_provider_calls SET user_id=NULL,chat_request_id=NULL,attempt_token=NULL
        WHERE call_id IN (SELECT c.call_id FROM ai_provider_calls c
          LEFT JOIN chat_requests r ON r.id=c.chat_request_id
          WHERE c.quota_month < date_trunc('month',clock_timestamp() AT TIME ZONE 'UTC')::date
          AND (r.id IS NULL OR r.status IN ('completed','failed'))
          AND (c.user_id IS NOT NULL OR c.chat_request_id IS NOT NULL OR c.attempt_token IS NOT NULL)
          ORDER BY c.created_at LIMIT 100)''').rowcount
    calls = conn.execute('''DELETE FROM ai_provider_calls WHERE call_id IN (
        SELECT call_id FROM ai_provider_calls WHERE state IN ('settled','cancelled')
        AND finished_at < clock_timestamp()-INTERVAL '12 months' ORDER BY finished_at LIMIT 100)
        AND state IN ('settled','cancelled')''').rowcount
    periods = conn.execute('''DELETE FROM ai_budget_periods p WHERE (environment,month) IN (
        SELECT environment,month FROM ai_budget_periods p2
        WHERE month < (clock_timestamp() AT TIME ZONE 'UTC')::date-INTERVAL '12 months'
        AND NOT EXISTS(SELECT 1 FROM ai_provider_calls c WHERE c.environment=p2.environment AND c.budget_month=p2.month)
        ORDER BY month LIMIT 100)''').rowcount
    return max(unlinked, calls, periods) < 100


def quota_usage(conn, environment, user, day, month):
    """The same logical-request counter used by admission and the read-only UI."""
    return conn.execute("""SELECT count(DISTINCT chat_request_id) FILTER (WHERE quota_day=%s),
        count(DISTINCT chat_request_id) FILTER (WHERE quota_month=%s)
        FROM ai_provider_calls WHERE environment=%s AND user_id=%s AND state<>'cancelled' """,
        (day,month,environment,user)).fetchone()


def quota_fraction(limit, used):
    remaining=max(0,limit-used)
    exhausted=limit<=0 or remaining==0
    return {'remaining_percentage':0 if exhausted else max(1,min(100,remaining*100//limit)),
            'exhausted':exhausted}


def quota_status(pool, user):
    from datetime import timedelta,timezone
    from environment import resolve_environment
    from agent_proposals import scope
    environment=resolve_environment()
    with pool.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        scope(conn,user)
        if _billing_enabled():
            from billing_entitlements import QUOTA_SQL, quota_params
            from psycopg import Error
            if not user.auth_user_id:
                raise BudgetUnavailable('AI_POLICY_UNAVAILABLE')
            try:
                params = quota_params(user.user_id, user.auth_user_id, environment, display=True)
                limits = conn.execute(
                    "SELECT p.daily_messages,p.monthly_messages,q.* FROM public.ai_budget_policies p "
                    "CROSS JOIN (" + QUOTA_SQL + ") q WHERE p.environment=%s",
                    params + (environment,),
                ).fetchone()
            except Error as exc:
                raise BudgetUnavailable('AI_POLICY_UNAVAILABLE') from exc
            if not limits:
                raise BudgetUnavailable('AI_POLICY_UNAVAILABLE')
            daily, monthly, plus_daily, plus_monthly, until, now = limits
            if until is not None:
                daily, monthly = max(daily, plus_daily), max(monthly, plus_monthly)
        else:
            row=conn.execute("SELECT daily_messages,monthly_messages,clock_timestamp() AT TIME ZONE 'UTC' FROM ai_budget_policies WHERE environment=%s",(environment,)).fetchone()
            if not row: raise BudgetUnavailable('AI_POLICY_UNAVAILABLE')
            daily,monthly,now=row
        day_used,month_used=quota_usage(conn,environment,user.user_id,now.date(),now.date().replace(day=1))
        now=now.replace(tzinfo=timezone.utc)
        tomorrow=(now+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
        next_month=(now.replace(day=1)+timedelta(days=32)).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
        return {'daily':{**quota_fraction(daily,day_used),'reset_at':tomorrow.isoformat()},
                'monthly':{**quota_fraction(monthly,month_used),'reset_at':next_month.isoformat()},
                'server_time':now.isoformat()}
