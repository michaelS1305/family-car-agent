"""Historical Gemini research guard; not an active application/provider adapter.

No credentials, default price/FX, new database, or provider call on import.
Use the SAME durable budget ledger including prior physical acceptance spend.
"""
import json
from uuid import uuid4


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
    """Retired historical entry point; preserved evidence is read-only.

    A separately approved evaluator is required for the new provider adapter.
    """
    if not paid_execution_approved:raise ValueError('SEPARATE_PAID_APPROVAL_REQUIRED')
    raise ValueError('HISTORICAL_EVALUATOR_RETIRED_USE_FROZEN_EVIDENCE')
