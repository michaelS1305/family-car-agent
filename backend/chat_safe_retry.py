"""Explicit retry of proven pre-provider failures. Never grants legacy eligibility."""
import json
from chat_recovery import digest, PROTOCOL


def offer(conn, user, rid):
    row = conn.execute('''SELECT r.processing_attempts,r.created_at,r.retry_until
        FROM chat_requests r JOIN chat_context c ON c.user_id=r.user_id AND c.family_id=r.family_id
        WHERE r.id=%s AND r.user_id=%s AND r.family_id=%s AND r.status='failed'
        AND r.processing_attempts<3 AND r.retry_until>clock_timestamp() AND r.content_removed_at IS NULL
        AND r.safe_retry_metadata->>'phase'='eligible'
        AND (r.safe_retry_metadata->>'attempt')::int=r.processing_attempts
        AND (r.safe_retry_metadata->>'context_revision')::bigint=c.revision
        AND NOT EXISTS(SELECT 1 FROM chat_tool_actions a WHERE a.chat_request_id=r.id)
        AND NOT EXISTS(SELECT 1 FROM chat_action_proposals p WHERE p.origin_request_id=r.id)
        AND NOT EXISTS(SELECT 1 FROM ai_provider_calls p WHERE p.chat_request_id=r.id)
        AND NOT EXISTS(SELECT 1 FROM ai_call_permits p WHERE p.chat_request_id=r.id)
        AND r.ad_environment IS NULL AND NOT r.ad_counted''',
        (rid,user.user_id,user.family_id)).fetchone()
    return {'attempt':row[0],'started_at':row[1].isoformat(),'expires_at':row[2].isoformat()} if row else None


def claim(conn, user, request_id, text, expected, lease, protocol):
    """Caller owns the existing user admission lock; consumes an attempt once."""
    from chat_service import ChatError, _active_attempts
    row=conn.execute('''SELECT id,family_id,request_fingerprint,status,processing_attempts,safe_retry_metadata,error_payload,error_http_status
        FROM chat_requests WHERE user_id=%s AND request_id=%s FOR UPDATE''',(user.user_id,request_id)).fetchone()
    def deny():
        raise ChatError(409,'SAFE_RETRY_UNAVAILABLE','לא ניתן לנסות שוב את ההודעה הזו בבטחה. יש לרענן את השיחה.')
    if not row or row[1]!=user.family_id or bytes(row[2])!=digest(text) or protocol!=PROTOCOL:
        deny()
    metadata=row[5] or {}
    # An accepted command may be replayed after a lost response, but never
    # reopen a later failed attempt. Normal admission resolves its outcome.
    if metadata.get('accepted_from')==expected and row[4]>expected:
        if row[3]=='failed':
            detail=(row[6] or {}).get('detail',{})
            error=ChatError(row[7] or 502,detail.get('code','AI_UNAVAILABLE'),
                            detail.get('message','לא הצלחנו לקבל תשובה כרגע. אפשר לנסות שוב.'))
            error.safe_retry_offer=offer(conn,user,row[0])
            raise error
        return None
    if row[3]!='failed' or row[4]!=expected or not offer(conn,user,row[0]):
        deny()
    if _active_attempts(conn,user.user_id)>=2:
        raise ChatError(429,'CHAT_CONCURRENCY_LIMITED','יש הודעות שעדיין בעיבוד. נסו שוב בעוד רגע.',5)
    from chat_service import _consent_required
    _consent_required(conn,user.user_id)
    metadata={**metadata,'phase':'accepted','accepted_from':expected}
    conn.execute('''UPDATE chat_requests SET status='processing',error_payload=NULL,error_http_status=NULL,
        final_response=NULL,completed_at=NULL,processing_attempts=processing_attempts+1,
        lease_token=%s,lease_expires_at=clock_timestamp()+interval '120 seconds',updated_at=clock_timestamp(),
        safe_retry_metadata=%s::jsonb WHERE id=%s''',(lease,json.dumps(metadata),row[0]))
    return {'outcome':'recovered','id':row[0]}


def record(conn, rid, revision):
    # Called in the same transaction as the fenced failed transition. The exact
    # error type is checked by the caller; no HTTP-code or message heuristics.
    conn.execute('''UPDATE chat_requests r SET safe_retry_metadata=jsonb_build_object(
        'version',1,'phase','eligible','reason','AGENT_INPUT_LIMIT','attempt',processing_attempts,
        'context_revision',%s::bigint,'accepted_from',safe_retry_metadata->'accepted_from')
        WHERE r.id=%s AND r.status='failed' AND r.retry_until>clock_timestamp()
        AND NOT EXISTS(SELECT 1 FROM ai_provider_calls p WHERE p.chat_request_id=r.id)
        AND NOT EXISTS(SELECT 1 FROM ai_call_permits p WHERE p.chat_request_id=r.id)
        AND NOT EXISTS(SELECT 1 FROM chat_tool_actions a WHERE a.chat_request_id=r.id)
        AND NOT EXISTS(SELECT 1 FROM chat_action_proposals p WHERE p.origin_request_id=r.id)''',(revision,rid))


def check_context(pool,user,rid,revision):
    from chat_service import ChatError
    with pool.connection() as conn:
        row=conn.execute("SELECT to_jsonb(r)->'safe_retry_metadata' FROM chat_requests r WHERE id=%s AND user_id=%s AND family_id=%s",
                         (rid,user.user_id,user.family_id)).fetchone()
    metadata=row[0] if row else None
    if isinstance(metadata,dict) and metadata.get('phase')=='accepted' and metadata.get('context_revision')!=revision:
        raise ChatError(409,'SAFE_RETRY_UNAVAILABLE','הקשר השיחה השתנה. יש לרענן את השיחה ולבחור שוב.')
