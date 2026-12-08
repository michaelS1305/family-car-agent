"""Allowlisted operational metadata only. Never serialize exceptions or arguments."""
import logging
import json
from uuid import UUID

def operational_logger(name):
    target=logging.getLogger(name)
    if not target.handlers:
        handler=logging.StreamHandler()
        handler.setFormatter(logging.Formatter('%(message)s'))
        target.addHandler(handler)
    target.setLevel(logging.INFO)
    target.propagate=False
    return target


logger = operational_logger('fca.agent.tools')
usage_logger = operational_logger('fca.agent.usage')
flow_logger = operational_logger('fca.agent.lifecycle')


def event(stage, outcome, *, request_id=None, count=None, elapsed_ms=None, tool=None, reason=None, level=logging.INFO):
    """Only fixed enums and bounded numbers; no caller-provided text fields."""
    stages={'generation','request','admission','provider','budget','capacity','schema','context','candidates','proposal','decision','execution','recovery','finalization','authorization'}
    outcomes={'started','accepted','blocked','reserved','dispatched','settled','unknown','cancelled','completed','failed','validated','saved','selected','offered','created','approved','rejected','expired','replayed'}
    if stage not in stages or outcome not in outcomes:
        return
    payload={'event_version':1,'event':'ai_'+stage,'outcome':outcome}
    if tool in TOOLS:payload['tool']=tool
    allowed_reasons=REASONS | {'AI_INPUT_LIMIT','AI_PROVIDER_CONFIGURATION_INVALID','AI_POLICY_UNAVAILABLE',
        'AI_ATTEMPT_UNAVAILABLE','AI_USER_QUOTA_EXCEEDED','AI_BUDGET_EXHAUSTED','AI_LEDGER_INVALID',
        'AI_ENVIRONMENT_UNAVAILABLE','AI_CAPACITY_UNAVAILABLE','INCOMPLETE','REFUSAL','FUNCTION_COUNT_OR_NAME','INVALID_ARGUMENT_JSON'}
    if reason in allowed_reasons:payload['reason']=reason
    if isinstance(request_id,UUID):payload['request_id']=str(request_id)
    elif type(request_id) is str and len(request_id)==36:
        try:payload['request_id']=str(UUID(request_id))
        except ValueError:pass
    for key,value in (('count',count),('elapsed_ms',elapsed_ms)):
        if type(value) is int and 0<=value<=10**12:payload[key]=value
    try:flow_logger.log(level,json.dumps(payload,separators=(',',':')))
    except Exception:pass
from agent_inputs import MODELS
TOOLS = frozenset(MODELS)


def category(error):
    import psycopg
    from pydantic import ValidationError
    from agent_proposals import ProposalError
    from agent_time import TemporalClarification
    from reservation_rules import ReservationValidationError
    if isinstance(error,psycopg.Error):
        return 'database_timeout' if isinstance(error,psycopg.errors.QueryCanceled) else 'database_failure'
    if isinstance(error,(ValidationError,TemporalClarification,ProposalError,ReservationValidationError,ValueError)):
        return 'validation_failure'
    return 'application_failure'


REASONS=frozenset(('MISSING_DATE','MISSING_TIME_RANGE','INVALID_TIME_RANGE','MISSING_DESCRIPTION','AMBIGUOUS_VEHICLE','AMBIGUOUS_TARGET','TARGET_UNAVAILABLE','VEHICLE_UNAVAILABLE','PERMISSION_DENIED','MISSING_CHANGES','INVALID_MODEL_ARGUMENTS','NO_PROGRESS','TEMPORAL_CLARIFICATION_REQUIRED','WEEKDAY_DATE_CONFLICT','TEMPORAL_REFERENCE_UNAVAILABLE','TEMPORAL_SOURCE_MISMATCH','RESERVATION_CONFLICT','PROPOSAL_PERSISTED','CALENDAR_DATE_REQUIRED','TIME_RANGE_REQUIRED','NONEXISTENT_LOCAL_TIME','AMBIGUOUS_LOCAL_TIME'))
REASONS=REASONS | {'APPLICATION_MISSING_FIELD','APPLICATION_TYPE_ERROR','APPLICATION_INVARIANT','OVERNIGHT_CLARIFICATION_REQUIRED','COMPLETE_DATASET_LIMIT_EXCEEDED'}
REASONS=REASONS | {'INVALID_TOOL_ARGUMENTS','CONVERSATION_CONTEXT_CHANGED','INVALID_CONTINUATION','AGENT_INPUT_LIMIT'}
REASONS=REASONS | {'TARGET_CHANGED','SELECT_TARGET','STALE_CHOICE','NARROW_TARGET','NO_TARGET','MISSING_VEHICLE','MISSING_TIME','OWNERSHIP_DENIED','MAINTENANCE_FORBIDDEN','READ_RESULT','SUPPORT','CAPABILITIES','UNSUPPORTED','DATE_CLARIFICATION_REQUIRED'}


def failure_reason(error):
    if isinstance(error,KeyError): return 'APPLICATION_MISSING_FIELD'
    if isinstance(error,TypeError): return 'APPLICATION_TYPE_ERROR'
    if isinstance(error,RuntimeError): return 'APPLICATION_INVARIANT'
    return 'UNCLASSIFIED'

def emit(chat_id,name,outcome,request_id=None,reason=None):
    try:
        from uuid import UUID
        correlation=str(request_id) if isinstance(request_id,UUID) else None
        logger.info('operation=agent_tool chat_request_id=%s tool=%s outcome=%s request_id=%s reason=%s',
            chat_id if type(chat_id) is int else None,
            name if type(name) is str and name in TOOLS else 'unknown',
            outcome if outcome in ('success','clarification','database_timeout','database_failure','validation_failure','application_failure') else 'unknown',correlation,reason if reason in REASONS else 'UNCLASSIFIED')
    except Exception:
        pass


def provider_error_metadata(error):
    """Closed vocabulary; never read exception text, response bodies or requests."""
    import re
    from openai import APIStatusError
    result = dict.fromkeys(('provider_error_code', 'provider_error_type',
                            'provider_error_param', 'provider_request_id'), None)
    if not isinstance(error, APIStatusError):
        return result
    allowed = {
        'provider_error_code': {'invalid_value', 'invalid_parameter', 'invalid_request',
            'invalid_request_error', 'unsupported_parameter', 'unsupported_value',
            'unknown_parameter', 'missing_required_parameter', 'invalid_json_schema',
            'invalid_function_parameters', 'string_above_max_length', 'context_length_exceeded',
            'model_not_found', 'invalid_api_key', 'insufficient_quota', 'rate_limit_exceeded'},
        'provider_error_type': {'invalid_request_error', 'authentication_error',
            'permission_error', 'rate_limit_error', 'insufficient_quota', 'server_error'},
    }
    for field, attribute in (('provider_error_code', 'code'), ('provider_error_type', 'type')):
        value = getattr(error, attribute, None)
        result[field] = value if type(value) is str and value in allowed[field] else ('OTHER' if value is not None else None)
    value = getattr(error, 'param', None)
    roots = {'model', 'reasoning', 'service_tier', 'max_output_tokens', 'store',
             'tool_choice', 'parallel_tool_calls', 'tools', 'prompt_cache_key',
             'prompt_cache_options', 'input'}
    # Only schema field names from our fixed contract can appear in a parameter path.
    from agent_inputs import declarations
    names = {'effort', 'mode', 'ttl', 'type', 'name', 'description', 'parameters',
             'strict', 'role', 'content', 'text', 'prompt_cache_breakpoint'}
    def collect(value):
        if isinstance(value, dict):
            names.update(value.keys())
            for child in value.values(): collect(child)
        elif isinstance(value, list):
            for child in value: collect(child)
    for declaration in declarations(): collect(declaration['parameters_json_schema'])
    if type(value) is str and len(value) <= 192 and re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*|\.[0-9]{1,3}|\[[0-9]{1,3}\])*', value):
        tokens = re.findall(r'[A-Za-z_$][A-Za-z0-9_$]*|[0-9]+', value)
        if tokens[0] in roots and all(t in names or t.isdecimal() for t in tokens[1:]):
            result['provider_error_param'] = value
    if value is not None and result['provider_error_param'] is None:
        result['provider_error_param'] = 'OTHER'
    value = getattr(error, 'request_id', None)
    if type(value) is str and re.fullmatch(r'(?:req_[a-fA-F0-9]{32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})', value):
        result['provider_request_id'] = value
    elif value is not None:
        result['provider_request_id'] = 'OTHER'
    return result
