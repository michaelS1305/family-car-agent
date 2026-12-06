"""Optional ad control plane. No creatives, provider traffic, or AI calls.

Stamp only inside successful AI finalization; sync after commit. Ads locks are
identity -> policy SHARE -> user state -> requests. Never call sync while holding
the chat finalization request lock. All optional failures are fail-closed for ads.
"""
import logging
from datetime import timedelta
from uuid import uuid4

from deletion_gate import require_user
from environment import resolve_environment

logger = logging.getLogger('fca.chat.ads')


def ads_allowed(user):
    """Central future entitlement seam. No age inference or subscription lookup."""
    return user.family_id is not None


def _unavailable():
    # Never log exception text, request payload, credentials, or identifiers.
    logger.warning('operation=chat_ads outcome=disabled reason=ADS_UNAVAILABLE')
    return {'status': 'unavailable', 'mode': 'off', 'ads_allowed': False}


def stamp_completed(conn, user, request_id):
    """Best-effort savepoint, called only for an AI answer or durable proposal.

    Snapshot policy at completion, so a later activation cannot count old answers.
    No marker for disabled/missing policy. Existing markers are immutable here.
    """
    try:
        environment = resolve_environment()
        if not ads_allowed(user):
            return
        with conn.transaction():
            previous=conn.execute("SELECT current_setting('lock_timeout'),current_setting('statement_timeout')").fetchone()
            conn.execute("SET LOCAL lock_timeout='250ms'")
            conn.execute("SET LOCAL statement_timeout='500ms'")
            conn.execute('''UPDATE chat_requests r SET ad_environment=p.environment,
                ad_policy_version=p.version FROM ad_policies p
                WHERE r.id=%s AND r.user_id=%s AND r.family_id=%s
                AND r.status='completed' AND r.ad_environment IS NULL
                AND p.environment=%s AND p.mode<>'off' AND p.effective_at<=clock_timestamp()
                AND r.created_at>=p.effective_at
                AND NOT (COALESCE(r.final_response,'{}'::jsonb) ? 'action_result')
                AND NOT (COALESCE(r.final_response,'{}'::jsonb) ? 'recovery_receipt')''',
                (request_id,user.user_id,user.family_id,environment))
            conn.execute("SELECT set_config('lock_timeout',%s,true),set_config('statement_timeout',%s,true)",previous)
    except Exception:
        _unavailable()


def _policy(conn, environment):
    row = conn.execute('''SELECT mode,version,frequency,permit_seconds,effective_at,
        clock_timestamp() FROM ad_policies WHERE environment=%s FOR SHARE''', (environment,)).fetchone()
    if not row:
        return None
    mode, version, frequency, seconds, effective, now = row
    return dict(mode=mode, version=version, frequency=frequency, permit_seconds=seconds,
                effective_at=effective, now=now)


def _sync(conn, user, environment, policy):
    conn.execute('''INSERT INTO ad_user_state(environment,user_id,policy_version)
        VALUES(%s,%s,%s) ON CONFLICT DO NOTHING''', (environment,user.user_id,policy['version']))
    version,total,cycle = conn.execute('''SELECT policy_version,completed_count,cycle_count
        FROM ad_user_state WHERE environment=%s AND user_id=%s FOR UPDATE''',
        (environment,user.user_id)).fetchone()
    if version != policy['version']:
        cycle=0
    rows = conn.execute('''SELECT id,ad_policy_version FROM chat_requests
        WHERE user_id=%s AND ad_environment=%s AND NOT ad_counted
        ORDER BY completed_at,id FOR UPDATE''', (user.user_id,environment)).fetchall()
    for rid, request_version in rows:
        opportunity=None
        total+=1
        if request_version==policy['version'] and policy['mode']!='off' and policy['effective_at']<=policy['now']:
            cycle+=1
            if cycle>=policy['frequency']:
                cycle=0
                opportunity=uuid4()
        conn.execute('''UPDATE chat_requests SET ad_counted=true,ad_opportunity_id=%s
            WHERE id=%s''', (opportunity,rid))
    conn.execute('''UPDATE ad_user_state SET policy_version=%s,completed_count=%s,cycle_count=%s
        WHERE environment=%s AND user_id=%s''',
        (policy['version'],total,cycle,environment,user.user_id))


def synchronize(pool, user):
    """Recover missing counter updates, never delivers historical opportunities."""
    try:
        environment=resolve_environment()
        with pool.connection(timeout=1) as conn:
            conn.execute("SET LOCAL lock_timeout='250ms'")
            conn.execute("SET LOCAL statement_timeout='1s'")
            require_user(conn,user.user_id)
            policy=_policy(conn,environment)
            if policy:
                _sync(conn,user,environment,policy)
    except Exception:
        _unavailable()


def policy_status(pool, user):
    try:
        environment=resolve_environment()
        with pool.connection(timeout=1) as conn:
            conn.execute("SET LOCAL lock_timeout='250ms'")
            conn.execute("SET LOCAL statement_timeout='1s'")
            require_user(conn,user.user_id)
            policy=_policy(conn,environment)
            if not policy:
                return {'status':'disabled','mode':'off','ads_allowed':False}
            allowed=ads_allowed(user) and policy['mode']!='off' and policy['effective_at']<=policy['now']
            return {'status':'enabled' if allowed else 'disabled','mode':policy['mode'] if allowed else 'off',
                'ads_allowed':allowed,'version':policy['version'],'frequency':policy['frequency'],
                'permit_seconds':policy['permit_seconds'],'effective_at':policy['effective_at'].isoformat(),
                'server_time':policy['now'].isoformat(),'personalized':False,
                'rdp':'regional_consent','entitlement':'standard'}
    except Exception:
        return _unavailable()


def claim(pool, user, request_id, session_started_at):
    """At most once. Losing the response loses the opportunity; never retry.

    Session time only narrows eligibility; it cannot extend the server deadline.
    Client must also reject callbacks for a closed/replaced chat session.
    """
    try:
        environment=resolve_environment()
        with pool.connection(timeout=1) as conn:
            conn.execute("SET LOCAL lock_timeout='250ms'")
            conn.execute("SET LOCAL statement_timeout='1s'")
            require_user(conn,user.user_id)
            policy=_policy(conn,environment)
            if not policy or not ads_allowed(user) or policy['mode']=='off' or policy['effective_at']>policy['now']:
                return {'status':'disabled','mode':'off'}
            if not conn.execute('SELECT 1 FROM users WHERE id=%s AND family_id=%s',
                                (user.user_id,user.family_id)).fetchone():
                return {'status':'not_due'}
            _sync(conn,user,environment,policy)
            row=conn.execute('''SELECT id,ad_opportunity_id,ad_claimed_at,completed_at,ad_policy_version,created_at
                FROM chat_requests WHERE request_id=%s AND user_id=%s AND family_id=%s
                AND ad_environment=%s AND status='completed' FOR UPDATE''',
                (request_id,user.user_id,user.family_id,environment)).fetchone()
            if not row or row[4]!=policy['version'] or row[1] is None:
                return {'status':'not_due'}
            rid,opportunity,claimed,completed,_,created=row
            if claimed:
                return {'status':'already_consumed'}
            now=conn.execute('SELECT clock_timestamp()').fetchone()[0]
            if session_started_at>now or created<session_started_at or now>=completed+timedelta(seconds=policy['permit_seconds']):
                return {'status':'expired'}
            expires=min(now+timedelta(seconds=policy['permit_seconds']),completed+timedelta(seconds=policy['permit_seconds']))
            conn.execute('''UPDATE chat_requests SET ad_claimed_at=%s,ad_permit_expires_at=%s WHERE id=%s''',
                (now,expires,rid))
            return {'status':'granted','mode':policy['mode'],'version':policy['version'],
                'opportunity_id':str(opportunity),'anchor_request_id':str(request_id),
                'server_time':now.isoformat(),'expires_at':expires.isoformat(),
                'personalized':False,'rdp':'regional_consent'}
    except Exception:
        return _unavailable()
