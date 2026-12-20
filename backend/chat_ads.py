"""Optional ad control plane. No creatives, provider traffic, or AI calls.

Stamp only inside successful AI finalization; sync after commit. Ads locks are
identity -> policy SHARE -> user state -> requests. Never call sync while holding
the chat finalization request lock. All optional failures are fail-closed for ads.
"""
import logging
import os

import billing_entitlements as billing
from datetime import timedelta
from uuid import uuid4

from deletion_gate import require_user
from environment import resolve_environment

logger = logging.getLogger('fca.chat.ads')


def ads_allowed(user):
    """Base eligibility. Billing can only narrow it."""
    return user.family_id is not None


def _unavailable():
    # Never log exception text, request payload, credentials, or identifiers.
    logger.warning('operation=chat_ads outcome=disabled reason=ADS_UNAVAILABLE')
    return {'status': 'unavailable', 'mode': 'off', 'ads_allowed': False}


def _integrated():
    return os.getenv('FCA_BILLING_ADS_ENABLED') == '1'


def record_hold(conn, user_id, observation):
    """Internal, trusted signal only. Persist an absolute deadline, never a rolling TTL."""
    environment = resolve_environment()
    if not _integrated():
        raise RuntimeError('ads integration disabled')
    auth_id = require_user(conn, user_id)
    decision = billing.resolve(conn, environment, user_id, auth_id, uncertainty=observation)
    if decision.hold_until is not None:
        conn.execute("""
            INSERT INTO ad_user_state(environment,user_id,policy_version,ad_epoch,ad_epoch_at,ad_hold_until)
            SELECT environment,%s,version,1,clock_timestamp(),%s FROM ad_policies WHERE environment=%s
            ON CONFLICT(environment,user_id) DO UPDATE SET ad_epoch=ad_user_state.ad_epoch+1,
              ad_epoch_at=clock_timestamp(),ad_hold_until=excluded.ad_hold_until
            WHERE coalesce(ad_user_state.ad_hold_until,'-infinity')<excluded.ad_hold_until
        """, (user_id, decision.hold_until, environment))


def stamp_completed(conn, user, request_id, *, auth_id=None):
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
            epoch = 0
            integrated = _integrated()
            if integrated:
                epoch = billing.ad_boundary(conn, environment, user.user_id,
                                            auth_id or require_user(conn,user.user_id), request_id)
            if epoch is not None:
                extra = 'ad_epoch=%s,' if integrated else ''
                conn.execute('UPDATE chat_requests r SET ' + extra + '''ad_environment=p.environment,
                ad_policy_version=p.version FROM ad_policies p
                WHERE r.id=%s AND r.user_id=%s AND r.family_id=%s
                AND r.status='completed' AND r.ad_environment IS NULL
                AND p.environment=%s AND p.mode<>'off' AND p.effective_at<=clock_timestamp()
                AND r.created_at>=p.effective_at
                AND NOT (COALESCE(r.final_response,'{}'::jsonb) ? 'action_result')
                AND NOT (COALESCE(r.final_response,'{}'::jsonb) ? 'recovery_receipt')''',
                    ((epoch,) if integrated else ()) + (request_id,user.user_id,user.family_id,environment))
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


def _sync(conn, user, environment, policy, auth_id=None):
    integrated = _integrated()
    if integrated and auth_id is None:
        auth_id = require_user(conn, user.user_id)
    conn.execute('''INSERT INTO ad_user_state(environment,user_id,policy_version)
        VALUES(%s,%s,%s) ON CONFLICT DO NOTHING''', (environment,user.user_id,policy['version']))
    changed = 'ad_cycle_epoch<>ad_epoch' if integrated else 'false'
    version,total,cycle,reset = conn.execute('SELECT policy_version,completed_count,cycle_count,' + changed + '''
        FROM ad_user_state WHERE environment=%s AND user_id=%s FOR UPDATE''',
        (environment,user.user_id)).fetchone()
    # State lock serializes grant/hold writers. Take a fresh snapshot after
    # waiting. Never acquire a billing row lock while holding ad state.
    epoch = billing.ad_boundary(conn, environment, user.user_id, auth_id) if integrated else 0
    if reset or version != policy['version']:
        cycle=0
    epoch_column = 'ad_epoch' if integrated else '0'
    rows = conn.execute('SELECT id,ad_policy_version,' + epoch_column + ''' FROM chat_requests
        WHERE user_id=%s AND ad_environment=%s AND NOT ad_counted
        ORDER BY completed_at,id FOR UPDATE''', (user.user_id,environment)).fetchall()
    if integrated and not rows and not reset and version == policy['version']:
        return epoch
    for rid, request_version, request_epoch in rows:
        opportunity=None
        total+=1
        if (request_epoch == epoch and request_version == policy['version']
                and policy['mode'] != 'off' and policy['effective_at'] <= policy['now']):
            cycle+=1
            if cycle>=policy['frequency']:
                cycle=0
                opportunity=uuid4()
        conn.execute('''UPDATE chat_requests SET ad_counted=true,ad_opportunity_id=%s
            WHERE id=%s''', (opportunity,rid))
    update_epoch = 'ad_cycle_epoch=ad_epoch,' if integrated else ''
    conn.execute('UPDATE ad_user_state SET ' + update_epoch + '''policy_version=%s,completed_count=%s,cycle_count=%s
        WHERE environment=%s AND user_id=%s''',
        (policy['version'],total,cycle,environment,user.user_id))
    return epoch


def synchronize(pool, user):
    """Recover missing counter updates, never delivers historical opportunities."""
    try:
        environment=resolve_environment()
        with pool.connection(timeout=1) as conn:
            conn.execute("SET LOCAL lock_timeout='250ms'")
            conn.execute("SET LOCAL statement_timeout='1s'")
            auth_id = require_user(conn,user.user_id)
            policy=_policy(conn,environment)
            if policy:
                _sync(conn,user,environment,policy,auth_id)
    except Exception:
        _unavailable()


def policy_status(pool, user):
    try:
        environment=resolve_environment()
        with pool.connection(timeout=1) as conn:
            conn.execute("SET LOCAL lock_timeout='250ms'")
            conn.execute("SET LOCAL statement_timeout='1s'")
            auth_id = require_user(conn,user.user_id)
            policy=_policy(conn,environment)
            if not policy:
                return {'status':'disabled','mode':'off','ads_allowed':False}
            allowed=ads_allowed(user) and policy['mode']!='off' and policy['effective_at']<=policy['now']
            if allowed and _integrated():
                allowed = billing.ad_boundary(conn, environment, user.user_id, auth_id) is not None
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
            auth_id = require_user(conn,user.user_id)
            policy=_policy(conn,environment)
            if not policy or not ads_allowed(user) or policy['mode']=='off' or policy['effective_at']>policy['now']:
                return {'status':'disabled','mode':'off'}
            member_lock = ' FOR SHARE NOWAIT' if _integrated() else ''
            if not conn.execute('SELECT 1 FROM users WHERE id=%s AND family_id=%s' + member_lock,
                                (user.user_id,user.family_id)).fetchone():
                return {'status':'not_due'}
            epoch = _sync(conn,user,environment,policy,auth_id)
            if epoch is None:
                return {'status':'disabled','mode':'off'}
            epoch_column = 'ad_epoch' if _integrated() else '0'
            row=conn.execute('SELECT ' + epoch_column + ''',id,ad_opportunity_id,ad_claimed_at,completed_at,ad_policy_version,created_at
                FROM chat_requests WHERE request_id=%s AND user_id=%s AND family_id=%s
                AND ad_environment=%s AND status='completed' FOR UPDATE''',
                (request_id,user.user_id,user.family_id,environment)).fetchone()
            if not row or row[0]!=epoch or row[5]!=policy['version'] or row[2] is None:
                return {'status':'not_due'}
            _,rid,opportunity,claimed,completed,_,created=row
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
