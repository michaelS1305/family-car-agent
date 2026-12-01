"""Business preparation only. The model supplies source text, never identities.

Runs inside AgentTools' existing identity/family/request/context transaction.
The existing proposal service exclusively owns persistence and execution.
"""
import re
from time import monotonic
from datetime import datetime, date, time, timedelta
from uuid import uuid4
from agent_contracts import ACTIONS
from agent_proposals import prepare, ProposalError
from agent_time import (resolve, resolve_business_time, exact_span, normalized,
                        TemporalClarification, ZONE, wall_instant, display_day)
import agent_reads

FIELDS = {
    'create_reservation': ('vehicle','date_expression','time_expression','end_date_expression'),
    'update_reservation': ('target','target_date_expression','vehicle','date_expression','time_expression','end_date_expression'),
    'cancel_reservation': ('target','target_date_expression'),
    'create_maintenance': ('vehicle','description','date_expression'),
    'update_maintenance': ('target','target_date_expression','vehicle','description','date_expression'),
    'complete_maintenance': ('target','target_date_expression','vehicle'),
    'delete_maintenance': ('target','target_date_expression','vehicle'),
}
NAMES = {'prepare_'+action:action for action in ACTIONS}
QUESTIONS = {
    'MISSING_DATE': ('לאיזה תאריך?', 'Which date?'),
    'MISSING_TIME_RANGE': ('באילו שעות?', 'What time range?'),
    'INVALID_TIME_RANGE': ('מה שעת ההתחלה והסיום, כולל בוקר או ערב?', 'What are the start and end times, including AM or PM?'),
    'MISSING_DESCRIPTION': ('איזה טיפול להוסיף?', 'What maintenance should be added?'),
    'AMBIGUOUS_VEHICLE': ('לאיזה רכב התכוונת?', 'Which vehicle do you mean?'),
    'AMBIGUOUS_TARGET': ('לאיזו הזמנה או טיפול התכוונת?', 'Which reservation or maintenance item do you mean?'),
    'TARGET_UNAVAILABLE': ('לא נמצא פריט מתאים שניתן לשנות. איזה פריט התכוונת?', 'No matching editable item was found. Which item do you mean?'),
    'VEHICLE_UNAVAILABLE': ('לא נמצא רכב פעיל מתאים.', 'No matching active vehicle was found.'),
    'PERMISSION_DENIED': ('רק מי שיצר את המשפחה יכול לשנות טיפולים; אפשר לשנות רק הזמנות שלך.', 'Only the family creator can manage maintenance; you can change only your own reservations.'),
    'CONVERSATION_CONTEXT_CHANGED': ('הבקשה השתנתה בינתיים. לא בוצעה פעולה. נא לשלוח שוב את הבקשה הנוכחית.', 'The conversation changed. No action was performed. Please resend the current request.'),
    'INVALID_CONTINUATION': ('לא נשמרה בקשה מתאימה להמשך. נא לשלוח את הבקשה המלאה.', 'No matching request is available to continue. Please send the complete request.'),
    'TARGET_CHANGED': ('הפריט השתנה מאז הבקשה הקודמת. לא בוצעה פעולה. נא לשלוח שוב את הבקשה.', 'The item changed since the previous request. No action was performed. Please resend your request.'),
    'MISSING_CHANGES': ('מה לשנות בפריט?', 'What should be changed?'),
    'INVALID_MODEL_ARGUMENTS': ('לא הצלחתי להבין את הפרטים. אפשר לנסח אותם שוב?', 'I could not understand the details. Could you rephrase them?'),
    'NO_PROGRESS': ('לא הצלחתי להשלים את הבדיקה. לא בוצעה פעולה. אפשר לנסח את הבקשה מחדש?', 'I could not complete the check. No action was performed. Could you rephrase?'),
    'TEMPORAL_CLARIFICATION_REQUIRED': ('מה התאריך והשעות הרצויים?', 'What date and times do you mean?'),
    'OVERNIGHT_CLARIFICATION_REQUIRED': ('מה תאריך הסיום של ההזמנה?', 'What is the reservation end date?'),
    'AMBIGUOUS_LOCAL_TIME': ('השעה מופיעה פעמיים במעבר לשעון חורף. איזו שעה אחרת לבחור?', 'That time occurs twice during the clock change. Which unambiguous time should I use?'),
    'NONEXISTENT_LOCAL_TIME': ('השעה לא קיימת במעבר לשעון קיץ. איזו שעה אחרת לבחור?', 'That local time does not exist during the clock change. Which other time should I use?'),
    'COMPLETE_DATASET_LIMIT_EXCEEDED': ('הטווח גדול מדי לבדיקה מלאה. אפשר לצמצם אותו?', 'The range is too large for a complete check. Could you narrow it?'),
}


def question(code, message):
    pair=QUESTIONS.get(code, QUESTIONS['TEMPORAL_CLARIFICATION_REQUIRED'])
    return pair[0 if re.search(r'[\u0590-\u05ff]',message) else 1]


def declarations():
    from agent_semantics import declarations as semantic_declarations
    return semantic_declarations()


def source_fields(action, arguments, message):
    if type(arguments) is not dict or set(arguments)-set(FIELDS[action])-{'continue_pending'}:
        raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
    if type(arguments.get('continue_pending',False)) is not bool:
        raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
    fields={}
    for key in FIELDS[action]:
        value=arguments.get(key)
        if value is None: continue
        if type(value) is not str or not value.strip() or len(value)>500 or value not in message:
            raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
        fields[key]=value.strip()
    return fields


from agent_evidence import matches


def verified_fields(tools, conn, context, action, arguments, continuing=False):
    from agent_evidence import selector_span, date_span, time_span, generic_vehicle
    from agent_diagnostics import validation
    if type(arguments) is not dict or set(arguments)-set(FIELDS[action])-{'continue_pending'}:
        validation('shape', 'unknown', 'object', arguments, 'unknown_field')
        raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
    if type(arguments.get('continue_pending',False)) is not bool:
        validation('shape', 'continue_pending', 'boolean', arguments.get('continue_pending'), 'type')
        raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
    fields, evidence, invalid = {}, {}, False
    for key in FIELDS[action]:
        value=arguments.get(key)
        if value is None: continue
        source=None; provenance='current_message'
        if type(value) is str and value.strip() and len(value)<=500:
            if key=='description':
                source=value if value in tools.message else None
                saved=context.get('pending_business',{})
                if source is None and continuing and saved.get('calendar_conflict'):
                    if value==saved.get('fields',{}).get(key) and saved.get('evidence',{}).get(key):
                        source=value;provenance='retained_description'
            elif key in ('vehicle','target'):
                source=selector_span(tools.message,value)
                if source is None and key=='target' and 'maintenance' in action:
                    from agent_clarification import approximate_source
                    source=approximate_source(tools.message,value)
                saved=context.get('pending_business',{})
                if source is None and key=='target' and continuing and saved.get('calendar_conflict'):
                    if value==saved.get('fields',{}).get(key) and saved.get('target_snapshot'):
                        source=value;provenance='retained_target'
                if key=='target' and action=='cancel_reservation':
                    from agent_evidence import verified_reservation_target
                    equivalent=verified_reservation_target(conn,tools,context,value)
                    if equivalent is not None:
                        source=equivalent;provenance='verified_reservation'
                if source is None and key=='vehicle' and continuing:
                    saved=context.get('pending_business',{})
                    verified=saved.get('vehicle_evidence',{})
                    if saved.get('action')==action and verified.get('ref')==saved.get('vehicle_ref'):
                        row=conn.execute('SELECT display_name FROM vehicles WHERE vehicle_ref=%s AND family_id=%s AND retired_at IS NULL',
                            (verified['ref'],tools.user.family_id)).fetchone()
                        import hashlib
                        if row and hashlib.sha256(row[0].encode()).hexdigest()==verified.get('label_hash') and matches(value,row[0]) and not generic_vehicle(value):
                            source=row[0];provenance='retained_vehicle'
                if source is None and key=='vehicle' and generic_vehicle(tools.message):
                    cars=conn.execute('SELECT vehicle_ref,display_name FROM vehicles WHERE family_id=%s AND retired_at IS NULL ORDER BY id LIMIT 2',(tools.user.family_id,)).fetchall()
                    if len(cars)==1 and matches(value,cars[0][1]):
                        source=cars[0][1];provenance='sole_vehicle'
                # Same-request authorized reads only. Re-querying current rows
                # prevents stale read evidence from granting target access.
                if source is None and key in ('target','vehicle'):
                    read=context.get('read_evidence',{})
                    for item in read.get('items',[]):
                        if read.get('request')!=str(tools.request_id) or read.get('action')!=action: continue
                        if item.get('kind')=='vehicle_ref' and generic_vehicle(tools.message):
                            row=conn.execute('SELECT display_name FROM vehicles WHERE vehicle_ref=%s AND family_id=%s AND retired_at IS NULL',(item['ref'],tools.user.family_id)).fetchone()
                            import hashlib
                            if row and hashlib.sha256(row[0].encode()).hexdigest()==item.get('label_hash') and matches(value,row[0]):
                                source=row[0];provenance='authorized_read'
            elif value in tools.message:
                source=value
            elif key=='time_expression':
                source=time_span(tools.message,value,tools.reference)
            else:
                source=date_span(tools.message,value,tools.reference)
                if source is None and continuing and key=='date_expression':
                    saved=context.get('pending_business',{})
                    retained=saved.get('temporal',{})
                    if retained.get('reference_at'):
                        try:
                            old_reference=datetime.fromisoformat(retained['reference_at'])
                            if resolve(value,old_reference,day=value)['date']==retained.get('date'):
                                source=retained['date'];provenance='retained_date'
                        except (ValueError,TemporalClarification): pass
        if source is None:
            invalid=True
            reason='type' if type(value) is not str else 'source_mismatch' if key=='description' else 'normalization_mismatch'
            validation('grounding',key,'string',value,reason)
        else:
            fields[key]=source.strip()
            evidence[key]={'source':source,'kind':provenance,'reference_at':tools.reference.isoformat()}
    return fields,evidence,invalid


def run(tools,conn,context,action,arguments):
    deadline=monotonic()+3
    def check_budget():
        if monotonic()>deadline: raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
    from agent_diagnostics import decision
    from agent_time import validate_operation_calendar
    from agent_calendar import TEMPORAL_FIELDS, state, reference, choice
    from agent_semantics import lower, explicit_vehicle_source
    from agent_clarification import valid, initialize, stamp, choose, offer, offer_vehicles, approximate, selection_like
    saved=context.get('pending_business',{})
    if saved and not valid(saved,tools,action):
        context.pop('pending_business',None)
        saved={}
    if not saved and selection_like(tools.message):
        raise ProposalError('INVALID_CONTINUATION',422)
    original_arguments=arguments
    arguments,target_constraints,handle,interpretation_issue=lower(action,arguments,tools.message,tools.reference,FIELDS[action],saved)
    selected_choice=choose(saved,tools.message,handle)
    if selected_choice:
        arguments['continue_pending']=True
    elif saved.get('candidates') and selection_like(tools.message):
        # An ambiguous selection is still the same offered set, never a new
        # unqualified mutation. Preserve replacement fields and expiry.
        tools._save(conn,{**context,'pending_business':{**saved,'revision':tools.revision+1}})
        return {'workflow_terminal':True,'clarification_required':True,'code':'AMBIGUOUS_TARGET',
                'clarification':'\n'.join(str(i)+'. '+x['label'] for i,x in enumerate(saved['candidates'],1))+'\n'+question('AMBIGUOUS_TARGET',tools.message)}
    elif saved.get('candidates') and normalized(tools.message).strip(' .!?') in ('לא','no','none','אף אחת','אף אחד'):
        context.pop('pending_business',None)
        tools._save(conn,context)
        return {'workflow_terminal':True,'clarification_required':True,'code':'TARGET_UNAVAILABLE',
                'clarification':question('TARGET_UNAVAILABLE',tools.message)}
    # Calendar failure is retained as non-executable, independently grounded
    # evidence. The normal permission/entity path still runs before saving it.
    conflict=None
    try:
        validate_operation_calendar(tools.message,tools.reference,action)
    except TemporalClarification as error:
        conflict=error
    continuing=arguments.get('continue_pending',False) if type(arguments) is dict else False
    chosen=None
    if saved.get('calendar_conflict') and not conflict and arguments.get('continue_pending') is not False:
        ref=reference(tools,action,saved)
        if ref is not None: chosen=choice(tools,saved,ref)
        if chosen: continuing=True
        elif continuing: raise ProposalError('INVALID_CONTINUATION',422)
    if conflict:
        # Do not let either conflicting date acquire authority. Unknown fields
        # still reach the ordinary shape validator rather than being discarded.
        arguments={k:v for k,v in arguments.items() if k not in TEMPORAL_FIELDS and k!='continue_pending'}
        continuing=False
    if chosen:
        # Validate model date against the independent user choice, not vice versa.
        slot='target_date_expression' if action in ('cancel_reservation','complete_maintenance','delete_maintenance') else 'date_expression'
        supplied=arguments.get(slot)
        if supplied is not None:
            try:
                if resolve(tools.message+'\n'+supplied,ref,day=supplied)['date']!=chosen:
                    raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
            except (TemporalClarification,TypeError): raise ProposalError('INVALID_MODEL_ARGUMENTS',422)
        arguments={k:v for k,v in arguments.items() if k!=slot}
    # A whole-message clock interval can fill the exact outstanding hours slot.
    # Never infer continuation for a new action/topic or an explicit false flag.
    if type(arguments) is dict and 'continue_pending' not in arguments and saved.get('action')==action and saved.get('missing')=='MISSING_TIME_RANGE':
        try:
            resolve_business_time(tools.message,tools.reference,time_expression=tools.message,
                                  retained=saved.get('temporal'))
            continuing=True
        except TemporalClarification: pass
    fields,evidence,invalid=verified_fields(tools,conn,context,action,arguments,continuing)
    if chosen:
        fields[slot]=chosen
        evidence[slot]={'source':tools.message,'kind':'resolved_calendar_choice','reference_at':ref.isoformat()}
    if continuing and saved.get('action')!=action:
        decision('continuation','INVALID_CONTINUATION')
        raise ProposalError('INVALID_CONTINUATION',422)
    if continuing and saved.get('vehicle_evidence'):
        import hashlib
        anchor=saved['vehicle_evidence']
        row=conn.execute('SELECT display_name FROM vehicles WHERE vehicle_ref=%s AND family_id=%s AND retired_at IS NULL',
                         (anchor['ref'],tools.user.family_id)).fetchone()
        if not row: raise ProposalError('VEHICLE_UNAVAILABLE',422)
        if hashlib.sha256(row[0].encode()).hexdigest()!=anchor['label_hash']:
            raise ProposalError('TARGET_CHANGED',422)
    pending=dict(saved) if continuing else {'action':action,'fields':{}}
    initialize(pending,tools,action)
    if selected_choice:
        if selected_choice.get('kind')=='vehicle':
            row=conn.execute('SELECT vehicle_ref,display_name FROM vehicles WHERE vehicle_ref=%s AND family_id=%s AND retired_at IS NULL',
                             (selected_choice['fingerprint'][0],tools.user.family_id)).fetchone()
            if not row or [str(x) for x in row]!=selected_choice['fingerprint']:
                raise ProposalError('TARGET_CHANGED',422)
            import hashlib
            pending['vehicle_ref']=str(row[0])
            pending['vehicle_evidence']={'ref':str(row[0]),'label_hash':hashlib.sha256(row[1].encode()).hexdigest()}
        else:
            pending['target_ref']=selected_choice['fingerprint'][0]
            pending['target_snapshot']=selected_choice['fingerprint']
        pending.pop('candidates',None)
    if target_constraints:
        pending['target_constraints']={**pending.get('target_constraints',{}),**target_constraints}
    if conflict: pending['calendar_conflict']=state(tools,action,conflict)
    # Retain validated source fields, not model history or arbitrary prose.
    pending['fields']={**pending.get('fields',{}),**fields}
    pending['evidence']={**pending.get('evidence',{}),**evidence}
    values=pending['fields']
    blocked=set(pending.get('invalid_fields',[]))-set(fields)
    if selected_choice: blocked.discard('target');blocked.discard('target_date_expression')
    for key in FIELDS[action]:
        if arguments.get(key) is not None and key not in fields:
            # A bad repeated model value is not permission to erase verified
            # evidence. Block preparation until that concept is resolved.
            blocked.add(key)
    pending['invalid_fields']=sorted(blocked)

    def finish(code,text=None):
        check_budget()
        if code=='INVALID_MODEL_ARGUMENTS' and text is None and pending.get('invalid_fields'):
            missing=pending['invalid_fields'][0]
            specific={'target':'AMBIGUOUS_TARGET','vehicle':'AMBIGUOUS_VEHICLE',
                      'time_expression':'INVALID_TIME_RANGE','date_expression':'MISSING_DATE',
                      'target_date_expression':'MISSING_DATE','end_date_expression':'OVERNIGHT_CLARIFICATION_REQUIRED',
                      'description':'MISSING_DESCRIPTION'}
            text=question(specific[missing],tools.message)
        if conflict and code!='PERMISSION_DENIED':
            code,text=conflict.code,conflict.clarification
        if code=='TEMPORAL_CLARIFICATION_REQUIRED':
            code='MISSING_DATE' if 'maintenance' in action or not pending.get('temporal') else 'INVALID_TIME_RANGE'
        pending['missing']=code
        stamp(pending,tools,code)
        import json
        if len(json.dumps(pending,ensure_ascii=False).encode('utf-8'))>32768:
            raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
        missing={'MISSING_DATE':'date_expression','MISSING_TIME_RANGE':'time_expression','MISSING_DESCRIPTION':'description'}.get(code)
        if missing:
            from agent_diagnostics import validation
            validation('shape',missing,'string',arguments.get(missing),'missing',present=missing in arguments)
        decision('terminal',code)
        if code=='PERMISSION_DENIED':
            context.pop('pending_business',None)
        elif values or pending.get('temporal') or pending.get('candidates'):
            context['pending_business']=pending
        else:
            context.pop('pending_business',None)
        tools._save(conn,context)
        return {'workflow_terminal':True,'success':False,'clarification_required':True,
                'code':code,'clarification':text or question(code,tools.message)}

    if interpretation_issue:
        pending['unresolved_field']=interpretation_issue['field']
        leaf=interpretation_issue['field'].split('.')[-1]
        slot={'start_time':'time_expression','end_time':'time_expression','duration':'time_expression',
              'date':'target_date_expression' if interpretation_issue['field'].startswith('target.') else 'date_expression',
              'end_date':'end_date_expression','title_hint':'target','vehicle_hint':'vehicle','description':'description'}[leaf]
        pending['invalid_fields']=sorted(set(pending['invalid_fields'])|{slot})
        clock=interpretation_issue['field'].endswith(('start_time','end_time','duration'))
        hebrew=bool(re.search(r'[\u0590-\u05ff]',tools.message))
        text=('מה השעות של ההזמנה הקיימת, ומה השעות החדשות?' if clock else 'איזה תאריך התכוונת לציין לפריט הקיים, ואיזה לתוצאה החדשה?') if hebrew else ('Which hours identify the existing reservation, and which are the new hours?' if clock else 'Which date identifies the existing item, and which date is the requested change?')
        if action.startswith('create_'):text=question('INVALID_TIME_RANGE' if clock else 'MISSING_DATE',tools.message)
        if leaf in ('title_hint','vehicle_hint','description','end_date'):
            text=question({'title_hint':'AMBIGUOUS_TARGET','vehicle_hint':'AMBIGUOUS_VEHICLE','description':'MISSING_DESCRIPTION','end_date':'OVERNIGHT_CLARIFICATION_REQUIRED'}[leaf],tools.message)
        return finish(interpretation_issue['code'],text)

    # Resolve a changed date now, but never reinterpret a retained relative date.
    if chosen and slot=='date_expression':
        pending['temporal']=resolve(chosen,ref,day=chosen)
    elif 'date_expression' in fields and evidence['date_expression']['kind']!='retained_date':
        try:
            pending['temporal']=resolve(tools.message,tools.reference,day=fields['date_expression'])
        except TemporalClarification as error:
            decision('temporal',error.code)
            pending.pop('temporal',None)
            return finish(error.code,error.clarification)
    if 'end_date_expression' in fields:
        try:
            pending['end_date']=resolve(tools.message,tools.reference,day=fields['end_date_expression'])['date']
        except TemporalClarification as error: return finish(error.code,error.clarification)
    if invalid or pending['invalid_fields']:
        return finish('INVALID_MODEL_ARGUMENTS')
    if action=='cancel_reservation' and not values.get('target'):
        from agent_evidence import reservation_selector
        selector,_=reservation_selector(tools.message,tools.reference)
        if selector and not pending.get('target_constraints'): values['target']=selector
    if action=='cancel_reservation' and not values.get('target_date_expression'):
        from agent_evidence import spans
        found={}
        for span in spans(tools.message):
            try: found[resolve(span,tools.reference,day=span)['date']]=span
            except TemporalClarification: pass
        if len(found)>1: return finish('AMBIGUOUS_TARGET')
        if found:
            fields['target_date_expression']=values['target_date_expression']=next(iter(found.values()))
    if 'maintenance' in action:
        creator=conn.execute('SELECT created_by_user_id FROM families WHERE id=%s',(tools.user.family_id,)).fetchone()
        if not creator or creator[0]!=tools.user.user_id: return finish('PERMISSION_DENIED')
    cars=conn.execute('SELECT vehicle_ref,display_name FROM vehicles WHERE family_id=%s AND retired_at IS NULL ORDER BY id LIMIT 501',
                      (tools.user.family_id,)).fetchall()
    if len(cars)>500: raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
    selected=[row for row in cars if matches(values['vehicle'],row[1])] if values.get('vehicle') else cars
    semantic_request=any(k in original_arguments for k in ('changes','evidence','selection')) or isinstance(original_arguments.get('target'),dict)
    explicit_car=explicit_vehicle_source(tools.message) if semantic_request and not continuing else None
    if explicit_car and action.startswith('create_'):
        selected=[row for row in selected if matches(explicit_car,row[1])]
    if pending.get('vehicle_ref') and 'vehicle' not in fields:
        selected=[row for row in selected if str(row[0])==pending['vehicle_ref']]
    if action=='update_reservation' and not isinstance(original_arguments.get('target'),dict) and 'changes' not in original_arguments and fields.get('time_expression') and fields.get('date_expression') and not values.get('target_date_expression'):
        if not re.search(r'מתאריך|לתאריך|from .* to |במקום',tools.message):
            values['target_date_expression']=fields['date_expression']
            fields['target_date_expression']=fields['date_expression']
    if action=='cancel_reservation' and values.get('target') and not values.get('target_date_expression'):
        from agent_evidence import spans
        dates={}
        for span in spans(values['target']):
            try:
                parsed=resolve(tools.message,tools.reference,day=span)['date']
                if len(span)>len(dates.get(parsed,'')): dates[parsed]=span
            except TemporalClarification: pass
        if len(dates)>1: return finish('AMBIGUOUS_TARGET')
        if dates:
            span=next(iter(dates.values()))
            fields['target_date_expression']=span;values['target_date_expression']=span
            pending['evidence']['target_date_expression']={'source':span,'kind':'current_message','reference_at':tools.reference.isoformat()}
    target=None
    if not action.startswith('create_'):
        if 'reservation' in action:
            targets=conn.execute("""SELECT r.reservation_ref,v.vehicle_ref,v.display_name,r.start_time,r.end_time
                FROM reservations r JOIN users u ON u.id=r.user_id LEFT JOIN vehicles v ON v.id=r.vehicle_id
                WHERE r.user_id=%s AND u.family_id=%s AND r.status='active' ORDER BY r.start_time LIMIT 501""",
                (tools.user.user_id,tools.user.family_id)).fetchall()
        else:
            targets=conn.execute("""SELECT m.maintenance_ref,v.vehicle_ref,m.description,m.scheduled_date,m.completed
                FROM vehicle_maintenance m JOIN vehicles v ON v.id=m.vehicle_id
                WHERE v.family_id=%s AND v.retired_at IS NULL ORDER BY m.id LIMIT 501""",(tools.user.family_id,)).fetchall()
        if len(targets)>500: raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
        if selected_choice and selected_choice.get('kind')!='vehicle':
            from agent_clarification import fingerprint as current_fingerprint
            current=next((row for row in targets if str(row[0])==selected_choice['fingerprint'][0]),None)
            if not current or current_fingerprint(current)!=selected_choice['fingerprint']:
                pending.pop('target_ref',None);pending.pop('target_snapshot',None)
                return finish('TARGET_CHANGED')
        car_names={row[0]:row[1] for row in cars}
        constraints=pending.get('target_constraints',{})
        if explicit_car and not values.get('vehicle'):
            targets=[row for row in targets if matches(explicit_car,car_names.get(row[1],''))]
        if constraints.get('vehicle'):
            targets=[row for row in targets if matches(constraints['vehicle'],car_names.get(row[1],''))]
        for clock_key,index in (('start_time',3),('end_time',4)):
            if constraints.get(clock_key):
                targets=[row for row in targets if str(row[index])[11:16]==constraints[clock_key]]
        unfiltered=targets
        if semantic_request and 'maintenance' in action and not values.get('target') and not pending.get('target_ref'):
            from agent_evidence import selector_span
            named=[row for row in targets if selector_span(tools.message,row[2] or '')]
            if named: targets=named
            elif not values.get('target_date_expression') and not values.get('vehicle'):
                return finish('AMBIGUOUS_TARGET')
        if pending.get('target_ref') and not any(k in fields for k in ('target','target_date_expression')):
            targets=[row for row in targets if str(row[0])==pending['target_ref']]
        elif values.get('target'):
            selector=values['target']
            if action=='cancel_reservation':
                selector=re.sub(r'^(?:תבטל|בטל|cancel)\s+','',selector,flags=re.I)
            if 'reservation' in action and values.get('target_date_expression'):
                # Remove only a qualifier independently resolved by the same date policy.
                resolve(tools.message+'\n'+values['target_date_expression'],tools.reference,day=values['target_date_expression'])
                selector=selector.replace(values['target_date_expression'],'').strip()
                selector=re.sub(r'(?<!\w)ל(?!\w)','',selector)
            targets=[row for row in targets if matches(selector,(row[2] or '')+' '+car_names.get(row[1],''))]
        if values.get('target_date_expression'):
            try:
                if 'target_date_expression' in fields:
                    pending['target_date']=chosen if chosen and slot=='target_date_expression' else resolve(tools.message,tools.reference,day=fields['target_date_expression'])['date']
                targets=[row for row in targets if str(row[3])[:10]==pending['target_date']]
            except TemporalClarification as error: return finish(error.code,error.clarification)
        if values.get('vehicle') and 'maintenance' in action:
            targets=[row for row in targets if row[1] in {car[0] for car in selected}]
        decision('candidates',count=len(targets))
        if not targets and values.get('target') and 'maintenance' in action:
            suggestions=[]
            for row in unfiltered:
                check_budget()
                if approximate(values['target'],row[2] or ''): suggestions.append(row)
            if values.get('vehicle'):
                suggestions=[row for row in suggestions if row[1] in {car[0] for car in selected}]
            if pending.get('target_date'):
                suggestions=[row for row in suggestions if str(row[3])[:10]==pending['target_date']]
            if suggestions:
                return finish('APPROXIMATE_TARGET',offer(pending,suggestions,car_names,action,True,bool(re.search(r'[\u0590-\u05ff]',tools.message))))
        if len(targets)!=1:
            text=offer(pending,targets,car_names,action,False,bool(re.search(r'[\u0590-\u05ff]',tools.message))) if targets else None
            return finish('AMBIGUOUS_TARGET' if targets else 'TARGET_UNAVAILABLE',text)
        target=targets[0]
        fingerprint=[str(value) if value is not None else None for value in target]
        if continuing and pending.get('target_snapshot') and pending.get('target_ref')==str(target[0]) and pending['target_snapshot']!=fingerprint:
            pending.pop('target_ref',None);pending.pop('target_snapshot',None)
            return finish('TARGET_CHANGED')
        pending['target_ref']=str(target[0]);pending['target_snapshot']=fingerprint
        # Vehicle changes apply to reservation updates only; maintenance target's
        # vehicle is immutable. Target ownership is rechecked by prepare/snapshot.
        if not values.get('vehicle') or 'maintenance' in action:
            selected=[row for row in cars if row[0]==target[1]]
    if conflict:
        if len(selected)==1:
            import hashlib
            pending['vehicle_ref']=str(selected[0][0])
            pending['vehicle_evidence']={'ref':str(selected[0][0]),'label_hash':hashlib.sha256(selected[0][1].encode()).hexdigest()}
        return finish(conflict.code,conflict.clarification)
    if action=='cancel_reservation':
        args={'action':action,'reservation_ref':str(target[0])};temporal=None
    else:
        general=action=='update_reservation' and target[1] is None and not values.get('vehicle')
        if not general and len(selected)!=1:
            text=offer_vehicles(pending,selected,bool(re.search(r'[\u0590-\u05ff]',tools.message))) if selected else None
            return finish('AMBIGUOUS_VEHICLE' if selected else 'VEHICLE_UNAVAILABLE',text)
        if general and not cars: return finish('VEHICLE_UNAVAILABLE')
        vehicle=None if general else selected[0]
        args={'action':action}
        if vehicle:
            pending['vehicle_ref']=str(vehicle[0]);args['vehicle_ref']=str(vehicle[0])
            import hashlib
            pending['vehicle_evidence']={'ref':str(vehicle[0]),'label_hash':hashlib.sha256(vehicle[1].encode()).hexdigest()}
        if target: args['maintenance_ref' if 'maintenance' in action else 'reservation_ref']=str(target[0])
        temporal=pending.get('temporal')
        if action in ('complete_maintenance','delete_maintenance'): temporal=None
        else:
            if action.startswith('update_') and not any(k in values for k in ('date_expression','time_expression','description','vehicle')):
                return finish('MISSING_CHANGES')
            if target and not temporal:
                day=str(target[3])[:10]
                temporal={'date':day,'display_date':display_day(date.fromisoformat(day)),
                          'reference_at':tools.reference.isoformat(),'timezone':ZONE.key}
            if action=='update_reservation' and temporal and not values.get('time_expression'):
                # Date-only updates preserve actual stored clocks, not model guesses.
                day=date.fromisoformat(temporal['date']);a=datetime.fromisoformat(target[3]);b=datetime.fromisoformat(target[4])
                first=wall_instant(day,a.time());last=wall_instant(day+timedelta(days=(b.date()-a.date()).days),b.time())
                temporal.update(start=first.isoformat(),end=last.isoformat(),start_time=first.astimezone(ZONE).replace(tzinfo=None).isoformat(),end_time=last.astimezone(ZONE).replace(tzinfo=None).isoformat())
            try:
                evidence=tools.message
                if continuing and values.get('time_expression') and 'time_expression' not in fields:
                    evidence+='\n'+values['time_expression']
                temporal=resolve_business_time(evidence,tools.reference,
                    time_expression=values.get('time_expression'),retained=temporal,date_only='maintenance' in action,
                    retained_end_date=pending.get('end_date'))
            except TemporalClarification as error: return finish(error.code,error.clarification)
            pending['temporal']=temporal
            args['temporal_ref']=str(uuid4()) # internal only, not model coordinated
            if 'maintenance' in action:
                description=values.get('description') or (target[2] if target else None)
                if not description: return finish('MISSING_DESCRIPTION')
                args['description']=description
            else:
                check={'interval':{'start':temporal['start'],'end':temporal['end']}}
                if vehicle: check['vehicle_ref']=str(vehicle[0])
                if target: check['exclude_reservation_ref']=str(target[0])
                result=agent_reads.availability(conn,tools.user,check)
                if not result['complete']: raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
                if any(not item['reservation_available'] for item in result['items']):
                    hebrew=bool(re.search(r'[\u0590-\u05ff]',tools.message))
                    if general:
                        return finish('RESERVATION_CONFLICT','קיימת הזמנה חופפת להזמנה הכללית. איזה מועד אחר לבדוק?' if hebrew else 'Another reservation overlaps this general reservation. Which other time should I check?')
                    first=datetime.fromisoformat(temporal['start']);last=datetime.fromisoformat(temporal['end'])
                    day=first.astimezone(ZONE).date()
                    low=wall_instant(day,time());high=wall_instant(day+timedelta(days=1),time())
                    duration=last-first
                    wider=agent_reads.availability(conn,tools.user,{**check,'interval':{'start':low,'end':max(high,last)},'duration_minutes':int(duration.total_seconds()/60)})
                    alternatives=[]
                    for a,b in wider['items'][0]['free_intervals']:
                        a,b=datetime.fromisoformat(a),datetime.fromisoformat(b)
                        start=max(a,min(first,b-duration));end=start+duration
                        if start>=tools.reference and end<=b: alternatives.append((start,end))
                    alternatives.sort(key=lambda slot:abs((slot[0]-first).total_seconds()))
                    pending['alternatives']=[[a.isoformat(),b.isoformat()] for a,b in alternatives[:2]]
                    labels=[a.astimezone(ZONE).strftime('%H:%M')+'–'+b.astimezone(ZONE).strftime('%H:%M') for a,b in alternatives[:2]]
                    text='קיימת הזמנה חופפת בשעות המבוקשות.' if hebrew else 'The requested interval overlaps an existing reservation.'
                    if labels: text+=(' אפשר במקום זאת '+ ' או '.join(labels)+'. מה מתאים לך?') if hebrew else (' Available alternatives: '+' or '.join(labels)+'. Which works for you?')
                    else: text+=(' לא נמצאה חלופה באותו יום באורך המבוקש. איזה יום אחר לבדוק?' if hebrew else 'No same-day alternative of that duration was found. Which other day should I check?')
                    return finish('RESERVATION_CONFLICT',text)
    check_budget()
    proposal=prepare(conn,tools.user,tools.chat_id,args,temporal)
    check_budget()  # Exception rolls back the proposal and context together.
    decision('terminal','PROPOSAL_PERSISTED')
    context.pop('pending_business',None)
    if action in ('create_reservation','update_reservation'):
        context['reservation_evidence']=proposal['proposal_id']
    else:
        context.pop('reservation_evidence',None)
    tools._save(conn,context)
    tools.proposals=[proposal]
    return {**proposal,'workflow_terminal':True,'code':'PROPOSAL_PERSISTED'}
