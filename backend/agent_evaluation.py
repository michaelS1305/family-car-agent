"""Operator-only paid evaluation adapter. Inert until separately approved.

No credentials, default price/FX, new database, or provider call on import.
Use the SAME durable budget ledger including prior physical acceptance spend.
"""
import json
import os
from uuid import uuid4
from urllib.parse import urlparse


class BudgetedGenerate:
    def __init__(self,generate,budget,*,paid_execution_approved=False,max_input_bytes=48000,max_output_tokens=2048):
        if not paid_execution_approved: raise ValueError('SEPARATE_PAID_APPROVAL_REQUIRED')
        if not 1<=max_input_bytes<=48000 or not 1<=max_output_tokens<=2048:
            raise ValueError('INVALID_EVALUATION_BOUND')
        self.generate,self.budget=generate,budget
        self.max_input_bytes,self.max_output_tokens=max_input_bytes,max_output_tokens
        self.calls=0

    def __call__(self,**kwargs):
        if kwargs.get('model')!='gemini-3.1-flash-lite':raise ValueError('UNAPPROVED_MODEL')
        config=dict(kwargs.get('config') or {})
        config['max_output_tokens']=self.max_output_tokens
        http=dict(config.get('http_options') or {})
        http['retry_options']={'attempts':1} # each charged network attempt must be reserved
        http['timeout']=min(http.get('timeout',30000),30000)
        config['http_options']=http
        kwargs={**kwargs,'config':config}
        def serializable(value):
            if hasattr(value,'model_dump'):return value.model_dump(mode='json',exclude_none=True)
            raise ValueError('UNSUPPORTED_EVALUATION_CONTENT')
        # Includes instruction, schemas, history, source and original SDK parts.
        size=len(json.dumps(kwargs,ensure_ascii=False,default=serializable).encode('utf-8'))
        if size>self.max_input_bytes:raise ValueError('EVALUATION_INPUT_BOUND')
        self.budget.reserve(str(uuid4()),size,self.max_output_tokens)
        self.calls+=1
        return self.generate(**kwargs) # never refund failed/uncertain calls


def run_case(request_id,message,user,budget,*,reviewed_prior_spend_micro_ils,paid_execution_approved=False):
    """Actual chat orchestration, permits, tools, proposals, finalization and usage.

    Requires a separately prepared synthetic predecessor+current schema fixture.
    No fixture creation/migration is performed here. No proposal is approved.
    """
    if not paid_execution_approved:raise ValueError('SEPARATE_PAID_APPROVAL_REQUIRED')
    parsed=urlparse(os.environ.get('DATABASE_URL',''))
    if (parsed.hostname,parsed.port,parsed.path)!=('127.0.0.1',55479,'/fca_agent_disposable'):
        raise ValueError('DISPOSABLE_LOCAL_DATABASE_REQUIRED')
    if os.environ.get('SMART_AGENT_ENABLED')!='true':raise ValueError('LOCAL_PROTOCOL_OPT_IN_REQUIRED')
    # Validate actual server before importing application services or executing
    # any mutation. These checks are not authorization for a live environment.
    import psycopg
    with psycopg.connect(os.environ['DATABASE_URL']) as conn:
        row=conn.execute('SELECT current_database(),current_setting(\'server_version_num\')').fetchone()
        if row[0]!='fca_agent_disposable' or not 170000<=int(row[1])<180000:raise ValueError('LOCAL_PG17_REQUIRED')
        if not conn.execute("SELECT 1 FROM users u JOIN families f ON f.id=u.family_id WHERE u.id=%s AND u.family_id=%s AND u.name='Synthetic' AND f.name='Synthetic'",(user.user_id,user.family_id)).fetchone():
            raise ValueError('SYNTHETIC_FIXTURE_REQUIRED')
    budget.reconcile_prior_spend(reviewed_prior_spend_micro_ils)
    import ai_service,chat_service
    from unittest.mock import patch
    guarded=BudgetedGenerate(ai_service.client.models.generate_content,budget,paid_execution_approved=True)
    with patch.object(ai_service.client.models,'generate_content',guarded):
        result=chat_service.process_chat_message(request_id,message,user,agent_protocol='agent-proposals-v1')
    return result,guarded.calls
