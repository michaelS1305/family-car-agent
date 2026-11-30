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


def emit(chat_id,name,outcome,request_id=None):
    try:
        from uuid import UUID
        correlation=str(request_id) if isinstance(request_id,UUID) else None
        logger.info('operation=agent_tool chat_request_id=%s tool=%s outcome=%s request_id=%s',
            chat_id if type(chat_id) is int else None,
            name if type(name) is str and name in TOOLS else 'unknown',
            outcome if outcome in ('success','clarification','database_timeout','database_failure','validation_failure','application_failure') else 'unknown',correlation)
    except Exception:
        pass
