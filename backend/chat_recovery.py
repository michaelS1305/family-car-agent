"""Chat transport lifecycle only. Never calls a provider or executes a proposal."""
import base64
import hashlib
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

PROTOCOL = 'chat-recovery-v2'
HOUR = timedelta(hours=1)
WEEK = timedelta(hours=168)
MONTH = timedelta(days=30)


def enabled():
    return os.getenv('FCA_CHAT_RECOVERY_V2', 'false').lower() == 'true'


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).digest()


def timestamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Explicit timezone required')
    return result.astimezone(timezone.utc)


def receipt(request_id, outcome, at):
    # A terminal acknowledgment is not a fabricated historical assistant message.
    return {'request_id': str(request_id), 'status': 'completed', 'recovery_receipt': outcome,
            'assistant_message': {'role': 'assistant', 'content': '', 'created_at': at.isoformat()},
            'proposals': []}


def settle_locked(conn, user, row):
    """Caller owns user admission lock + request FOR UPDATE. Runtime holds SHARE
    on the request through each transaction, so this fences late commits too."""
    rid, request_id, state, created, lease, response = row
    now = conn.execute('SELECT clock_timestamp()').fetchone()[0]
    if state != 'processing':
        if response and created >= now - MONTH:
            return response
        return receipt(request_id, 'completed' if state == 'completed' else 'failed', now)
    if lease > now:
        return None
    action = conn.execute("SELECT 1 FROM chat_tool_actions WHERE chat_request_id=%s AND status='completed'", (rid,)).fetchone()
    proposal = conn.execute('SELECT proposal_id FROM chat_action_proposals WHERE origin_request_id=%s', (rid,)).fetchone()
    outcome = 'completed' if action else 'proposal_saved' if proposal else 'closed_without_execution'
    result = receipt(request_id, outcome, now)
    conn.execute("""UPDATE chat_requests SET status='completed',final_response=%s::jsonb,
        error_payload=NULL,error_http_status=NULL,completed_at=clock_timestamp(),updated_at=clock_timestamp(),
        lease_expires_at=clock_timestamp() WHERE id=%s""", (json.dumps(result), rid))
    return result


def inspect_request(pool, user, request_id):
    from agent_proposals import scope
    with pool.connection() as conn:
        scope(conn, user)
        conn.execute('SELECT pg_advisory_xact_lock(%s,%s)', (1178686275, user.user_id))
        row = conn.execute('''SELECT id,request_id,status,created_at,lease_expires_at,final_response,family_id,retry_until
            FROM chat_requests WHERE user_id=%s AND request_id=%s FOR UPDATE''', (user.user_id, request_id)).fetchone()
        now = conn.execute('SELECT clock_timestamp()').fetchone()[0]
        if not row:
            # Reuse admission's existing creation-rate bound; known-result reads
            # remain available and do not consume an AI message quota.
            count=conn.execute("SELECT count(*) FROM chat_requests WHERE user_id=%s AND created_at>clock_timestamp()-interval '60 seconds'",(user.user_id,)).fetchone()[0]
            if count>=10:
                from chat_service import ChatError
                raise ChatError(429,'CHAT_RATE_LIMITED','יש להמתין רגע לפני בירור נוסף.',60)
            # Absence is durably fenced against concurrent/late initiation. This
            # endpoint is used only for recovery, not a pre-send existence check.
            result = receipt(request_id, 'closed_without_execution', now)
            conn.execute('''INSERT INTO chat_requests(request_id,user_id,family_id,original_message,status,
                lease_token,lease_expires_at,final_response,completed_at)
                VALUES(%s,%s,%s,'[recovery closure]','completed',%s,clock_timestamp(),%s::jsonb,clock_timestamp())''',
                (request_id,user.user_id,user.family_id,uuid4(),json.dumps(result)))
            return {'state':'settled','response':result,'server_time':now.isoformat()}
        if row[6] != user.family_id:
            from chat_service import ChatError
            raise ChatError(409,'REQUEST_CONTEXT_CHANGED','הבקשה שייכת להקשר משפחתי אחר.')
        if row[2] != 'processing' or row[7] <= now:
            result = settle_locked(conn,user,row[:6])
            if result:
                return {'state':'settled','response':result,'server_time':now.isoformat()}
        return {'state':'processing','server_time':now.isoformat(),'retry_after_seconds':5}


def admission(conn, user, request_id, text, started, protocol):
    """Called under the SAME advisory lock as _claim_request, before lookup/insert."""
    from chat_service import ChatError
    row = conn.execute('''SELECT id,request_id,status,created_at,lease_expires_at,final_response,
        family_id,request_fingerprint,retry_until FROM chat_requests
        WHERE user_id=%s AND request_id=%s FOR UPDATE''',(user.user_id,request_id)).fetchone()
    now = conn.execute('SELECT clock_timestamp()').fetchone()[0]
    if row:
        if row[6] != user.family_id:
            raise ChatError(409,'REQUEST_CONTEXT_CHANGED','ההקשר המשפחתי השתנה.')
        if bytes(row[7]) != digest(text):
            raise ChatError(409,'IDEMPOTENCY_KEY_REUSED','מזהה הבקשה כבר בשימוש.')
        # Existing server creation is authoritative; no retry timestamp update.
        if row[2] != 'processing' or now >= row[8]:
            result=settle_locked(conn,user,row[:6])
            if result is not None: return result
            raise ChatError(409,'CHAT_IN_PROGRESS','הבקשה עדיין בעיבוד.',5)
        if protocol != PROTOCOL or started is None:
            raise ChatError(503,'CHAT_RECOVERY_REQUIRED','יש לברר את תוצאת הבקשה.',5)
        return None
    if protocol != PROTOCOL or started is None:
        raise ChatError(426,'CHAT_CLIENT_UPDATE_REQUIRED','יש לעדכן את האפליקציה לפני שליחת בקשה חדשה.')
    try: began=timestamp(started)
    except (ValueError,TypeError,AttributeError):
        raise ChatError(400,'CHAT_START_INVALID','מועד תחילת הבקשה אינו תקין.') from None
    if began > now:
        raise ChatError(409,'CHAT_CLOCK_INVALID','יש לרענן את השיחה לפני שליחה.')
    if began <= now-HOUR:
        # Do not raise: the terminal tombstone must COMMIT.
        result=receipt(request_id,'closed_without_execution',now)
        conn.execute('''INSERT INTO chat_requests(request_id,user_id,family_id,original_message,status,
            lease_token,lease_expires_at,final_response,completed_at,client_started_at)
            VALUES(%s,%s,%s,%s,'completed',%s,clock_timestamp(),%s::jsonb,clock_timestamp(),%s)''',
            (request_id,user.user_id,user.family_id,text,uuid4(),json.dumps(result),began))
        return result
    return None


def history(pool,user,before=None,limit=50):
    from agent_proposals import get, scope
    from chat_service import ChatError
    key=None
    if before:
        try:
            if len(before)>256: raise ValueError()
            value=json.loads(base64.urlsafe_b64decode(before))
            if not isinstance(value,list) or len(value)!=2 or type(value[1]) is not int or value[1]<1: raise ValueError()
            key=(timestamp(value[0]),value[1])
        except Exception: raise ChatError(400,'INVALID_HISTORY_CURSOR','לא ניתן לטעון את העמוד.') from None
    with pool.connection() as conn:
        scope(conn,user)
        now=conn.execute('SELECT clock_timestamp()').fetchone()[0]
        args=[user.user_id,user.family_id,now-WEEK,now]
        clause=''
        if key: clause=' AND (cm.occurred_at,cm.id)<(%s,%s)';args.extend(key)
        args.append(min(50,max(1,limit))+1)
        rows=conn.execute('''SELECT cm.id,cr.request_id,cr.status,cm.role,cm.content,cm.occurred_at,cr.id
            FROM conversation_messages cm JOIN chat_requests cr ON cr.id=cm.chat_request_id
            WHERE cm.user_id=%s AND cr.family_id=%s AND cr.user_id=cm.user_id
            AND cm.occurred_at>=%s AND cm.occurred_at<=%s AND cr.status IN ('processing','completed','failed')
            AND NOT (COALESCE(cr.final_response,'{}'::jsonb) ? 'action_result')'''+clause+
            ' ORDER BY cm.occurred_at DESC,cm.id DESC LIMIT %s',args).fetchall()
        more=len(rows)>min(50,max(1,limit)); rows=rows[:min(50,max(1,limit))]
        cursor=base64.urlsafe_b64encode(json.dumps([rows[-1][5].isoformat(),rows[-1][0]]).encode()).decode() if more else None
        origins=[r[6] for r in rows if r[3]=='assistant']
        ids=conn.execute('SELECT proposal_id FROM chat_action_proposals WHERE user_id=%s AND family_id=%s AND origin_request_id=ANY(%s)',(user.user_id,user.family_id,origins)).fetchall()
        from chat_safe_retry import offer
        return {'messages':[{'message_id':r[0],'request_id':str(r[1]),'request_status':r[2],
            'role':r[3],'content':r[4],'created_at':r[5].isoformat(),
            'safe_retry':offer(conn,user,r[6]) if r[2]=='failed' and r[3]=='user' else None} for r in reversed(rows)],
            'proposals':[get(conn,user,r[0]) for r in ids], 'next_cursor':cursor,
            'server_time':now.isoformat(),'window_start':(now-WEEK).isoformat()}


def maintain(pool):
    if not enabled(): return
    # Each bounded transaction has its own connection and failure boundary.
    try:
        with pool.connection() as conn:
            conn.execute("SET LOCAL lock_timeout='1s'");conn.execute("SET LOCAL statement_timeout='5s'")
            rows=conn.execute("""SELECT id,request_id,status,created_at,lease_expires_at,final_response
                FROM chat_requests WHERE retry_until<clock_timestamp()
                AND (status='processing' OR (content_removed_at IS NULL AND created_at<clock_timestamp()-interval '30 days'))
                ORDER BY created_at,id LIMIT 100 FOR UPDATE SKIP LOCKED""").fetchall()
            for row in rows:
                result=settle_locked(conn,None,row)
                if result is None: continue
                conn.execute('''UPDATE chat_requests SET original_message=NULL,content_removed_at=clock_timestamp(),
                    final_response=CASE WHEN status='completed' THEN %s::jsonb ELSE NULL END,
                    error_payload=CASE WHEN status='failed' THEN '{"detail":{"code":"CHAT_CONTENT_REMOVED"}}'::jsonb ELSE NULL END
                    WHERE id=%s AND created_at<clock_timestamp()-interval '30 days' AND content_removed_at IS NULL''',
                    (json.dumps(receipt(row[1],result.get('recovery_receipt','completed' if row[2]=='completed' else 'failed'),datetime.now(timezone.utc))),row[0]))
            conn.execute("""DELETE FROM conversation_messages WHERE id IN (SELECT id FROM conversation_messages
                WHERE occurred_at<clock_timestamp()-interval '30 days' ORDER BY occurred_at,id LIMIT 200 FOR UPDATE SKIP LOCKED)""")
            conn.execute("""UPDATE chat_context SET context='{}',revision=revision+1,updated_at=clock_timestamp()
                WHERE (user_id,family_id) IN (SELECT user_id,family_id FROM chat_context c
                WHERE updated_at<clock_timestamp()-interval '30 days' AND NOT EXISTS
                (SELECT 1 FROM chat_requests r WHERE r.user_id=c.user_id AND r.family_id=c.family_id AND r.status='processing')
                ORDER BY updated_at LIMIT 100 FOR UPDATE SKIP LOCKED)""")
            logging.getLogger('fca.chat.retention').info('operation=chat_retention outcome=completed count=%d',len(rows))
    except Exception:
        logging.getLogger('fca.chat.retention').warning('operation=chat_retention outcome=retry reason=MAINTENANCE_UNAVAILABLE')
