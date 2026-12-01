"""Allowlisted operational metadata only. Never serialize exceptions or arguments."""
import logging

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
TOOLS = frozenset(('get_family_context','list_vehicles','latest_vehicle_usage',
    'list_reservations','list_maintenance','list_vehicle_usage','get_usage_statistics',
    'check_reservation_availability','lookup_support','resolve_temporal_expression',
    'resolve_calendar_range','resolve_temporal_followup','prepare_action_proposal','revise_action_proposal'))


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
REASONS=REASONS | {'INVALID_TOOL_ARGUMENTS','CONVERSATION_CONTEXT_CHANGED','INVALID_CONTINUATION'}
REASONS=REASONS | {'TARGET_CHANGED','APPROXIMATE_TARGET'}


def decision(stage, code=None, count=None):
    bucket='none' if count==0 else 'one' if count==1 else 'multiple' if type(count) is int and 1<count<=500 else 'limit' if type(count) is int else 'unknown'
    try:
        logger.info('operation=agent_decision stage=%s reason=%s candidates=%s',
                    stage if stage in {'temporal','candidates','continuation','terminal'} else 'unknown',
                    code if code in REASONS else 'UNCLASSIFIED',bucket)
    except Exception:
        pass


def validation(stage, field, expected, value, reason, *, present=True):
    """Only finite categories; neither values nor unknown field names are emitted."""
    fields={'vehicle','target','target_date_expression','description','date_expression',
            'time_expression','end_date_expression','continue_pending'}
    actual={str:'string',bool:'boolean',dict:'object',list:'array',int:'number',float:'number',type(None):'null'}.get(type(value),'other')
    shape='omitted' if not present else 'null' if value is None else 'empty' if type(value) is str and not value.strip() else 'oversized' if type(value) is str and len(value)>500 else 'present'
    try:
        logger.info('operation=agent_validation stage=%s field=%s expected=%s actual=%s shape=%s reason=%s',
                    stage if stage in {'shape','grounding','temporal','candidates','continuation'} else 'unknown',
                    field if field in fields else 'unknown', expected if expected in {'string','boolean','object'} else 'unknown',
                    actual,shape,reason if reason in {'unknown_field','type','source_mismatch','normalization_mismatch','stale_context','invalid_continuation','optional','missing'} else 'unknown')
    except Exception:
        pass

def failure_reason(error):
    if isinstance(error,KeyError): return 'APPLICATION_MISSING_FIELD'
    if isinstance(error,TypeError): return 'APPLICATION_TYPE_ERROR'
    if isinstance(error,RuntimeError): return 'APPLICATION_INVARIANT'
    return 'UNCLASSIFIED'
from agent_contracts import ACTIONS
TOOLS=TOOLS | frozenset('prepare_'+action for action in ACTIONS) | {'read_information','conversation_reply'}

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
