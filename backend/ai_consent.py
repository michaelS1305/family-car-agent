"""Account consent and cross-worker dispatch fence. No inferred/legacy consent."""
from contextlib import contextmanager
from deletion_gate import require_auth, require_request

VERSION = 'openai-1'


class ConsentRequired(Exception):
    pass


def identity(conn, user_id):
    row = conn.execute('SELECT auth_user_id FROM users WHERE id=%s', (user_id,)).fetchone()
    if not row or row[0] is None:
        raise ConsentRequired()
    return row[0]


def require(conn, user_id):
    row = conn.execute('SELECT state,notice_version FROM ai_consents WHERE auth_user_id=%s FOR SHARE',
                       (identity(conn, user_id),)).fetchone()
    if not row or row != ('granted', VERSION):
        raise ConsentRequired()


@contextmanager
def dispatch_guard(pool, request_id):
    # Transaction locks also work through Supabase transaction pooling.
    # Identity -> consent. Held through the bounded provider call; released
    # before finalization. A revocation must never acknowledge through this fence.
    with pool.connection(timeout=1) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='1s'")
            conn.execute("SET LOCAL idle_in_transaction_session_timeout='0'")
            require_request(conn, request_id)
            user=conn.execute('SELECT user_id FROM chat_requests WHERE id=%s',(request_id,)).fetchone()
            require(conn,user[0])
            yield


def snapshot(conn, auth):
    row = conn.execute('SELECT state,notice_version,revision,updated_at FROM ai_consents WHERE auth_user_id=%s', (auth,)).fetchone()
    return dict(state=row[0] if row else 'undecided', notice_version=VERSION,
                accepted_version=row[1] if row else None, revision=row[2] if row else 0,
                updated_at=row[3].isoformat() if row else None,
                allowed=bool(row and row[0]=='granted' and row[1]==VERSION))


def read(pool, auth):
    with pool.connection() as conn:
        require_auth(conn,auth)
        return snapshot(conn,auth)


def change(pool, auth, body):
    with pool.connection() as conn:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='1s'")
            require_auth(conn,auth)
            conn.execute("INSERT INTO ai_consents(auth_user_id) VALUES(%s) ON CONFLICT DO NOTHING", (auth,))
            revision=conn.execute('SELECT revision FROM ai_consents WHERE auth_user_id=%s FOR UPDATE',(auth,)).fetchone()[0]
            prior=conn.execute('SELECT state,notice_version,expected_revision FROM ai_consent_events WHERE auth_user_id=%s AND operation_id=%s',
                               (auth,body.operation_id)).fetchone()
            if prior:
                if prior != (body.state,body.notice_version,body.expected_revision):
                    raise ValueError('AI_CONSENT_OPERATION_CONFLICT')
                return snapshot(conn,auth)  # Replaying an old grant never undoes withdrawal.
            if revision != body.expected_revision:
                raise ValueError('AI_CONSENT_REVISION_CONFLICT')
            conn.execute('''UPDATE ai_consents SET state=%s,notice_version=%s,revision=revision+1,
                updated_at=clock_timestamp() WHERE auth_user_id=%s''',(body.state,body.notice_version,auth))
            conn.execute('''INSERT INTO ai_consent_events(auth_user_id,operation_id,state,notice_version,expected_revision)
                VALUES(%s,%s,%s,%s,%s)''',(auth,body.operation_id,body.state,body.notice_version,revision))
            return snapshot(conn,auth)
