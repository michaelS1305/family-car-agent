"""Business preparation only. The model supplies source text, never identities.

Runs inside AgentTools' existing identity/family/request/context transaction.
The existing proposal service exclusively owns persistence and execution.
"""
import re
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
    result=[]
    descriptions={'vehicle':'Vehicle name. Omit to let Backend resolve it.',
        'target':'Existing item title or vehicle name.', 'target_date_expression':'Optional date identifying the EXISTING item, not a new date.',
        'description':'New maintenance title.', 'date_expression':'Requested date.',
        'time_expression':'Complete time range or start plus duration, including AM/PM words.',
        'end_date_expression':'Explicit end date for an overnight reservation.'}
    for name,action in NAMES.items():
        props={field:{'type':'string','maxLength':500,'description':
            descriptions[field]}
            for field in FIELDS[action]}
        props['continue_pending']={'type':'boolean','description':
            'True only for a direct continuation of the SAME pending action. False for a new request/topic.'}
        result.append({'name':name,'description':
            'Prepare '+action.replace('_',' ')+'. Never executes. Prefer original source expressions. Backend verifies any normalized equivalent against source evidence. '
            'Omit unknown/unchanged fields. Backend resolves entities and dates; no prerequisite tools.',
            'parameters_json_schema':{'type':'object','properties':props,'additionalProperties':False}})
    return result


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
    from agent_diagnostics import decision
    from agent_time import validate_operation_calendar
    from agent_calendar import TEMPORAL_FIELDS, state, reference, choice
    # Calendar failure is retained as non-executable, independently grounded
    # evidence. The normal permission/entity path still runs before saving it.
    conflict=None
    try:
        validate_operation_calendar(tools.message,tools.reference,action)
    except TemporalClarification as error:
        conflict=error
    saved=context.get('pending_business',{})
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
    if conflict: pending['calendar_conflict']=state(tools,action,conflict)
    # Retain validated source fields, not model history or arbitrary prose.
    pending['fields']={**pending.get('fields',{}),**fields}
    pending['evidence']={**pending.get('evidence',{}),**evidence}
    values=pending['fields']
    for key in FIELDS[action]:
        if arguments.get(key) is not None and key not in fields:
            values.pop(key,None);pending['evidence'].pop(key,None)
            for derived in {'date_expression':('temporal',), 'end_date_expression':('end_date',),
                            'vehicle':('vehicle_ref',), 'target':('target_ref','target_snapshot'),
                            'target_date_expression':('target_date','target_ref','target_snapshot')}.get(key,()):
                pending.pop(derived,None)

    def finish(code,text=None):
        if conflict and code!='PERMISSION_DENIED':
            code,text=conflict.code,conflict.clarification
        if code=='TEMPORAL_CLARIFICATION_REQUIRED':
            code='MISSING_DATE' if 'maintenance' in action or not pending.get('temporal') else 'INVALID_TIME_RANGE'
        pending['missing']=code
        missing={'MISSING_DATE':'date_expression','MISSING_TIME_RANGE':'time_expression','MISSING_DESCRIPTION':'description'}.get(code)
        if missing:
            from agent_diagnostics import validation
            validation('shape',missing,'string',arguments.get(missing),'missing',present=missing in arguments)
        decision('terminal',code)
        if values or pending.get('temporal'):
            context['pending_business']=pending
        else:
            context.pop('pending_business',None)
        tools._save(conn,context)
        return {'workflow_terminal':True,'success':False,'clarification_required':True,
                'code':code,'clarification':text or question(code,tools.message)}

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
    if invalid:
        return finish('INVALID_MODEL_ARGUMENTS')
    if action=='cancel_reservation' and not values.get('target'):
        from agent_evidence import reservation_selector
        selector,_=reservation_selector(tools.message,tools.reference)
        if selector: values['target']=selector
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
    if pending.get('vehicle_ref') and 'vehicle' not in fields:
        selected=[row for row in selected if str(row[0])==pending['vehicle_ref']]
    if action=='update_reservation' and fields.get('time_expression') and fields.get('date_expression') and not values.get('target_date_expression'):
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
        if pending.get('target_ref') and not any(k in fields for k in ('target','target_date_expression')):
            targets=[row for row in targets if str(row[0])==pending['target_ref']]
        elif values.get('target'):
            car_names={row[0]:row[1] for row in cars}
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
        if len(targets)!=1: return finish('AMBIGUOUS_TARGET' if targets else 'TARGET_UNAVAILABLE')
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
        if not general and len(selected)!=1: return finish('AMBIGUOUS_VEHICLE' if selected else 'VEHICLE_UNAVAILABLE')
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
    proposal=prepare(conn,tools.user,tools.chat_id,args,temporal)
    decision('terminal','PROPOSAL_PERSISTED')
    context.pop('pending_business',None)
    if action in ('create_reservation','update_reservation'):
        context['reservation_evidence']=proposal['proposal_id']
    else:
        context.pop('reservation_evidence',None)
    tools._save(conn,context)
    tools.proposals=[proposal]
    return {**proposal,'workflow_terminal':True,'code':'PROPOSAL_PERSISTED'}
