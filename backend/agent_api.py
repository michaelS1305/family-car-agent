"""Authenticated structured confirmations; never exposed as model functions."""
import os
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ValidationError
from auth_service import get_current_user
from agent_contracts import Decision, PROTOCOL
from agent_proposals import ProposalError, scope, get, execute, encoded, expire_pending
from agent_diagnostics import event

router=APIRouter(prefix='/api/chat/agent',tags=['chat'])

def enabled(): return os.getenv('SMART_AGENT_ENABLED','false').lower()=='true'

@router.get('/capabilities')
def capabilities(response: Response,user=Depends(get_current_user)):
    response.headers['Cache-Control']='no-store'
    return {'protocol':PROTOCOL,'enabled':enabled(),'confirmation':'structured_user_decision',
            'proposal_ttl_seconds':600,'max_active_proposals':1, **recovery_capabilities()}


@router.get('/proposals')
def proposals(response:Response,user=Depends(get_current_user)):
    from database import pool
    response.headers['Cache-Control']='no-store'
    with pool.connection() as conn:
        scope(conn,user)
        expire_pending(conn,user)
        ids=conn.execute("""SELECT proposal_id FROM chat_action_proposals WHERE user_id=%s AND family_id=%s
            ORDER BY created_at DESC LIMIT 30""",(user.user_id,user.family_id)).fetchall()
        return {'proposals':[get(conn,user,row[0]) for row in reversed(ids)]}

@router.get('/proposals/{proposal_id}')
def proposal(proposal_id:UUID,response:Response,user=Depends(get_current_user)):
    from database import pool
    response.headers['Cache-Control']='no-store'
    try:
        with pool.connection() as conn:
            scope(conn,user)
            return get(conn,user,proposal_id)
    except ProposalError as error:
        raise HTTPException(error.status,detail={'code':error.code}) from None

@router.post('/decisions')
def decision(body:Decision,response:Response,user=Depends(get_current_user)):
    event('decision','approved' if body.decision=='approve' else 'rejected',request_id=body.request_id)
    from database import pool
    from chat_service import (_claim_request,_check_attempt_on_connection,_response,ChatError,
                              _log_chat_processing_failure)
    response.headers['Cache-Control']='no-store'
    token=str(uuid4())
    canonical=encoded(body.model_dump(mode='json',exclude={'started_at','recovery_protocol'}))
    # A disabled feature must still acknowledge previously committed requests.
    if not enabled():
        with pool.connection() as conn:
            scope(conn,user)
            stored=conn.execute('''SELECT original_message,final_response FROM chat_requests
                WHERE user_id=%s AND family_id=%s AND request_id=%s AND status='completed' ''',
                (user.user_id,user.family_id,body.request_id)).fetchone()
            if stored and stored[0]==canonical: return stored[1]
        raise HTTPException(503,detail={'code':'AGENT_PROTOCOL_UNAVAILABLE'})
    try:
        claim=_claim_request(user,body.request_id,canonical,token,
                             display_message='אישור הפעולה' if body.decision=='approve' else 'ביטול ההצעה',
                             started_at=body.started_at,recovery_protocol=body.recovery_protocol)
        if claim['outcome']=='completed': return claim['response']
        if claim['outcome']=='processing':
            raise ChatError(409,'CHAT_IN_PROGRESS','הבקשה עדיין בעיבוד.',2)
        if claim['outcome']=='failed':
            detail=(claim['error'] or {}).get('detail',{})
            raise ChatError(claim['status_code'] or 502,detail.get('code','AI_UNAVAILABLE'),detail.get('message','הבקשה לא הושלמה.'))
        if claim['outcome'] not in ('claimed','recovered'):
            raise ChatError(409,'IDEMPOTENCY_KEY_REUSED','הבקשה אינה תואמת לבקשה המקורית.')
        chat_id=claim['id']
        with pool.connection() as conn:
            scope(conn,user)
            owned=conn.execute('''SELECT id FROM chat_requests WHERE id=%s AND user_id=%s AND family_id=%s
                AND lease_token=%s AND status='processing' FOR UPDATE''',
                (chat_id,user.user_id,user.family_id,token)).fetchone()
            if not owned: raise ProposalError('CHAT_LEASE_LOST')
            _check_attempt_on_connection(conn,chat_id,token)
            try:
                result=execute(conn,user,body,chat_id,token)
            except ProposalError as error:
                result={'success':False,'code':error.code}
            try: info=get(conn,user,body.proposal_id)
            except ProposalError: info=None
            state=info['state'] if info else 'failed'
            from agent_response import decision_text
            text=decision_text(state,result.get('success'),info['presentation'] if info else {})
            reply={**_response(body.request_id,text),'proposals':[info] if info else [],'action_result':result}
            conn.execute('''INSERT INTO conversation_messages(user_id,role,content,created_at,chat_request_id)
                VALUES(%s,'assistant',%s,%s,%s)''',(user.user_id,text,reply['assistant_message']['created_at'],chat_id))
            conn.execute('''UPDATE chat_requests SET status='completed',final_response=%s::jsonb,
                completed_at=clock_timestamp(),updated_at=clock_timestamp() WHERE id=%s''',(encoded(reply),chat_id))
            _check_deadline(conn,chat_id)
        event('execution','completed' if result.get('success') else 'blocked',request_id=body.request_id)
        return reply
    except ChatError as error:
        raise HTTPException(error.status_code,detail=error.detail()) from None
    except ProposalError as error:
        raise HTTPException(error.status,detail={'code':error.code}) from None
    except Exception as error:
        _log_chat_processing_failure(error,'confirmation',body.request_id)
        raise HTTPException(503,detail={'code':'CHAT_RECOVERY_REQUIRED','retry_after_seconds':5}) from None

def _check_deadline(conn,chat_id):
    from chat_service import _check_finalization_deadline
    _check_finalization_deadline(conn,chat_id)


def recovery_capabilities():
    from datetime import datetime, timezone
    from chat_recovery import enabled, PROTOCOL as RECOVERY
    return {'recovery_protocol': RECOVERY if enabled() else None,
            'server_time':datetime.now(timezone.utc).isoformat()}

@router.get('/history')
def weekly_history(response:Response,before:str|None=None,user=Depends(get_current_user)):
    from database import pool
    from chat_recovery import enabled, history
    from chat_service import ChatError
    response.headers['Cache-Control']='no-store'
    if not enabled(): raise HTTPException(503,detail={'code':'CHAT_PROTOCOL_UNAVAILABLE'})
    try: return history(pool,user,before)
    except ChatError as e: raise HTTPException(e.status_code,detail=e.detail()) from None
    except ProposalError as e: raise HTTPException(e.status,detail={"code":e.code}) from None

@router.post('/requests/{request_id}/status')
def request_status(request_id:UUID,response:Response,user=Depends(get_current_user)):
    from database import pool
    from chat_recovery import enabled, inspect_request
    from chat_service import ChatError
    response.headers['Cache-Control']='no-store'
    if not enabled(): raise HTTPException(503,detail={'code':'CHAT_PROTOCOL_UNAVAILABLE'})
    try: return inspect_request(pool,user,request_id)
    except ChatError as e: raise HTTPException(e.status_code,detail=e.detail()) from None
    except ProposalError as e: raise HTTPException(e.status,detail={"code":e.code}) from None


@router.get('/usage')
def usage_status(response:Response,user=Depends(get_current_user)):
    from database import pool
    from ai_budget import quota_status,BudgetUnavailable
    from environment import EnvironmentUnavailable
    response.headers['Cache-Control']='no-store'
    try: return quota_status(pool,user)
    except (BudgetUnavailable,EnvironmentUnavailable):
        raise HTTPException(503,detail={'code':'AI_USAGE_UNAVAILABLE'}) from None
    except ProposalError as error:
        raise HTTPException(error.status,detail={'code':error.code}) from None
