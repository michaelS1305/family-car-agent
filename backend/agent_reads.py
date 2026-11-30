"""Bounded agent-safe projections. Call inside an authenticated family scope.

No result containing a page is an availability/aggregate authority. Those
operations inspect the complete authorized range before claiming completeness.
"""
from datetime import datetime, timedelta, timezone
from agent_contracts import ReservationQuery, MaintenanceQuery, HistoryQuery, AnalyticsQuery, AvailabilityQuery
from agent_analytics import summarize, validate_horizon, free_slots, ProcessingBudget, AnalyticsLimit
from agent_time import ZONE
from agent_proposals import ProposalError


def page(rows,limit,keys,reference):
    items = [dict(zip(keys,row)) for row in rows[:limit]]
    return {'items':items,'has_more':len(rows)>limit,
            'next_cursor':str(items[-1][reference]) if len(rows)>limit else None}


def family(conn,user,include_address=False):
    row = conn.execute('SELECT name,home_address,created_by_user_id FROM families WHERE id=%s',(user.family_id,)).fetchone()
    if not row: raise ProposalError('FAMILY_UNAVAILABLE',403)
    members = conn.execute('SELECT member_public_id,name,family_role,id FROM users WHERE family_id=%s ORDER BY id',(user.family_id,)).fetchall()
    return {'name':row[0], **({'home_address':row[1]} if include_address else {}), 'members':[
        {'member_ref':str(ref),'name':name,'role':{'parent':'הורה','child':'ילד'}.get(role,'לא הוגדר'),'is_current_user':uid==user.user_id,
         'permissions': ['צפייה ברכבי המשפחה ובהזמנות','יצירה, שינוי וביטול של הזמנות אישיות'] +
                        (['ניהול טיפולים','ניהול רכבים במסכי האפליקציה'] if uid==row[2] else [])} for ref,name,role,uid in members],
            'agent_actions':['יצירת הזמנה','שינוי הזמנה אישית','ביטול הזמנה אישית',
                             'הוספת טיפול','עדכון טיפול','סימון טיפול כהושלם','מחיקת טיפול'],
            'agent_policy':'פעולות מחייבות כרטיס אישור והרשאה מתאימה. ניהול משפחה, רכבים וחיבורים נעשה במסכי האפליקציה, לא דרך הסוכן.'}


def vehicles(conn,user,vehicle_ref=None):
    return {'items':[dict(zip(('vehicle_ref','display_name','category','manufacturer','model','license_plate','current_driver','status'),row))
        for row in conn.execute('''SELECT v.vehicle_ref,v.display_name,v.category,m.name_he,v.model,v.license_plate,u.name,
            CASE WHEN s.id IS NULL THEN 'available' ELSE 'in_use' END
            FROM vehicles v LEFT JOIN vehicle_manufacturers m ON m.id=v.manufacturer_id
            LEFT JOIN vehicle_driver_sessions s ON s.vehicle_id=v.id AND s.ended_at IS NULL
            LEFT JOIN users u ON u.id=s.user_id WHERE v.family_id=%s AND v.retired_at IS NULL
            AND (%s::uuid IS NULL OR v.vehicle_ref=%s) ORDER BY v.id''',
            (user.family_id,vehicle_ref,vehicle_ref)).fetchall()]}


def reservations(conn,user,arguments):
    q=ReservationQuery.model_validate(arguments)
    conditions=['u.family_id=%s']; params=[user.family_id]
    for value,clause in ((q.vehicle_ref,'v.vehicle_ref=%s'),(q.member_ref,'u.member_public_id=%s')):
        if value is not None: conditions.append(clause); params.append(value)
    if q.status!='all': conditions.append('r.status=%s');params.append(q.status)
    if q.period=='range':
        conditions.append('r.start_time::timestamp < %s AND r.end_time::timestamp > %s')
        params.extend([q.interval.end.astimezone(ZONE).replace(tzinfo=None),q.interval.start.astimezone(ZONE).replace(tzinfo=None)])
    else:
        conditions.append("r.end_time::timestamp " + ('>' if q.period=='upcoming' else '<=')+" (clock_timestamp() AT TIME ZONE 'Asia/Jerusalem')")
    if q.cursor:
        anchor=conn.execute('''SELECT r.start_time,r.id FROM reservations r JOIN users u ON u.id=r.user_id
            WHERE r.reservation_ref=%s AND u.family_id=%s''',(q.cursor,user.family_id)).fetchone()
        if not anchor: raise ProposalError('CURSOR_UNAVAILABLE',422)
        conditions.append('(r.start_time,r.id)>(%s,%s)');params.extend(anchor)
    params.append(q.limit+1)
    rows=conn.execute('''SELECT r.reservation_ref,v.vehicle_ref,v.display_name,u.member_public_id,u.name,
        r.start_time,r.end_time,r.status,r.user_id=%s FROM reservations r JOIN users u ON u.id=r.user_id
        LEFT JOIN vehicles v ON v.id=r.vehicle_id WHERE '''+' AND '.join(conditions)+
        ' ORDER BY r.start_time,r.id LIMIT %s',[user.user_id]+params).fetchall()
    return page(rows,q.limit,('reservation_ref','vehicle_ref','vehicle','member_ref','member','start_time','end_time','status','is_mine'),'reservation_ref')


def maintenance(conn,user,arguments):
    q=MaintenanceQuery.model_validate(arguments)
    clauses=['v.family_id=%s','v.vehicle_ref=%s'];params=[user.family_id,q.vehicle_ref]
    if q.status=='completed': clauses.append('m.completed')
    elif q.status in ('upcoming','overdue'):
        clauses.append("NOT m.completed AND m.scheduled_date "+('>=' if q.status=='upcoming' else '<')+" (clock_timestamp() AT TIME ZONE 'Asia/Jerusalem')::date")
    for value,clause in ((q.from_date,'m.scheduled_date>=%s'),(q.to_date,'m.scheduled_date<=%s')):
        if value: clauses.append(clause);params.append(value)
    if q.cursor:
        anchor=conn.execute('''SELECT m.scheduled_date,m.id FROM vehicle_maintenance m JOIN vehicles v ON v.id=m.vehicle_id
            WHERE m.maintenance_ref=%s AND v.family_id=%s AND v.vehicle_ref=%s''',(q.cursor,user.family_id,q.vehicle_ref)).fetchone()
        if not anchor: raise ProposalError('CURSOR_UNAVAILABLE',422)
        clauses.append('(m.scheduled_date,m.id)>(%s,%s)');params.extend(anchor)
    rows=conn.execute('''SELECT m.maintenance_ref,m.description,m.scheduled_date,m.completed
        FROM vehicle_maintenance m JOIN vehicles v ON v.id=m.vehicle_id WHERE '''+' AND '.join(clauses)+
        ' ORDER BY m.scheduled_date,m.id LIMIT %s',params+[q.limit+1]).fetchall()
    result=page(rows,q.limit,('maintenance_ref','description','scheduled_date','completed'),'maintenance_ref')
    result['limitations']=['actual_completion_date_not_recorded','deleted_records_unavailable']
    from native_push_reminders import enabled as reminders_enabled
    result['reminder_policy']={'enabled':reminders_enabled(),'scheduled_local_time':'09:00 on the day before scheduled_date','timezone':'Asia/Jerusalem','recipient':'family_creator','requires_active_installation':True,'delivery_not_guaranteed':True,'configuration_unchanged':True}
    return result


def usage(conn,user,arguments,aggregate=False):
    budget = ProcessingBudget() if aggregate else None
    q=(AnalyticsQuery if aggregate else HistoryQuery).model_validate(arguments)
    start,end=q.interval.start,q.interval.end
    if aggregate: validate_horizon(start,end)
    clauses=['s.family_id=%s','s.started_at<%s','(s.ended_at IS NULL OR s.ended_at>%s)']
    params=[user.family_id,end,start]
    # A zero-duration completed session still counts when it started in range.
    clauses[2]='(s.ended_at IS NULL OR s.ended_at>%s OR s.started_at>=%s)';params.append(start)
    for value,clause in ((q.vehicle_ref,'v.vehicle_ref=%s'),(q.member_ref,'u.member_public_id=%s')):
        if value: clauses.append(clause);params.append(value)
    if not aggregate and q.cursor:
        anchor=conn.execute('SELECT started_at,id FROM vehicle_driver_sessions WHERE family_id=%s AND session_ref=%s',
                            (user.family_id,q.cursor)).fetchone()
        if not anchor: raise ProposalError('CURSOR_UNAVAILABLE',422)
        clauses.append('(s.started_at,s.id)<(%s,%s)');params.extend(anchor)
    sql='''SELECT s.session_ref,v.vehicle_ref,v.display_name,u.member_public_id,u.name,
        s.started_at,s.ended_at,s.end_reason,s.start_event_id,s.end_event_id
        FROM vehicle_driver_sessions s JOIN vehicles v ON v.id=s.vehicle_id JOIN users u ON u.id=s.user_id
        WHERE '''+' AND '.join(clauses)+' ORDER BY s.started_at DESC,s.id DESC'
    keys=('session_ref','vehicle_ref','vehicle_name','member_ref','member_name','started_at','ended_at','end_reason','take_event_id','return_event_id')
    if not aggregate:
        return page(conn.execute(sql+' LIMIT %s',params+[q.limit+1]).fetchall(),q.limit,keys,'session_ref')
    as_of=conn.execute('SELECT transaction_timestamp()').fetchone()[0]
    # Server cursor streams all matching sessions; aggregate never sees a page-only sample.
    with conn.cursor(name='agent_analytics') as cursor:
        cursor.execute(sql,params)
        return summarize((dict(zip(keys,row)) for row in cursor),start,end,as_of,q.group_by,q.bucket,budget=budget)


def availability(conn,user,arguments):
    budget = ProcessingBudget()
    q=AvailabilityQuery.model_validate(arguments)
    start,end=q.interval.start,q.interval.end
    validate_horizon(start,end,days=30)
    cars=conn.execute('''SELECT id,vehicle_ref,display_name FROM vehicles WHERE family_id=%s AND retired_at IS NULL
        AND (%s::uuid IS NULL OR vehicle_ref=%s) ORDER BY id LIMIT 501''',(user.family_id,q.vehicle_ref,q.vehicle_ref)).fetchall()
    budget.check()
    if len(cars)>500: raise AnalyticsLimit()
    local_start=start.astimezone(ZONE).replace(tzinfo=None);local_end=end.astimezone(ZONE).replace(tzinfo=None)
    excluded=None
    if q.exclude_reservation_ref:
        row=conn.execute('''SELECT r.id FROM reservations r JOIN users u ON u.id=r.user_id
            WHERE r.reservation_ref=%s AND r.user_id=%s AND u.family_id=%s AND r.status='active' ''',
            (q.exclude_reservation_ref,user.user_id,user.family_id)).fetchone()
        if not row: raise ProposalError('TARGET_UNAVAILABLE',404)
        excluded=row[0]
    rows=conn.execute('''SELECT r.vehicle_id,r.start_time,r.end_time FROM reservations r JOIN users u ON u.id=r.user_id
        WHERE u.family_id=%s AND r.status='active' AND r.start_time::timestamp<%s AND r.end_time::timestamp>%s
        AND (%s::bigint IS NULL OR r.id<>%s) LIMIT 50001''',
        (user.family_id,local_end,local_start,excluded,excluded)).fetchall()
    from agent_time import wall_instant
    occupied=[]
    if len(rows)>50000: raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
    for vehicle,a,b in rows:
        budget.check()
        a,b=datetime.fromisoformat(a),datetime.fromisoformat(b)
        # Historical naive DST ambiguity cannot be silently treated as complete.
        occupied.append((vehicle,wall_instant(a.date(),a.time()),wall_instant(b.date(),b.time())))
    items=[]
    for identity,ref,name in cars:
        budget.check()
        intervals=[]
        for vehicle,a,b in occupied:
            budget.check()
            if vehicle is None or vehicle==identity: intervals.append((a,b))
        slots=free_slots(start,end,intervals,timedelta(minutes=q.duration_minutes),budget=budget) if q.duration_minutes else []
        suggested=[]
        for a,b in slots[:50]:
            budget.check()
            duration=timedelta(minutes=q.duration_minutes)
            suggested.append((a,a+duration))
            if b-duration>a: suggested.append((b-duration,b))
        items.append({'vehicle_ref':str(ref),'name':name,'reservation_available':not intervals,
                      'free_intervals':[(a.isoformat(),b.isoformat()) for a,b in slots[:50]],
                      'suggested_intervals':[(a.isoformat(),b.isoformat()) for a,b in suggested[:50]],
                      'alternatives_has_more':len(slots)>50})
    result = {'items':items,'complete':True,'scope':'scheduled_reservations_only',
            'start':start.isoformat(),'end':end.isoformat(),'does_not_predict_physical_return':True}
    budget.check()
    return result


def latest_usage(conn,user,vehicle_ref=None):
    row=conn.execute("""SELECT s.session_ref,v.vehicle_ref,v.display_name,u.member_public_id,u.name,
        s.started_at,s.ended_at,s.end_reason,s.start_event_id,s.end_event_id
        FROM vehicle_driver_sessions s JOIN vehicles v ON v.id=s.vehicle_id LEFT JOIN users u ON u.id=s.user_id
        WHERE s.family_id=%s AND (%s::uuid IS NULL OR v.vehicle_ref=%s)
        ORDER BY s.started_at DESC,s.id DESC LIMIT 1""",(user.family_id,vehicle_ref,vehicle_ref)).fetchone()
    keys=('session_ref','vehicle_ref','vehicle_name','member_ref','member_name','started_at','ended_at','end_reason','take_event_id','return_event_id')
    return {'item':dict(zip(keys,row)) if row else None,'scope':'retained_recorded_sessions_only'}
