"""Single closed UTC day. No ad hoc dimensions and no personal records."""
import hmac
import os
import re

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from environment import resolve_environment
from product_analytics import released_retention

METRICS = ('users1 users7 users30 families1 families7 families30 vehicles1 vehicles7 vehicles30 '
           'new first created changed cancelled chats usage daily_hit monthly_hit take return '
           'usersMonth familiesMonth').split()

router = APIRouter(include_in_schema=False)
PRIVATE = {"Cache-Control": "private, no-store"}


def summary(pool, env):
    with pool.connection() as conn, conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        conn.execute("SET LOCAL statement_timeout='2s'")
        row = conn.execute("""
            SELECT current_date-1 FROM fca_analytics.product_day
            WHERE metric=%s AND day_utc<current_date-1
              AND NOT EXISTS (SELECT FROM fca_analytics.product_user_day WHERE day_utc<current_date-32)
              AND EXISTS (SELECT FROM fca_analytics.product_day WHERE metric='closed'
                          AND day_utc=current_date-1 AND complete)
        """, ('start.'+env,)).fetchone()
        if not row:
            raise ValueError('unavailable')
        day = row[0]
        scope = dict(conn.execute("""
            SELECT metric,value FROM fca_analytics.product_day
            WHERE day_utc=%s AND cohort=day_utc AND complete
            AND metric IN ('scope.at','scope.accounts','scope.families','scope.vehicles')
        """, (day,)).fetchall())
        if len(scope) != 4 or None in scope.values():
            raise ValueError('incomplete')
        r = released_retention(conn, day)
        state = {'published': 'observed', 'partial': 'partial'}[r.pop('status')]
        metrics = {k: n if ok and n is not None else 'partial'
                   for k, n, ok in conn.execute("""
            SELECT substr(metric,13),value,complete FROM fca_analytics.product_day
            WHERE day_utc=%s AND cohort=day_utc AND metric LIKE 'scope.exact.%%'
        """, (day,)).fetchall()}
        if metrics.keys() != set(METRICS):
            raise ValueError('unavailable')

        def coverage(keys):
            return 'observed' if all(isinstance(metrics[k], int) for k in keys) else 'partial'

        return dict(v=3, environment=env, day=day.isoformat(), at=scope['scope.at'],
                    scope={k: scope['scope.'+k] for k in ('accounts', 'families', 'vehicles')},
                    activity=coverage(('users1','users7','users30','families1','families7',
                                       'families30','vehicles1','vehicles7','vehicles30')),
                    activation=coverage(('first','new')),
                    features=coverage(('created','changed','cancelled','chats','take','return')),
                    quota=coverage(('usage','daily_hit','monthly_hit')),
                    retention=dict(status=state, **r), metrics=metrics)


@router.get('/internal/v1/product-summary')
def product_summary(request: Request):
    def stop(status):
        return Response(status_code=status, headers=PRIVATE)
    try:
        env = resolve_environment()
        key = os.getenv('FCA_PRODUCT_READ_'+env.upper(), '')
        if (request.url.scheme != 'https' or request.url.query or
                not re.fullmatch(r'[A-Za-z0-9_-]{43,128}', key) or
                request.headers.getlist('x-product-environment') != [env] or
                len(request.headers.getlist('authorization')) != 1 or
                not hmac.compare_digest(request.headers['authorization'].encode(),
                                        ('Bearer '+key).encode())):
            return stop(403)
        from database import pool
        response = JSONResponse(summary(pool,env), headers=PRIVATE)
        return response if len(response.body) <= 16384 else stop(503)
    except Exception:
        return stop(503)
