"""Signed V1 envelopes. Durable receipt only; no provider, identity or entitlement calls."""
import asyncio
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from environment import resolve_environment, EnvironmentUnavailable

router = APIRouter()
PATH = '/api/billing/revenuecat/webhook'
_MAX = 256 * 1024
_READ_SECONDS = 5
_SIGNATURE = 'x-revenuecat-webhook-signature'
_KINDS = {'INITIAL_PURCHASE', 'RENEWAL', 'CANCELLATION', 'UNCANCELLATION',
          'EXPIRATION', 'PRODUCT_CHANGE', 'BILLING_ISSUE', 'SUBSCRIPTION_PAUSED',
          'SUBSCRIPTION_EXTENDED', 'REFUND_REVERSED', 'TEMPORARY_ENTITLEMENT_GRANT'}
_FIELDS = {'product_id':'plan', 'new_product_id':'next_plan', 'transaction_id':'transaction_ref',
           'original_transaction_id':'original_ref', 'purchased_at_ms':'period_start',
           'expiration_at_ms':'period_end', 'grace_period_expiration_at_ms':'grace_until',
           'renewal_number':'renewal_number'}
_current_window = 0
_requests = 0


def _admit():
    # Per process, on the ASGI event loop only. No unbounded per-IP map.
    global _current_window, _requests
    now = int(time.monotonic())
    if now != _current_window:
        _current_window, _requests = now, 0
    _requests += 1
    return _requests <= 60


class Reject(Exception):
    pass


def _check(ok, code=400):
    if not ok:
        raise Reject(code)


def _settings():
    env = resolve_environment()
    prefix = 'FCA_REVENUECAT_' + env.upper() + '_'
    other = 'FCA_REVENUECAT_' + ('PRODUCTION' if env == 'development' else 'DEVELOPMENT') + '_'

    def get(name, pattern):
        value = os.getenv(prefix + name, '')
        _check(re.fullmatch(pattern, value) and value != os.getenv(other + name), 503)
        return value

    project = get('PROJECT_ID', r'[\w-]{1,100}')
    auth = get('WEBHOOK_AUTHORIZATION', r'[ -~]{24,512}')
    key = get('WEBHOOK_SIGNING_SECRET', r'[!-~]{24,512}')
    _check(auth.strip() == auth and auth != key and ',' not in auth, 503)
    for side in (prefix, other):
        secret = os.getenv(side + 'V2_SECRET')
        _check(secret not in (auth, auth.removeprefix('Bearer '), key), 503)
    apps = {}
    for store in ('APP_STORE', 'PLAY_STORE'):
        name = store + '_APP_ID'
        if os.getenv(prefix + name):
            app = get(name, r'[a-zA-Z0-9_-]{1,100}')
            _check(app not in apps and app not in
                   (os.getenv(other+'APP_STORE_APP_ID'), os.getenv(other+'PLAY_STORE_APP_ID')), 503)
            apps[app] = store
    _check(apps, 503)
    return env, project, apps, auth.encode(), key.encode()


def _unique(pairs):
    result = dict(pairs)
    _check(len(result) == len(pairs))
    return result


def _identifier(value):
    _check(isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_:+.~\-]{1,255}', value))
    return value


def _millis(value):
    _check(type(value) is int and 0 < value < 253402300800000)
    return value


def _normalize(raw, env, project, apps):
    payload = json.loads(raw.decode('utf8'), object_pairs_hook=_unique,
                         parse_constant=lambda _: _check(False))
    _check(isinstance(payload, dict) and payload.get('api_version') == '1.0')
    event = payload['event']
    _check(isinstance(event, dict))
    app, store = event.get('app_id'), event.get('store')
    expected = 'SANDBOX' if env == 'development' else 'PRODUCTION'
    # Project ID isn't a mandatory V1 field. The integration key and app allowlist
    # bind its origin; a supplied project ID must agree at either level.
    _check(all(obj.get('project_id', project) == project for obj in (payload, event))
           and app in apps and apps[app] == store and event.get('environment') == expected, 403)
    event_id = _identifier(event['id'])
    kind = event['type']
    _check(isinstance(kind, str) and re.fullmatch('[A-Z][A-Z0-9_]{0,79}', kind))
    stamp = _millis(event['event_timestamp_ms'])
    facts = {}
    status = 'review'
    if kind == 'TEST':
        status = 'processed'
    elif kind in _KINDS:
        for field, name in _FIELDS.items():
            value = event.get(field)
            if value is None:
                continue
            if field.endswith('_ms'):
                _millis(value)
            elif field == 'renewal_number':
                _check(type(value) is int and 0 < value < 2**31)
            else:
                _identifier(value)
            facts[name] = value
        reason = event.get('expiration_reason') or event.get('cancel_reason')
        if reason is not None:
            _check(isinstance(reason, str) and re.fullmatch('[A-Z_]{1,80}', reason))
            facts['reason'] = reason
        user = event.get('app_user_id')
        if isinstance(user, str) and re.fullmatch(r'[0-9a-f-]{36}', user) and str(UUID(user)) == user:
            facts['identity_ref'] = user  # candidate only, never proof of ownership
            required = 'period_end' if kind == 'TEMPORARY_ENTITLEMENT_GRANT' else 'transaction_ref'
            if event.get('is_family_share', False) is False and 'plan' in facts and required in facts:
                status = 'pending'
    # Detect changes to attribution without retaining secondary IDs or customer attributes.
    extra = {} if kind == 'TEST' else {k: event.get(k) for k in (
        'app_user_id', 'original_app_user_id', 'transferred_from', 'transferred_to',
        'is_family_share', 'cancel_reason', 'expiration_reason', 'product_id', 'new_product_id',
        'transaction_id', 'original_transaction_id', 'expiration_at_ms', 'purchased_at_ms',
        'grace_period_expiration_at_ms', 'renewal_number', 'auto_resume_at_ms')}
    data = [project, app, store, expected, kind, stamp, facts, extra]
    fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).digest()
    return dict(env=env, mode=expected.lower(), app=app, store=store.lower(), kind=kind,
                ref=event_id, stamp=datetime.fromtimestamp(stamp / 1000, timezone.utc),
                facts=json.dumps(facts), digest=fingerprint, status=status)


# A fresh statement after ON CONFLICT DO NOTHING sees the concurrent winner
# under READ COMMITTED. Never use a no-op UPDATE on the original evidence.
_FIRST = """
WITH fresh AS (
 INSERT INTO billing_events(environment,store_environment,provider_app_ref,store,
    provider_event_id,event_type,event_at,facts,facts_fingerprint,processing_status,
    next_attempt_at,processed_at)
 VALUES(%(env)s,%(mode)s,%(app)s,%(store)s,%(ref)s,%(kind)s,%(stamp)s,%(facts)s::jsonb,
    %(digest)s,%(status)s,CASE WHEN %(status)s='pending' THEN now() END,
    CASE WHEN %(status)s='processed' THEN now() END)
 ON CONFLICT(environment,provider_event_id) DO NOTHING RETURNING id
)
INSERT INTO billing_deliveries(event_id,signed_at,envelope_fingerprint,delivery_kind)
 SELECT id,%(signed)s,%(envelope)s,'first' FROM fresh RETURNING delivery_kind
"""
_REPEAT = """
WITH original AS (
 SELECT id,facts_fingerprint=%(digest)s AS matches FROM billing_events
 WHERE environment=%(env)s AND provider_event_id=%(ref)s
), quarantine AS (
 UPDATE billing_events e SET processing_status='review',lease_token=NULL,lease_until=NULL,
     next_attempt_at=NULL,error_code='CONFLICT'
 FROM original o WHERE e.id=o.id AND NOT o.matches
 AND e.processing_status IN ('pending','retry','leased')
)
INSERT INTO billing_deliveries(event_id,signed_at,envelope_fingerprint,delivery_kind)
 SELECT id,%(signed)s,%(envelope)s,CASE WHEN matches THEN 'retry' ELSE 'conflict' END FROM original
 ON CONFLICT(event_id,envelope_fingerprint) DO UPDATE SET
   delivery_count=billing_deliveries.delivery_count+1,
   last_received_at=greatest(billing_deliveries.last_received_at,clock_timestamp())
 RETURNING delivery_kind
"""


def _pool():
    from database import pool
    return pool


def _store(params):
    with _pool().connection(timeout=1) as conn, conn.transaction():
        conn.execute("SET LOCAL statement_timeout='2s'")
        row = conn.execute(_FIRST, params).fetchone()
        if row is None:
            row = conn.execute(_REPEAT, params).fetchone()
        if not row:
            raise RuntimeError('receipt unavailable')
        if row[0] == 'conflict':
            # Already committed effects cannot be undone by a conflicting POST.
            # Fence any in-flight read and schedule the original source only.
            conn.execute("""UPDATE billing_subscriptions SET next_reconcile_at=now(),
                version=version+1 WHERE id=(SELECT subscription_id FROM billing_events
                WHERE environment=%(env)s AND provider_event_id=%(ref)s
                AND processing_status='processed')""", params)
    return 409 if row[0] == 'conflict' else 200


async def _receive(request):
    _check(os.getenv('FCA_BILLING_WEBHOOKS_ENABLED') == '1', 404)
    _check(_admit(), 429)
    _check(not request.scope['query_string'])
    env, project, apps, auth, key = _settings()
    headers = request.headers
    values = headers.getlist('authorization')
    signatures = headers.getlist(_SIGNATURE)
    _check(len(values) == len(signatures) == 1 and
           hmac.compare_digest(values[0].encode('latin1'), auth), 401)
    match = re.fullmatch(r't=([0-9]{1,12}),[ \t]*v1=([0-9a-fA-F]{64})', signatures[0])
    _check(match, 401)
    _check(len(headers.getlist('content-type')) == 1 and re.fullmatch(
        r'application/json(?:;\s*charset=utf-8)?', headers['content-type'], re.I)
        and 'content-encoding' not in headers, 415)
    sizes = headers.getlist('content-length')
    _check(not sizes or (len(sizes) == 1 and 'transfer-encoding' not in headers
                         and re.fullmatch('[0-9]{1,12}', sizes[0])))
    _check(not sizes or int(sizes[0]) <= _MAX, 413)
    raw = bytearray()
    async with asyncio.timeout(_READ_SECONDS):
        async for chunk in request.stream():
            _check(len(raw) + len(chunk) <= _MAX, 413)
            raw.extend(chunk)
    _check(not sizes or len(raw) == int(sizes[0]))
    signed = int(match[1])
    _check(abs(int(time.time()) - signed) <= 300, 401)
    message = match[1].encode() + b'.' + raw
    _check(hmac.compare_digest(hmac.digest(key, message, 'sha256'), bytes.fromhex(match[2])), 401)
    params = _normalize(raw, env, project, apps)
    params.update(signed=datetime.fromtimestamp(signed, timezone.utc),
                  envelope=hashlib.sha256(message).digest())
    return params


@router.post(PATH, include_in_schema=False)
async def receive(request: Request):
    try:
        params = await _receive(request)
    except Reject as exc:
        return Response(status_code=exc.args[0])
    except (TimeoutError, ClientDisconnect):
        return Response(status_code=408)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return Response(status_code=400)
    except EnvironmentUnavailable:
        return Response(status_code=503)
    try:
        status = await run_in_threadpool(_store, params)
    except Exception:
        # A connection loss may follow commit. Never log parameters or retry inline.
        status = 503
    if status in (200,409) and os.getenv('FCA_BILLING_PROCESSING_ENABLED') == '1':
        from billing_processing import wake
        wake()
    return Response(status_code=status)
