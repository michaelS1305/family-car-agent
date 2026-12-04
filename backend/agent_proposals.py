"""Proposal preparation and execution. No model-callable approval function.

Callers own the outer transaction and use identity -> family -> request ->
proposal -> reservation -> target locking. Only a structured authenticated
Decision reaches execute; user/model text is never parsed as approval.
"""
import json
from datetime import datetime, timezone
from uuid import uuid4
from agent_contracts import ProposalArguments
from deletion_gate import require_user

class ProposalError(Exception):
    def __init__(self, code, status=409):
        self.code, self.status = code, status
        super().__init__(code)

def encoded(value):
    return json.dumps(value, ensure_ascii=False, default=str, separators=(',', ':'))

def scope(conn, user):
    from database import _lock_reservation_family
    require_user(conn, user.user_id)
    if user.family_id is None:
        raise ProposalError('FAMILY_REQUIRED', 403)
    _lock_reservation_family(conn, user.family_id, reservation_lock=False)
    if not conn.execute('SELECT 1 FROM users WHERE id=%s AND family_id=%s',
                        (user.user_id, user.family_id)).fetchone():
        raise ProposalError('CONTEXT_CHANGED', 403)

def snapshot(conn, user, action, args):
    """Lock/revalidate exact targets. Snapshot includes the state, not timestamps alone."""
    result = {}
    if 'reservation_ref' in args:
        row = conn.execute('''SELECT r.reservation_ref,r.start_time,r.end_time,r.status,v.vehicle_ref,v.display_name
            FROM reservations r JOIN users u ON u.id=r.user_id LEFT JOIN vehicles v ON v.id=r.vehicle_id
            WHERE r.reservation_ref=%s AND r.user_id=%s AND u.family_id=%s FOR UPDATE OF r''',
            (args['reservation_ref'], user.user_id, user.family_id)).fetchone()
        if not row or row[3] != 'active':
            raise ProposalError('TARGET_UNAVAILABLE', 404)
        result['reservation'] = list(row)
    if 'maintenance_ref' in args:
        row = conn.execute('''SELECT m.maintenance_ref,m.description,m.scheduled_date,m.completed
            FROM vehicle_maintenance m JOIN vehicles v ON v.id=m.vehicle_id
            WHERE m.maintenance_ref=%s AND v.vehicle_ref=%s AND v.family_id=%s
            AND v.retired_at IS NULL FOR UPDATE OF m''',
            (args['maintenance_ref'], args.get('vehicle_ref'), user.family_id)).fetchone()
        if not row:
            raise ProposalError('TARGET_UNAVAILABLE', 404)
        result['maintenance'] = list(row)
    if 'maintenance' in action:
        row = conn.execute('SELECT created_by_user_id FROM families WHERE id=%s', (user.family_id,)).fetchone()
        if not row or row[0] != user.user_id:
            raise ProposalError('MAINTENANCE_FORBIDDEN', 403)
    if args.get('vehicle_ref'):
        row = conn.execute('''SELECT vehicle_ref,display_name FROM vehicles WHERE vehicle_ref=%s
            AND family_id=%s AND retired_at IS NULL FOR UPDATE''',
            (args['vehicle_ref'], user.family_id)).fetchone()
        if not row:
            raise ProposalError('VEHICLE_UNAVAILABLE', 404)
        result['vehicle'] = list(row)
    return json.loads(encoded(result))

def prepare(conn, user, request_id, arguments, temporal):
    args = ProposalArguments.model_validate(arguments)
    values = args.model_dump(mode='json', exclude_none=True)
    action = values.pop('action')
    values.pop('temporal_ref', None)
    # Caller resolves a server-held temporal reference, never model ISO strings.
    if args.temporal_ref:
        if temporal is None: raise ProposalError('TEMPORAL_REFERENCE_UNAVAILABLE')
        if 'reservation' in action:
            if not all(k in temporal for k in ('start_time','end_time')):
                raise ProposalError('TIME_RANGE_REQUIRED')
            values.update(start_time=temporal['start_time'], end_time=temporal['end_time'])
        else:
            if not temporal.get('date'): raise ProposalError('CALENDAR_DATE_REQUIRED')
            values['scheduled_date'] = temporal['date']
    if action == 'create_reservation' and not values.get('vehicle_ref'):
        vehicles = conn.execute('SELECT vehicle_ref FROM vehicles WHERE family_id=%s AND retired_at IS NULL ORDER BY id',
                                (user.family_id,)).fetchall()
        if len(vehicles) != 1: raise ProposalError('VEHICLE_SELECTION_REQUIRED')
        values['vehicle_ref'] = str(vehicles[0][0])
    previous = conn.execute('SELECT proposal_id FROM chat_action_proposals WHERE origin_request_id=%s', (request_id,)).fetchone()
    if previous:
        return get(conn, user, previous[0])
    target = snapshot(conn, user, action, values)
    if 'reservation' in action and action != 'cancel_reservation':
        from reservation_rules import validate_create, validate_update, local_now
        if action == 'create_reservation': validate_create(values['start_time'],values['end_time'],local_now())
        else:
            old = target['reservation']
            validate_update(values['start_time'],values['end_time'],old[1],old[2],local_now())
    conn.execute('''UPDATE chat_action_proposals SET status=CASE WHEN expires_at<=clock_timestamp() THEN 'expired' ELSE 'superseded' END,terminal_at=clock_timestamp()
        WHERE user_id=%s AND family_id=%s AND status='pending' ''', (user.user_id,user.family_id))
    revision = conn.execute('''INSERT INTO chat_context(user_id,family_id,revision) VALUES(%s,%s,1)
        ON CONFLICT(user_id,family_id) DO UPDATE SET revision=chat_context.revision+1,
        updated_at=clock_timestamp() RETURNING revision''', (user.user_id,user.family_id)).fetchone()[0]
    now = conn.execute('SELECT clock_timestamp()').fetchone()[0]
    presentation = {'action':action, 'details':values, 'previous':target,
                    'timezone':'Asia/Jerusalem', 'temporal':temporal}
    presentation.update(presentation_text(action, values, target, temporal))
    proposal = conn.execute('''INSERT INTO chat_action_proposals
        (user_id,family_id,origin_request_id,revision,action_type,arguments,target_snapshot,presentation,
         reference_at,created_at,expires_at) VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s+interval '10 minutes')
         RETURNING proposal_id''', (user.user_id,user.family_id,request_id,revision,action,encoded(values),
            encoded(target),encoded(presentation),temporal['reference_at'] if temporal else now,now,now)).fetchone()[0]
    return get(conn,user,proposal)

def get(conn,user,proposal):
    row = conn.execute('''SELECT proposal_id,revision,status,presentation,expires_at,
        clock_timestamp()>=expires_at,
        (SELECT request_id FROM chat_requests WHERE id=origin_request_id),created_at FROM chat_action_proposals
        WHERE proposal_id=%s AND user_id=%s AND family_id=%s''',
        (proposal,user.user_id,user.family_id)).fetchone()
    if not row: raise ProposalError('PROPOSAL_UNAVAILABLE',404)
    presentation=dict(row[3])
    # Re-render from stored immutable evidence, including proposals made by older
    # clients. This does not change the proposal payload, revision or execution.
    presentation.update(presentation_text(presentation['action'],presentation['details'],
                                          presentation['previous'],presentation.get('temporal')))
    return {'proposal_id':str(row[0]),'revision':row[1],
            'state':'expired' if row[2]=='pending' and row[5] else row[2],
            'presentation':presentation, 'expires_at':row[4].isoformat(),
            'origin_request_id':str(row[6]),'created_at':row[7].isoformat()}

def execute(conn,user,decision,chat_id,lease_token):
    from chat_service import _check_attempt_on_connection
    from database import (_create_reservation_on_connection, _update_reservation_on_connection,
                          _cancel_reservation_on_connection, RESERVATION_LOCK_NAMESPACE)
    import vehicle_maintenance as maintenance
    row = conn.execute('''SELECT revision,status,action_type,arguments,target_snapshot,
        expires_at<=clock_timestamp() FROM chat_action_proposals WHERE proposal_id=%s
        AND user_id=%s AND family_id=%s FOR UPDATE''',
        (decision.proposal_id,user.user_id,user.family_id)).fetchone()
    if not row: raise ProposalError('PROPOSAL_UNAVAILABLE',404)
    revision,state,action,args,expected,expired = row
    if revision != decision.revision: raise ProposalError('STALE_PROPOSAL')
    old = conn.execute("SELECT result FROM chat_tool_actions WHERE proposal_id=%s AND status='completed'",
                       (decision.proposal_id,)).fetchone()
    if old:
        if decision.decision != 'approve': raise ProposalError('ALREADY_EXECUTED')
        return old[0]
    if state != 'pending': raise ProposalError('PROPOSAL_NOT_PENDING')
    if expired:
        conn.execute("UPDATE chat_action_proposals SET status='expired',terminal_at=clock_timestamp() WHERE proposal_id=%s",(decision.proposal_id,))
        return {'success':False,'code':'PROPOSAL_EXPIRED'}
    if decision.decision == 'cancel':
        conn.execute("UPDATE chat_action_proposals SET status='cancelled',terminal_at=clock_timestamp() WHERE proposal_id=%s",(decision.proposal_id,))
        return {'success':True,'code':'PROPOSAL_CANCELLED'}
    conn.execute('SELECT pg_advisory_xact_lock(%s,%s)',(RESERVATION_LOCK_NAMESPACE,user.family_id))
    _check_attempt_on_connection(conn,chat_id,lease_token)
    try:
        actual = snapshot(conn,user,action,args)
        if actual != expected: raise ProposalError('TARGET_CHANGED')
    except ProposalError as error:
        conn.execute("UPDATE chat_action_proposals SET status='failed',terminal_at=clock_timestamp() WHERE proposal_id=%s",(decision.proposal_id,))
        return {'success':False,'code':error.code}
    if action == 'create_reservation':
        result = _create_reservation_on_connection(conn,user.user_id,args['start_time'],args['end_time'],
                    expected_family_id=user.family_id,vehicle_ref=args['vehicle_ref'])
    elif action == 'update_reservation':
        selection = {'vehicle_ref':args['vehicle_ref']} if 'vehicle_ref' in args else {}
        result = _update_reservation_on_connection(conn,None,user.user_id,user.family_id,
                    args['start_time'],args['end_time'],reservation_ref=args['reservation_ref'],**selection)
    elif action == 'cancel_reservation':
        result = _cancel_reservation_on_connection(conn,None,user.user_id,user.family_id,reservation_ref=args['reservation_ref'])
    else:
        call = {'create_maintenance':maintenance.create_item,'update_maintenance':maintenance.update_item,
                'complete_maintenance':maintenance.complete_item,'delete_maintenance':maintenance.delete_item}[action]
        params = [conn,user,args['vehicle_ref']]
        if action != 'create_maintenance': params.append(args['maintenance_ref'])
        if action in ('create_maintenance','update_maintenance'):
            params.append({'description':args['description'],'scheduled_date':args['scheduled_date']})
        item = call(*params)
        result = {'success':True,'code':action.upper()+'_COMPLETED',
                  'record':item.model_dump(mode='json') if item else None}
    conn.execute('''INSERT INTO chat_tool_actions(chat_request_id,action_type,arguments,status,result,
        lease_token_at_execution,completed_at,proposal_id) VALUES(%s,%s,%s::jsonb,'completed',%s::jsonb,%s,clock_timestamp(),%s)''',
        (chat_id,action,encoded(args),encoded(result),lease_token,decision.proposal_id))
    conn.execute('''UPDATE chat_action_proposals SET status=%s,terminal_at=clock_timestamp() WHERE proposal_id=%s''',
                 ('completed' if result.get('success') else 'failed',decision.proposal_id))
    _check_attempt_on_connection(conn,chat_id,lease_token)
    return result


def presentation_text(action,args,target,temporal):
    from datetime import date
    from agent_time import display_day
    titles={'create_reservation':'יצירת הזמנה','update_reservation':'עדכון הזמנה','cancel_reservation':'ביטול הזמנה',
            'create_maintenance':'הוספת טיפול','update_maintenance':'עדכון טיפול',
            'complete_maintenance':'סימון טיפול כהושלם','delete_maintenance':'מחיקת טיפול'}
    def interval(first,last):
        if first.date()==last.date():
            return [display_day(first.date()),first.strftime('%H:%M')+'–'+last.strftime('%H:%M')]
        return [display_day(first.date())+' '+first.strftime('%H:%M')+' — '+display_day(last.date())+' '+last.strftime('%H:%M')]
    vehicle=target.get('vehicle')
    old=target.get('reservation')
    lines=['רכב: '+(vehicle[1] if vehicle else old[5] if old and old[5] else 'הזמנה כללית')]
    if old:
        previous_start=datetime.fromisoformat(old[1]);previous_end=datetime.fromisoformat(old[2])
        if action=='update_reservation': lines.append('הזמנה קיימת:')
        lines.extend(interval(previous_start,previous_end))
    if 'start_time' in args:
        start=datetime.fromisoformat(args['start_time']);end=datetime.fromisoformat(args['end_time'])
        if old: lines.append('מועד חדש:')
        lines.extend(interval(start,end))
    if 'scheduled_date' in args:
        day=date.fromisoformat(args['scheduled_date'])
        lines.append(display_day(day))
    if args.get('description'): lines.append(args['description'])
    elif target.get('maintenance'):
        old=target['maintenance']; day=date.fromisoformat(str(old[2])); lines.extend([old[1],display_day(day)])
    completed={'create_reservation':'ההזמנה נוצרה בהצלחה','update_reservation':'ההזמנה עודכנה בהצלחה',
               'cancel_reservation':'ההזמנה בוטלה בהצלחה','create_maintenance':'הטיפול נוסף בהצלחה',
               'update_maintenance':'הטיפול עודכן בהצלחה','complete_maintenance':'הטיפול סומן כהושלם',
               'delete_maintenance':'הטיפול נמחק בהצלחה'}
    return {'title':titles[action],'lines':lines,'completion_text':completed[action]}


def expire_pending(conn,user,limit=50):
    # Lock only expired proposal rows; never delete durable action results.
    return conn.execute("""UPDATE chat_action_proposals SET status='expired',terminal_at=clock_timestamp()
        WHERE proposal_id IN (SELECT proposal_id FROM chat_action_proposals WHERE status='pending' AND user_id=%s AND family_id=%s
        AND expires_at<=clock_timestamp() ORDER BY expires_at LIMIT %s FOR UPDATE SKIP LOCKED)
        RETURNING proposal_id""",(user.user_id,user.family_id,min(50,max(1,limit)))).fetchall()
