"""Owner-operated reconciliation. No application startup, provider calls or secrets in output."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from environment import resolve_environment


class ReconciliationError(Exception):
    pass


FIELDS = {'operation_id', 'environment', 'call_id', 'expected_reserved_nano',
          'amount_nano', 'decision', 'reason', 'operator', 'evidence_type',
          'evidence_ref', 'evidence_sha256'}


def validate(value):
    if type(value) is not dict or set(value) != FIELDS:
        raise ReconciliationError('INVALID_DECISION_FIELDS')
    value = dict(value)
    for key in ('operation_id', 'call_id'):
        try:
            value[key] = str(UUID(value[key]))
        except (ValueError, TypeError, AttributeError):
            raise ReconciliationError('INVALID_IDENTIFIER') from None
    if value['environment'] not in ('development', 'production'):
        raise ReconciliationError('INVALID_ENVIRONMENT')
    for key in ('expected_reserved_nano', 'amount_nano'):
        if type(value[key]) is not int or not 0 <= value[key] <= 2**63-1:
            raise ReconciliationError('INVALID_AMOUNT')
    if value['expected_reserved_nano'] == 0:
        raise ReconciliationError('INVALID_RESERVATION')
    allowed = {
        'verified_charge': ('VERIFIED_PROVIDER_CHARGE', value['amount_nano'] > 0),
        'verified_no_charge': ('VERIFIED_PROVIDER_NO_CHARGE', value['amount_nano'] == 0),
    }
    entry = allowed.get(value['decision']) if type(value['decision']) is str else None
    if not entry or value['reason'] != entry[0] or not entry[1]:
        raise ReconciliationError('INVALID_DECISION')
    if value['evidence_type'] not in ('provider_statement', 'provider_support_confirmation', 'complete_cost_reconciliation'):
        raise ReconciliationError('INVALID_EVIDENCE_TYPE')
    for key in ('operator', 'evidence_ref'):
        if type(value[key]) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', value[key]):
            raise ReconciliationError('INVALID_AUDIT_LABEL')
    if type(value['evidence_sha256']) is not str or not re.fullmatch('[0-9a-f]{64}', value['evidence_sha256']):
        raise ReconciliationError('INVALID_EVIDENCE_HASH')
    return value


def confirmation(value, month):
    return hashlib.sha256(json.dumps({'decision': value, 'budget_month': str(month)},
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def reconcile(conn, decision, *, execute=False, confirm=None):
    """Caller supplies a fresh autocommit connection. Commit only this transaction."""
    decision = validate(decision)
    if not conn.autocommit:
        raise ReconciliationError('AUTOCOMMIT_CONNECTION_REQUIRED')
    env, call = decision['environment'], decision['call_id']
    with conn.transaction():
        if not execute:
            conn.execute('SET TRANSACTION READ ONLY')
        conn.execute("SET LOCAL lock_timeout='5s'")
        conn.execute("SET LOCAL statement_timeout='10s'")
        lock = ' FOR UPDATE' if execute else ''
        policy = conn.execute('SELECT monthly_budget_nano FROM ai_budget_policies WHERE environment=%s' + lock, (env,)).fetchone()
        if not policy:
            raise ReconciliationError('POLICY_MISSING')
        row = conn.execute('''SELECT environment,state,reserved_nano,budget_month,usage,chat_request_id
            FROM ai_provider_calls WHERE call_id=%s''' + lock, (call,)).fetchone()
        if not row or row[0] != env:
            raise ReconciliationError('CALL_NOT_IN_ENVIRONMENT')
        if row[2] != decision['expected_reserved_nano']:
            raise ReconciliationError('RESERVATION_CHANGED')
        digest = confirmation(decision, row[3])
        result = {'call_id': call, 'environment': env, 'budget_month': str(row[3]),
                  'reserved_nano': row[2], 'settlement_nano': decision['amount_nano'],
                  'confirmation': digest}
        if execute and confirm != digest:
            raise ReconciliationError('PREVIEW_CONFIRMATION_REQUIRED')
        if row[1] == 'settled':
            receipt = row[4].get('reconciliation') if type(row[4]) is dict else None
            if type(receipt) is dict and receipt.get('decision') == decision:
                return {**result, 'outcome': 'already_settled'}
            raise ReconciliationError('CONFLICTING_SETTLEMENT')
        if row[1] != 'unknown':
            raise ReconciliationError('UNKNOWN_STATE_REQUIRED')
        if row[5] is not None:
            request = conn.execute('SELECT status FROM chat_requests WHERE id=%s' + lock, (row[5],)).fetchone()
            if request and request[0] not in ('completed', 'failed'):
                raise ReconciliationError('REQUEST_NOT_TERMINAL')
        active = conn.execute('''SELECT 1 FROM ai_call_permits WHERE expires_at>clock_timestamp()
            AND (permit_id=%s OR chat_request_id=%s) LIMIT 1''', (call, row[5])).fetchone()
        if active:
            raise ReconciliationError('ACTIVE_PERMIT')
        period = conn.execute('SELECT settled_nano FROM ai_budget_periods WHERE environment=%s AND month=%s' + lock,
                              (env, row[3])).fetchone()
        if not period:
            raise ReconciliationError('PERIOD_MISSING')
        if period[0] + decision['amount_nano'] > 2**63-1:
            raise ReconciliationError('AMOUNT_OVERFLOW')
        result.update(period_before_nano=period[0], period_after_nano=period[0]+decision['amount_nano'],
                      open_reservation_removed_nano=row[2],
                      policy_will_be_disabled=decision['amount_nano'] > row[2])
        if not execute:
            return {**result, 'outcome': 'preview'}
        timestamp = conn.execute('SELECT clock_timestamp()').fetchone()[0]
        receipt = {'reconciliation': {'version': 1, 'decision': decision,
                                     'decided_at': timestamp.isoformat(), 'currency': 'USD'}}
        conn.execute('''UPDATE ai_provider_calls SET state='settled',settled_nano=%s,
            usage=%s::jsonb,finished_at=%s WHERE call_id=%s''',
            (decision['amount_nano'], json.dumps(receipt), timestamp, call))
        updated = conn.execute('''UPDATE ai_budget_periods SET settled_nano=settled_nano+%s
            WHERE environment=%s AND month=%s RETURNING month''',
            (decision['amount_nano'], env, row[3])).fetchone()
        if not updated:
            raise ReconciliationError('PERIOD_MISSING')
        if decision['amount_nano'] > row[2]:
            conn.execute('UPDATE ai_budget_policies SET enabled=false WHERE environment=%s', (env,))
        return {**result, 'outcome': 'settled'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--decision-file', required=True)
    parser.add_argument('--evidence-file', required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--confirm')
    args = parser.parse_args(argv)
    try:
        if Path(args.decision_file).stat().st_size > 8192:
            raise ReconciliationError('DECISION_TOO_LARGE')
        decision = validate(json.loads(Path(args.decision_file).read_text(encoding='utf-8-sig')))
        if resolve_environment() != decision['environment']:
            raise ReconciliationError('ENVIRONMENT_MISMATCH')
        with open(args.evidence_file, 'rb') as evidence:
            digest = hashlib.file_digest(evidence, 'sha256').hexdigest()
        if digest != decision['evidence_sha256']:
            raise ReconciliationError('EVIDENCE_HASH_MISMATCH')
        # Explicit dedicated variable: never load .env or fall back to DATABASE_URL.
        dsn = os.environ.get('FCA_RECONCILIATION_DSN')
        if not dsn:
            raise ReconciliationError('RECONCILIATION_DSN_REQUIRED')
        import psycopg
        with psycopg.connect(dsn, autocommit=True, connect_timeout=10) as conn:
            result = reconcile(conn, decision, execute=args.execute, confirm=args.confirm)
        print(json.dumps(result, sort_keys=True))
        return 0
    except ReconciliationError as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr)
    except Exception:
        # Connection/validation failures may contain credentials, paths or SQL.
        print('{"error":"RECONCILIATION_FAILED"}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
