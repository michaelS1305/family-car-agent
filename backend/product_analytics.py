"""Local daily analytics. No provider, per-request polling or public HTTP surface."""
import logging
from datetime import timedelta
from environment import resolve_environment

log = logging.getLogger(__name__)
ACTIVE = "(created+changed+cancelled+chats>0)"
LOCK = 5332301


def _put(conn, day, metric, value, complete, cohort=None):
    conn.execute("""
        INSERT INTO fca_analytics.product_day AS p(day_utc,metric,cohort,value,complete)
        VALUES(%s,%s,%s,%s,%s) ON CONFLICT(day_utc,metric,cohort) DO UPDATE
        SET value=excluded.value,complete=excluded.complete,revision=p.revision+1
        WHERE (p.value,p.complete) IS DISTINCT FROM (excluded.value,excluded.complete)
        """, (day, metric, cohort or day, value, complete))


def _retention(conn, day, start):
    # Release one fixed vector, once, at D31. Every nonempty intersection
    # across the three return windows must be safe, not just each ratio.
    cohort = day - timedelta(days=30)
    if cohort <= start or conn.execute("""
        SELECT 1 FROM fca_analytics.product_day WHERE day_utc=%s
        AND metric='release.n' AND cohort=%s""", (day, cohort)).fetchone():
        return
    gap = conn.execute("""
        SELECT 1 FROM fca_analytics.product_day WHERE metric IN ('gap','missing')
        AND day_utc BETWEEN %s AND %s LIMIT 1""", (cohort, day)).fetchone()
    rows = conn.execute(f"""
        WITH activity AS (
          SELECT account_id,day_utc-%s AS delta,first_activation
          FROM fca_analytics.product_user_day
          WHERE day_utc IN (%s,%s::date+1,%s::date+7,%s) AND {ACTIVE}
        ), patterns AS (
          SELECT account_id,bit_or(CASE delta WHEN 1 THEN 1 WHEN 7 THEN 2
            WHEN 30 THEN 4 ELSE 0 END) mask
          FROM activity GROUP BY account_id HAVING bool_or(delta=0 AND first_activation)
        ) SELECT mask,count(*) FROM patterns GROUP BY mask
        """, (cohort, cohort, cohort, cohort, day)).fetchall()
    n = sum(k for _, k in rows)
    values = {f'd{d}': sum(k for mask, k in rows if mask & flag)
              for flag, d in ((1, 1), (2, 7), (4, 30))}
    safe = (not gap and n >= 10 and all(k >= 5 for _, k in rows)
            and all(min(k, n-k) >= 5 for k in values.values()))
    # One INSERT for all four fields including permanent suppression.
    conn.execute("""
        INSERT INTO fca_analytics.product_day(day_utc,metric,cohort,value,complete)
        SELECT %s,'release.'||name,%s,v,%s
        FROM unnest(%s::text[],%s::bigint[]) AS r(name,v)
        """, (day, cohort, not gap, ['n', *values],
              [n, *values.values()] if safe else [None]*4))


def vehicle_intent(end_reason):
    """No current receipt proves a human gesture. Never trust a client label."""
    if end_reason in ('handover', 'vehicle_switch', 'current_state_reconciliation'):
        return 'automatic'
    return 'unknown'


def _reconcile_vehicles(conn, today, start):
    # One scan for the entire correction window. An accepted receipt
    # without a canonical session is not a successful transition.
    rows = conn.execute("""
        SELECT e.received_at::date,
               count(*) FILTER(WHERE e.event_type='take'),
               count(*) FILTER(WHERE e.event_type='return' AND s.end_reason='return'),s.end_reason
        FROM public.vehicle_events e
        JOIN LATERAL (
          SELECT CASE WHEN e.event_type='return' THEN v.end_reason END AS end_reason
          FROM public.vehicle_driver_sessions v
          WHERE v.user_id=e.user_id AND v.vehicle_id=e.vehicle_id AND v.family_id=e.family_id
          AND ((e.event_type='take' AND v.start_event_id=e.event_id)
            OR (e.event_type='return' AND v.end_event_id=e.event_id))
          LIMIT 1
        ) s ON true
        WHERE e.received_at >= %s AND e.received_at < %s
        AND e.admission_outcome='accepted'
        GROUP BY 1,s.end_reason
        """, (today - timedelta(days=4), today)).fetchall()
    values = {}
    for d, take, returned, reason in rows:
        totals = values.setdefault(d, [0, 0])
        if vehicle_intent(reason) == 'unknown':
            totals[0] += take
            totals[1] += returned
    gap = conn.execute("""SELECT max(day_utc) FROM fca_analytics.product_day
        WHERE metric='vehicle_gap' AND day_utc >= %s""", (today - timedelta(days=4),)).fetchone()[0]
    for offset in range(1, 5):
        day = today - timedelta(days=offset)
        if day >= start:
            complete = day > start and (not gap or gap < day)
            for name, value in zip(('take', 'return'), values.get(day, (0, 0))):
                _put(conn, day, 'canonical.'+name, value, complete)
            # Current effective takes and explicit returns lack intent proof.
            # Recompute from canonical counts, never increment from a retry.
            _put(conn, day, 'vehicle.intent.unknown', sum(values.get(day, ())), complete)


def _roll(conn, day, start):
    # Only actions with verified intent enter user activity. Canonical
    # vehicle counts alone are not evidence of a manual action.
    for days in (1, 7, 30):
        lo = day - timedelta(days=days-1)
        if lo <= start:
            full = False
        else:
            full = not conn.execute("""SELECT 1 FROM fca_analytics.product_day
                WHERE metric IN ('gap','missing') AND day_utc BETWEEN %s AND %s LIMIT 1""", (lo, day)).fetchone()
        if days == 1:
            day_complete = full
        counts = conn.execute(f"""
          WITH a AS MATERIALIZED (SELECT * FROM fca_analytics.product_user_day
            WHERE day_utc BETWEEN %s AND %s AND {ACTIVE})
          SELECT count(DISTINCT account_id),
            (SELECT count(DISTINCT x) FROM a CROSS JOIN LATERAL unnest(families) x),
            (SELECT count(DISTINCT x) FROM a CROSS JOIN LATERAL unnest(vehicles) x)
          FROM a""", (lo, day)).fetchone()
        for name, count in zip(('users','families','vehicles'), counts):
            _put(conn, day, f'confirmed.{name}.{days}', count, full)
    daily = conn.execute("""SELECT coalesce(sum(created),0),coalesce(sum(changed),0),
        coalesce(sum(cancelled),0),coalesce(sum(chats),0),
        count(*) FILTER(WHERE daily_hit),count(*) FILTER(WHERE monthly_hit)
        FROM fca_analytics.product_user_day WHERE day_utc=%s""", (day,)).fetchone()
    for name, value in zip(('created','changed','cancelled','chats','daily_hit','monthly_hit'), daily):
        _put(conn, day, 'internal.'+name, value, day_complete)



def _freeze_business(conn, day, env):
    """Immutable closed-day publication. NULL complete means withheld."""
    facts = dict(conn.execute("""
        SELECT metric,value FROM fca_analytics.product_day
        WHERE day_utc=%s AND cohort=day_utc AND complete
    """, (day,)).fetchall())
    first, chat_users, created, changed, cancelled = conn.execute("""
        SELECT count(*) FILTER(WHERE first_activation),count(*) FILTER(WHERE chats>0),
               count(*) FILTER(WHERE created>0),count(*) FILTER(WHERE changed>0),count(*) FILTER(WHERE cancelled>0)
        FROM fca_analytics.product_user_day WHERE day_utc=%s
    """, (day,)).fetchone()
    calls, consumers = conn.execute("""
        SELECT count(DISTINCT (user_id,chat_request_id)),count(DISTINCT user_id)
        FROM public.ai_provider_calls WHERE environment=%s AND quota_day=%s
          AND user_id IS NOT NULL AND chat_request_id IS NOT NULL AND state<>'cancelled'
    """, (env, day)).fetchone()
    out = {}
    def publish(key, n, population, *, valid=True, subjects=None, minimum=5):
        # Round down AFTER testing the real numerator and complement.
        size = n if subjects is None else subjects
        safe = (valid and size is not None and population is not None
                and population >= max(10, minimum) and 5 <= size <= population - 5)
        out[key] = (n // 5 * 5 if safe else None, valid and n is not None)

    full = 'confirmed.users.1' in facts
    accounts = facts.get('scope.accounts')
    for group, total in [('users', accounts), ('families', facts.get('scope.families')),
                         ('vehicles', facts.get('scope.vehicles'))]:
        last = None
        for days in (1, 7, 30):
            n = facts.get(f'confirmed.{group}.{days}')
            publish(group+str(days), n, total, valid=n is not None)
            if last is not None and n is not None and n-last < 5:
                out[group+str(days)] = (None, True)
            if n is not None and out[group+str(days)][0] is not None:
                last = n
    publish('new', facts.get('new.users', 0), accounts, valid=full)
    active = facts.get('confirmed.users.1')
    publish('first', first, active, valid=full)
    for key, people in zip(('created','changed','cancelled','chats'), (created, changed, cancelled, chat_users)):
        publish(key, facts.get('internal.'+key), accounts, valid=full,
                subjects=people)
    publish('usage', calls, accounts, valid=full, subjects=consumers)
    for key in ('daily_hit','monthly_hit'):
        publish(key, facts.get('internal.'+key), consumers, valid=full, minimum=10)

    # A rolling 30-day window is not a calendar denominator.
    month = day.replace(day=1)
    calendar = (day + timedelta(days=1)).day == 1 and not conn.execute("""
        SELECT FROM fca_analytics.product_day
        WHERE (metric LIKE 'start.%%' AND day_utc >= %s)
        OR (metric IN ('gap','missing') AND day_utc BETWEEN %s AND %s)
        LIMIT 1
    """, (month, month, day)).fetchone()
    users = families = None
    if calendar:
        users, families = conn.execute(f"""
            WITH a AS MATERIALIZED (SELECT account_id,families
                FROM fca_analytics.product_user_day WHERE day_utc BETWEEN %s AND %s AND {ACTIVE})
            SELECT count(DISTINCT account_id),
                   (SELECT count(DISTINCT x) FROM a CROSS JOIN LATERAL unnest(families) x)
            FROM a
        """, (month, day)).fetchone()
    for group, value, total in [('users', users, accounts),
                                ('families', families, facts.get('scope.families'))]:
        key = group+'Month'
        publish(key, value, total, valid=calendar)
        rolling = facts.get('confirmed.'+group+'.30')
        if calendar and rolling is not None and 0 < abs(value-rolling) < 5:
            out[key] = (None, True)
    drivers = dict(conn.execute("""
        SELECT e.event_type,count(DISTINCT e.user_id) FROM public.vehicle_events e
        WHERE e.received_at >= %s AND e.received_at < %s::date+1
          AND e.admission_outcome='accepted' AND EXISTS (
            SELECT FROM public.vehicle_driver_sessions v WHERE v.user_id=e.user_id
            AND v.vehicle_id=e.vehicle_id AND v.family_id=e.family_id AND
            ((e.event_type='take' AND v.start_event_id=e.event_id) OR
             (e.event_type='return' AND v.end_event_id=e.event_id AND v.end_reason='return')))
        GROUP BY e.event_type
    """, (day, day)).fetchall())
    for key in ('take','return'):
        n = facts.get('canonical.'+key)
        publish(key, n, accounts, valid=full and n is not None, subjects=drivers.get(key, 0))
    conn.execute("""
        INSERT INTO fca_analytics.product_day(day_utc,metric,cohort,value,complete)
        SELECT %s,'scope.biz.'||k,%s,n,ok
        FROM unnest(%s::text[],%s::bigint[],%s::boolean[]) AS t(k,n,ok)
        ON CONFLICT DO NOTHING
    """, (day, day, list(out), [v for v, _ in out.values()], [ok for _, ok in out.values()]))


def close_days(conn, env):
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    if not conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK,)).fetchone()[0]:
        return False
    marker = conn.execute("""SELECT day_utc,current_date FROM fca_analytics.product_day
        WHERE metric=%s""", ('start.'+env,)).fetchone()
    if not marker:
        raise ValueError('analytics environment mismatch')
    start, today = marker
    # Reconcile 72 hours plus the boundary day. A missing older day is
    # unavailable, never back-filled as zero after its inputs have expired.
    previous = conn.execute("""SELECT max(day_utc) FROM fca_analytics.product_day
        WHERE metric='closed'""").fetchone()[0]
    # A missing day cannot silently disappear in a time series.
    conn.execute("""INSERT INTO fca_analytics.product_day(day_utc,metric,cohort,value,complete)
        SELECT d::date,'missing',d::date,NULL,false FROM generate_series(
          greatest(%s::date+1,current_date-interval '13 months'),current_date-3,interval '1 day') d
        ON CONFLICT DO NOTHING""", (previous or start,))
    _reconcile_vehicles(conn, today, start)
    # Capture the current inventory once, never reconstruct historical totals
    # from today's survivors. Store the actual measurement instant.
    if today - timedelta(days=1) > start:
        snapshot = conn.execute('''INSERT INTO fca_analytics.product_day(day_utc,metric,cohort,value,complete)
            SELECT current_date-1,'scope.'||k,current_date-1,v,true
            FROM (VALUES ('accounts',(SELECT count(*) FROM public.users WHERE auth_user_id IS NOT NULL)),
                         ('families',(SELECT count(*) FROM public.families)),
                         ('vehicles',(SELECT count(*) FROM public.vehicles WHERE retired_at IS NULL)),
                         ('at',extract(epoch from transaction_timestamp())::bigint)) s(k,v)
            WHERE NOT EXISTS (SELECT FROM fca_analytics.product_day
              WHERE metric='scope.at' AND day_utc=current_date-1)
            ON CONFLICT DO NOTHING''')
    for offset in (2, 1):
        day = today - timedelta(days=offset)
        if day < start:
            continue
        _roll(conn, day, start)
        _retention(conn, day, start)
        _put(conn, day, 'closed', None, day > start)
    if day > start and snapshot.rowcount == 4:
        _freeze_business(conn, day, env)
    return True


def released_retention(conn, day):
    """Only approved fixed joint publication. Never return mutable counts."""
    rows = dict(conn.execute("""
        SELECT metric,value FROM fca_analytics.product_day
        WHERE day_utc=%s AND cohort=%s::date-30 AND metric IN
        ('release.n','release.d1','release.d7','release.d30') AND complete
        """, (day, day)).fetchall())
    if len(rows) != 4:
        return {'status': 'partial'}
    if any(x is None for x in rows.values()):
        return {'status': 'withheld'}
    return {'status': 'published', **{k.split('.')[1]: v for k, v in rows.items()}}


def maintain(pool):
    """Independent cleanup commits first, even if recomputing a report fails."""
    try:
        env = resolve_environment()
        with pool.connection() as conn:
            with conn.transaction():
                conn.execute("SET LOCAL lock_timeout='500ms'")
                conn.execute("SET LOCAL statement_timeout='5s'")
                conn.execute("SET LOCAL TIME ZONE 'UTC'")
                if not conn.execute("SELECT 1 FROM fca_analytics.product_day WHERE metric=%s",
                                    ('start.'+env,)).fetchone():
                    raise ValueError('analytics environment mismatch')
                conn.execute("DELETE FROM fca_analytics.product_user_day WHERE day_utc<current_date-32")
                conn.execute("""DELETE FROM fca_analytics.product_day
                    WHERE day_utc<current_date-interval '13 months' AND left(metric,6)<>'start.'""")
            with conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                conn.execute("SET LOCAL lock_timeout='500ms'")
                conn.execute("SET LOCAL statement_timeout='5s'")
                return close_days(conn, env)
    except Exception:
        log.warning('operation=analytics outcome=unavailable')
        return False
