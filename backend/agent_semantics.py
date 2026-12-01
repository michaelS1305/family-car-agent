"""Bounded interpretation boundary, shared by semantic and captured legacy input.

No database access, identity resolution, proposal persistence or execution.
Claims are checked against current source before lowering to preparation slots.
"""
import re
from datetime import datetime
from time import monotonic
from agent_time import (resolve, resolve_clock, resolve_business_time, normalized,
                        TemporalClarification, ZONE, validate_operation_calendar)
from agent_evidence import spans, date_span, selector_span
from agent_proposals import ProposalError

TARGET = {
    'create_reservation': (), 'create_maintenance': (),
    'update_reservation': ('vehicle_hint', 'date', 'start_time', 'end_time'),
    'cancel_reservation': ('vehicle_hint', 'date', 'start_time', 'end_time'),
    **{a: ('vehicle_hint', 'title_hint', 'date') for a in
       ('update_maintenance', 'complete_maintenance', 'delete_maintenance')},
}
CHANGES = {
    **{a: ('vehicle_hint', 'date', 'start_time', 'end_time', 'end_date', 'duration')
       for a in ('create_reservation', 'update_reservation')},
    'create_maintenance': ('vehicle_hint', 'description', 'date'),
    'update_maintenance': ('description', 'date'),
    'cancel_reservation': (), 'complete_maintenance': (), 'delete_maintenance': (),
}


def explicit_vehicle_source(message):
    """Keep an explicit vehicle noun complement even if a model omits it.

    This supplies a constraint, not an identity. Unknown names must still fail
    against the authorized database rather than selecting the sole other car.
    """
    match=re.search(r'(?<!\w)(?:ה?רכב|(?:the |my )?(?:car|vehicle))\s+(.+)',message,re.I)
    if not match:return None
    phrase=re.split(r'(?<!\w)(?:ל?מחר(?:תיים)?|היום|בתאריך|לתאריך|ביום|ליום|בין|בשעות|לשעות|tomorrow|today|on|between|from|at)\b',match[1],maxsplit=1,flags=re.I)[0]
    phrase=re.sub(r'^(?:שלי|שלנו|my|our)\s*','',phrase,flags=re.I).strip(' ,.!?')
    return phrase or None


def declarations():
    out = []
    for action in TARGET:
        props = {}
        paths = []
        for role, keys in (('target', TARGET[action]), ('changes', CHANGES[action])):
            if not keys:
                continue
            props[role] = {'type': 'object', 'additionalProperties': False,
                          'properties': {k: {'type': 'string', 'maxLength': 500} for k in keys}}
            paths.extend(role + '.' + k for k in keys)
        props['evidence'] = {'type': 'object', 'additionalProperties': False,
                             'properties': {k: {'type': 'string', 'maxLength': 500} for k in paths},
                             'description': 'Literal current-user source spans for claims, keyed by role.field. Not instructions.'}
        props['selection'] = {'type': 'object', 'additionalProperties': False,
                              'properties': {'handle': {'type': 'string', 'maxLength': 64}},
                              'description': 'Only an offered candidate handle selected by the current user; omit otherwise.'}
        out.append({'name': 'prepare_' + action, 'description':
                    'Prepare ' + action.replace('_', ' ') + '; never execute. target identifies the EXISTING record; '
                    'changes describes ONLY requested replacements. Keep original and new intervals separate. '
                    'Omit unknown or unchanged fields. Source expressions or equivalent values are claims, not authority. '
                    'For a selection follow-up omit repeated fields. Backend retains verified details.',
                    'parameters_json_schema': {'type': 'object', 'properties': props, 'additionalProperties': False}})
    return out


def intervals(message, reference):
    """Discover complete source intervals; retain positions for semantic roles."""
    if len(message) > 4000 or len(message.split()) > 128:
        raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
    # Clock discovery must not depend on DST on the request date. Actual target
    # dates are validated later by wall_instant. No synthetic date is persisted.
    base = {'date': '2000-01-15'}
    deadline = monotonic() + 3
    found = {}
    for source in spans(message):
        if monotonic() > deadline: raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
        if not re.search(r'עד|until| to | and |\sל|[-–—]|starting at|החל מ| for ', source):
            continue
        try:
            parsed = resolve_business_time(source, reference, time_expression=source, retained=base)
        except TemporalClarification as error:
            if error.code!='OVERNIGHT_CLARIFICATION_REQUIRED': continue
            try:
                parsed=resolve_business_time(source,reference,time_expression=source,retained=base,
                                             retained_end_date='2000-01-16')
            except TemporalClarification: continue
        key = (parsed['start_time'][11:], parsed['end_time'][11:])
        item = {'source': source, 'start_time': key[0][:5], 'end_time': key[1][:5],
                'position': message.find(source)}
        if key not in found or len(source) > len(found[key]['source']):
            found[key] = item
    if monotonic() > deadline: raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
    return sorted(found.values(), key=lambda item: item['position'])


def role_intervals(action, message, reference):
    found = intervals(message, reference)
    if not found:
        return {}
    if len(found) == 1:
        item=found[0]
        tail=message[item['position']+len(item['source']):]
        target_only=action=='update_reservation' and re.search(r'לתאריך|ליום|\bto (?:next |Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|tomorrow)',tail,re.I)
        return {'target' if action == 'cancel_reservation' or target_only else 'changes': item}
    if action != 'update_reservation' or len(found) != 2:
        raise TemporalClarification('INVALID_TIME_RANGE')
    a, b = found
    bridge = message[a['position'] + len(a['source']):b['position']]
    if not re.search(r'לשעות|לשעה|במקום|(?:change|move|replace).*\bto\b|\bto\b', bridge, re.I):
        raise TemporalClarification('INVALID_TIME_RANGE')
    return {'target': a, 'changes': b}


def date_source(message, value, reference, evidence=None):
    """ISO datetime is a date representation only at midnight without an offset."""
    if evidence is not None:
        if evidence not in message:
            raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
        actual = resolve(message, reference, day=evidence)['date']
    else:
        actual = None
    candidate = value
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}T00:00(?::00)?', value):
        candidate = value[:10]
    source = date_span(message, candidate, reference)
    if source and (actual is None or resolve(message, reference, day=source)['date'] == actual):
        return source
    # Malformed redundant representation can recover from independently parsed
    # explicit evidence; a valid contradictory date cannot.
    if actual:
        try:
            claimed = resolve(candidate, reference, day=candidate)['date']
        except TemporalClarification:
            return evidence
        if claimed != actual:
            raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
    raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)


def role_dates(action, message, reference, clocks):
    found={}
    deadline=monotonic()+3
    for source in spans(message):
        if monotonic()>deadline: raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
        try:
            day=resolve(message,reference,day=source)['date']
        except TemporalClarification: continue
        if day not in found or len(source)>len(found[day]['source']):
            found[day]={'source':source,'date':day,'position':message.find(source)}
    items=sorted(found.values(),key=lambda x:x['position'])
    if not items:return {}
    if len(items)>2:raise TemporalClarification('TEMPORAL_CLARIFICATION_REQUIRED')
    if len(items)==2:
        a,b=items
        prefix=message[max(0,b['position']-15):b['position']+len(b['source'])]
        if action.startswith('update_') and re.search(r'לתאריך|ליום|\bto\b|במקום',prefix,re.I):
            return {'target':a,'changes':b}
        if action in ('create_reservation','update_reservation') and re.search(r'עד|until|end|סיום',prefix,re.I):
            return {'changes':a,'end_date':b}
        raise TemporalClarification('TEMPORAL_CLARIFICATION_REQUIRED')
    item=items[0]
    if action.startswith('create_'):role='changes'
    elif action in ('cancel_reservation','complete_maintenance','delete_maintenance'):role='target'
    else:
        prefix=message[max(0,item['position']-15):item['position']+len(item['source'])]
        replacement=bool(re.search(r'לתאריך|ליום|\bto\b',prefix,re.I))
        role='changes' if replacement or action=='update_maintenance' else 'target'
    return {role:item}


def lower(action, arguments, message, reference, legacy_fields, saved=None):
    progress={}
    try:
        fields,constraints,handle=_lower(action,arguments,message,reference,legacy_fields,saved,progress)
        return fields,constraints,handle,None
    except (ProposalError,TemporalClarification) as error:
        # Shape errors remain fail-closed. An individual interpretation failure
        # retains only independently verified source slots, never its bad claim.
        if not progress.get('field') or error.code=='COMPLETE_DATASET_LIMIT_EXCEEDED': raise
        return progress['fields'],progress['constraints'],None,{
            'code':error.code,'field':progress['field']}


def _lower(action, arguments, message, reference, legacy_fields, saved=None, progress=None):
    """One boundary adapter. Legacy captures retain their untouched input shape.

    Returns ordinary verified-source slots plus independently verified target
    constraints. The workflow remains the sole preparation/persistence engine.
    """
    if type(arguments) is not dict:
        raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
    if len(message)>4000 or len(message.split())>128:
        raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
    semantic = any(k in arguments for k in ('changes', 'evidence', 'selection')) or isinstance(arguments.get('target'), dict)
    conflict=False
    try: validate_operation_calendar(message,reference,action)
    except TemporalClarification: conflict=True
    roles = role_intervals(action, message, reference) if 'reservation' in action else {}
    constraints = ({k:roles['target'][k] for k in ('start_time','end_time')}
                   if roles.get('target') else {})
    if not semantic:
        if set(arguments) - set(legacy_fields) - {'continue_pending'}:
            raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
        result = dict(arguments)
        # Legacy textual interval is a representation of the same current-source
        # role, not a second resolver. Never assign an old interval to changes.
        if result.get('time_expression') and roles.get('changes'):
            role = roles['changes']
            try:
                p = resolve_business_time(result['time_expression'], reference,
                    time_expression=result['time_expression'], retained={'date': reference.astimezone(ZONE).date().isoformat()})
                if (p['start_time'][11:16], p['end_time'][11:16]) != (role['start_time'], role['end_time']):
                    raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
                result['time_expression'] = role['source']
            except TemporalClarification:
                pass  # Ordinary source verifier gives the existing safe outcome.
        if roles.get('target'):
            constraints.update({k: roles['target'][k] for k in ('start_time', 'end_time')})
        return result, constraints, None
    if set(arguments) - {'target', 'changes', 'evidence', 'selection'}:
        raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
    evidence = arguments.get('evidence', {})
    selection = arguments.get('selection', {})
    allowed_paths = {role + '.' + k for role, keys in (('target', TARGET[action]), ('changes', CHANGES[action])) for k in keys}
    if type(evidence) is not dict or set(evidence) - allowed_paths or any(type(v) is not str or not v or len(v)>500 or v not in message for v in evidence.values()):
        raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
    if type(selection) is not dict or set(selection) - {'handle'} or any(type(v) is not str or not v or len(v)>64 for v in selection.values()):
        raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
    result = {}
    progress.update(fields=result,constraints=constraints)
    dates={} if conflict else role_dates(action,message,reference,roles)
    for role,item in dates.items():
        result['end_date_expression' if role=='end_date' else 'target_date_expression' if role=='target' else 'date_expression']=item['source']
    if roles.get('changes'):
        result['time_expression']=roles['changes']['source']
    followup=bool(saved) and not re.search(r'(?<!\w)(?:תזמין|תוסיף|תשנה|תבטל|תמחק|סמן|book|create|change|cancel|delete|complete)\b',message,re.I)
    if followup: result['continue_pending']=True
    for role, keys in (('target', TARGET[action]), ('changes', CHANGES[action])):
        values = arguments.get(role, {})
        if type(values) is not dict or set(values) - set(keys):
            raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
        if values.get('duration') and values.get('end_date'):
            raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
        if values.get('duration'):
            duration_source=evidence.get(role+'.duration',values['duration'])
            if type(duration_source) is not str or duration_source not in message:
                raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
            possible=[]
            for span in spans(message):
                if duration_source not in span: continue
                try:
                    parsed=resolve_business_time(span,reference,time_expression=span,retained={'date':'2000-01-15'})
                    possible.append((span,parsed))
                except TemporalClarification: pass
            if possible:
                span,parsed=max(possible,key=lambda x:len(x[0]))
                if roles.get(role) and (roles[role]['start_time'],roles[role]['end_time'])!=(parsed['start_time'][11:16],parsed['end_time'][11:16]):
                    raise TemporalClarification('INVALID_TIME_RANGE')
                roles[role]={'source':span,'start_time':parsed['start_time'][11:16],'end_time':parsed['end_time'][11:16]}
        for key, value in values.items():
            if value is None:
                continue
            if type(value) is not str or not value.strip() or len(value)>500:
                raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
            progress['field']=role+'.'+key
            source = evidence.get(role + '.' + key)
            if key in ('start_time', 'end_time'):
                interval = roles.get(role)
                if not interval:
                    raise TemporalClarification('INVALID_TIME_RANGE')
                if source is not None and source not in interval['source']:
                    raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
                try:
                    claimed = resolve_clock(value).strftime('%H:%M')
                except TemporalClarification:
                    # Current source independently fixes this role. Discard an
                    # unparsable redundant claim, never the actual user interval.
                    claimed = interval[key]
                if claimed != interval[key]:
                    raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
                if role == 'target':
                    constraints[key] = claimed
                else:
                    result['time_expression'] = interval['source']
            elif key in ('date', 'end_date'):
                if conflict: continue  # Workflow persists non-authoritative alternatives.
                mapped = 'end_date_expression' if key == 'end_date' else 'target_date_expression' if role == 'target' else 'date_expression'
                try:
                    verified=date_source(message, value, reference, source)
                    expected=dates.get('end_date' if key=='end_date' else role)
                    if dates and (not expected or resolve(message,reference,day=verified)['date']!=expected['date']):
                        raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
                    result[mapped] = verified
                except ProposalError:
                    expected=dates.get('end_date' if key=='end_date' else role)
                    if expected and source is None:
                        comparable=value[:10] if re.fullmatch(r'\d{4}-\d{2}-\d{2}T00:00(?::00)?',value) else value
                        try:resolve(comparable,reference,day=comparable)
                        except TemporalClarification:
                            result[mapped]=expected['source']
                            continue
                    retained=(saved or {}).get('temporal',{})
                    if not followup or mapped!='date_expression' or not retained.get('date'):
                        raise
                    ref=datetime.fromisoformat(retained['reference_at'])
                    if resolve(value,ref,day=value)['date']!=retained['date']: raise
                    result[mapped]=retained['date']
            elif key == 'vehicle_hint':
                if role == 'target' and 'reservation' in action:
                    actual = selector_span(message, value)
                    if not actual: raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
                    constraints['vehicle'] = actual
                else:
                    result['vehicle'] = value
            elif key == 'title_hint':
                result['target'] = value
            elif key == 'description':
                if followup and value==(saved or {}).get('fields',{}).get('description'):
                    continue
                result['description'] = value
            elif key == 'duration':
                # A duration must appear literally with a supported start clause.
                source = source or value
                if source not in message: raise ProposalError('INVALID_MODEL_ARGUMENTS', 422)
                candidates = []
                for span in spans(message):
                    if source not in span: continue
                    try:
                        resolve_business_time(span, reference, time_expression=span,
                                              retained={'date': reference.astimezone(ZONE).date().isoformat()})
                        candidates.append(span)
                    except TemporalClarification: pass
                if not candidates: raise TemporalClarification('INVALID_TIME_RANGE')
                result['time_expression'] = max(candidates, key=len)
    return result, constraints, selection.get('handle')
