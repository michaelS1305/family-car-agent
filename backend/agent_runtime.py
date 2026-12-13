"""One interpretation, one scoped transaction, one durable task. No language parser."""
from datetime import datetime,date,time,timedelta,timezone
from uuid import uuid4
from pydantic import ValidationError
from reservation_rules import ReservationValidationError
from agent_inputs import MODELS
from agent_contracts import ACTIONS
from agent_proposals import scope,prepare,ProposalError,encoded
from agent_time import ZONE,resolve_date,wall_instant,parse_clock,TemporalClarification,display_day
import agent_reads
from agent_response import choice_label, choice_question, vehicle_choice_text
from license_plates import display as display_plate
SUPPORT='אפשר למצוא מדריכים ועזרה במרכז התמיכה: https://familycaragent.com/support'
MUTATIONS=frozenset(ACTIONS)
EXISTING=MUTATIONS-{'create_reservation','create_maintenance'}
VERSION=3
class AgentTools:
    def __init__(self,pool,user,chat_id,lease_token,message):
        self.pool,self.user,self.chat_id,self.lease_token,self.message=pool,user,chat_id,lease_token,message
        self.proposals=[];self.outcomes=[]
        with pool.connection() as conn:
            scope(conn,user)
            conn.execute('INSERT INTO chat_context(user_id,family_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(user.user_id,user.family_id))
            self.reference,self.request_id,self.revision,self.context=conn.execute('''
                SELECT r.created_at,r.request_id,c.revision,c.context
                FROM chat_requests r JOIN chat_context c
                  ON (c.user_id,c.family_id)=(r.user_id,r.family_id)
                WHERE r.id=%s AND r.user_id=%s AND r.family_id=%s
            ''',(chat_id,user.user_id,user.family_id)).fetchone()
    def prompt_context(self):
        with self.pool.connection() as conn:
            scope(conn,self.user)
            # Keep this scope check after lease renewal and Safe Retry validation.
            # Bound each list independently, including its overflow sentinel.
            rows=conn.execute('''
                (SELECT false AS member,vehicle_ref,display_name,id FROM vehicles
                 WHERE family_id=%s AND retired_at IS NULL ORDER BY id LIMIT 65)
                UNION ALL
                (SELECT true,member_public_id,name,id FROM users
                 WHERE family_id=%s ORDER BY id LIMIT 65)
                ORDER BY member,id
            ''',(self.user.family_id,self.user.family_id)).fetchall()
        cars=[(ref,name) for member,ref,name,_ in rows if not member]
        members=[(ref,name,uid) for member,ref,name,uid in rows if member]
        if len(cars)>64 or len(members)>64:raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
        local=self.reference.astimezone(ZONE);task=self._task(self.context)
        public_task={k:v for k,v in task.items() if k in ('action','fields')} if task else None
        if task and task.get('read'):public_task['read_state']={'action':task['read']['action'],'has_more':True}
        if task and task.get('candidates'):public_task['candidates']=[{'handle':x['handle'],'label':x['label']} for x in task['candidates']]
        if task and task.get('vehicle_choice'):public_task['vehicle_choice']=task['vehicle_choice']
        return {'local_date':local.date().isoformat(),'local_time':local.strftime('%H:%M'),'weekday':local.weekday(),'weekday_name':display_day(local.date()),'timezone':'Asia/Jerusalem',
                'vehicles':[{'handle':str(ref),'name':name} for ref,name in cars],
                'members':[{'handle':'self' if uid==self.user.user_id else str(ref),'name':name} for ref,name,uid in members],
                'task':public_task}
    def _task(self,context):
        task=context.get('task') if context.get('version')==VERSION else None
        if not task or task.get('owner')!=self.user.user_id or task.get('family')!=self.user.family_id:return None
        return task
    def _save(self,conn,task):
        from agent_diagnostics import event
        self.context={'version':VERSION,'task':task}
        self.revision=conn.execute('UPDATE chat_context SET context=%s::jsonb,revision=revision+1,updated_at=clock_timestamp() WHERE user_id=%s AND family_id=%s RETURNING revision',(encoded(self.context),self.user.user_id,self.user.family_id)).fetchone()[0]
        event('context','saved',request_id=self.request_id,count=self.revision,tool=task.get('action') if task else None)
        if task and task.get('candidates'):
            event('candidates','offered',request_id=self.request_id,count=len(task['candidates']))
    def _new_task(self,name,fields):
        return {'action':name,'fields':fields,'owner':self.user.user_id,'family':self.user.family_id}
    def dispatch(self,name,arguments):
        from chat_service import _check_attempt_on_connection
        from agent_diagnostics import emit,category,failure_reason,event
        if name not in MODELS:return {'text':'הפעולה אינה נתמכת.','code':'INVALID_ACTION'}
        try:q=MODELS[name].model_validate(arguments)
        except ValidationError as error:
            event('schema','failed',request_id=self.request_id,count=len(error.errors()))
            # Reject the complete payload before any context write; never salvage raw fields.
            if any(e['loc'] and e['loc'][0] in ('date','end_date','target_date','from_date','to_date') for e in error.errors()):
                return {'text':'התאריך אינו תקין או אינו חד־משמעי. ציינו תאריך מלא או הבהירו את תאריך הייחוס.','code':'INVALID_CALENDAR_INPUT'}
            return {'text':'חסר מידע תקין לבקשה. נא לפרט את הפעולה המבוקשת.','code':'INVALID_MODEL_ARGUMENTS'}
        try:
            with self.pool.connection() as conn:
                conn.execute("SET LOCAL statement_timeout='5s'");scope(conn,self.user)
                _check_attempt_on_connection(conn,self.chat_id,self.lease_token)
                revision,context=conn.execute('SELECT revision,context FROM chat_context WHERE user_id=%s AND family_id=%s FOR UPDATE',(self.user.user_id,self.user.family_id)).fetchone()
                if revision!=self.revision:raise ProposalError('CONVERSATION_CONTEXT_CHANGED')
                old=self._task(context) if q.context=='continue' else None
                fields=q.model_dump(mode='json',exclude_unset=True,exclude={'context','question'})
                if name=='clarify':
                    self._save(conn,old);return {'code':'CLARIFICATION','text':q.question or 'מה תרצו לבדוק או לשנות?'}
                same=old and old['action']==name
                previous=dict(old['fields']) if same else {}
                # Fix relative dates when received, not at a later continuation clock.
                for key,value in list(fields.items()):
                    if isinstance(value,dict) and key.endswith('date') and value.get('anchor')!='selected':
                        try:fields[key]={'date':resolve_date(value,self.reference).isoformat(),**({'weekday':value['weekday']} if value.get('weekday') is not None else {})}
                        except ValueError:pass  # Retain unresolved date and other requested fields; never reuse an older date.
                merged={**previous,**fields}
                task=old if same else self._new_task(name,merged);task['fields']=merged
                if same and any(k in fields and fields[k]!=previous.get(k) for k in ('vehicle','target_date')):
                    task.pop('candidates',None);merged.pop('candidate',None)
                if q.question and name not in ('support','unsupported','capabilities'):
                    result=None
                    if 'vehicle' in MODELS[name].model_fields:
                        result=self._vehicle_clarification(conn,merged,task,required=name in MUTATIONS or name=='maintenance')
                        if result is None and name=='update_reservation' and merged.get('replacement_vehicle') is not None:
                            result=self._vehicle_clarification(conn,merged,task,field='replacement_vehicle')
                    self._save(conn,task)
                    return result or {'code':'CLARIFICATION','text':q.question}
                try:result=self._run(conn,name,merged,task,fields)
                except ReservationValidationError as error:
                    result={'code':error.code,'text':str(error)}
                except (TemporalClarification,ValueError) as error:
                    if str(error) in ('COMPLETE_DATASET_LIMIT_EXCEEDED','SEARCH_RANGE_EXCEEDED','ANALYTICS_RANGE_EXCEEDED'):
                        result={'code':str(error),'text':'הטווח גדול מכדי להציג תשובה מלאה. איזה טווח קצר יותר תרצה לבדוק?'}
                    else:result={'code':getattr(error,'code','INVALID_INPUT'),'text':'התאריך או השעות אינם ברורים. מה התאריך ומהן שעות ההתחלה והסיום?'}
                self._save(conn,task if result.pop('retain',True) else None)
                _check_attempt_on_connection(conn,self.chat_id,self.lease_token)
                self.outcomes.append((name,result));emit(self.chat_id,name,'success',self.request_id,result.get('code'))
                if result.get('code')=='PROPOSAL_PERSISTED':event('proposal','created',request_id=self.request_id)
                return result
        except Exception as error:
            # The connection context has rolled back before mapping this known business denial.
            # Infrastructure errors and other ProposalErrors must retain the recovery path.
            if isinstance(error,ProposalError) and error.code=='MAINTENANCE_FORBIDDEN' and error.status==403:
                event('authorization','blocked',request_id=self.request_id,tool=name,reason='MAINTENANCE_FORBIDDEN')
                result={'code':'MAINTENANCE_FORBIDDEN','text':'רק יוצר המשפחה רשאי לנהל טיפולים.'}
                self.outcomes.append((name,result))
                return result
            error.chat_tool=name;error.chat_failure_category=category(error);error.chat_failure_reason=failure_reason(error);raise
    def _vehicle_rows(self,conn):
        rows=conn.execute('SELECT vehicle_ref,display_name,license_plate FROM vehicles WHERE family_id=%s AND retired_at IS NULL ORDER BY id LIMIT 66',(self.user.family_id,)).fetchall()
        if len(rows)>64:raise ProposalError('COMPLETE_DATASET_LIMIT_EXCEEDED')
        return rows
    def _vehicle(self,conn,handle,sole=False):
        rows=self._vehicle_rows(conn)
        if handle is None:return rows[0] if sole and len(rows)==1 else None
        matches=[r for r in rows if str(r[0])==handle]
        return matches[0] if len(matches)==1 else None
    def _vehicle_clarification(self,conn,fields,task,*,field='vehicle',required=False):
        rows=self._vehicle_rows(conn)
        choices=[{'handle':str(ref),'label':(name or 'רכב ללא שם')+(' · מספר רישוי '+display_plate(plate) if plate else '')} for ref,name,plate in rows]
        pending=task.get('vehicle_choice')
        pending=pending if pending and pending['field']==field else None
        handle=fields.get(field)
        changed=bool(pending and pending['options']!=choices)
        valid=any(x['handle']==handle for x in choices)
        # A pending explicit choice cannot silently become an all-vehicle read or a sole-vehicle default.
        if not changed and (valid or (pending is None and handle is None and (not required or len(rows)==1))):
            if pending:task.pop('vehicle_choice',None)
            return None
        task['vehicle_choice']={'field':field,'options':choices}
        task.pop('read',None)
        if field=='vehicle':
            task.pop('candidates',None);fields.pop('candidate',None)
        return {'code':'MISSING_VEHICLE','text':vehicle_choice_text(choices,missing=handle is not None and not valid,
                replacement=field=='replacement_vehicle',changed=changed)}
    def _run(self,conn,name,f,task,incoming):
        for key,value in f.items():
            if key.endswith('date') and isinstance(value,dict) and value.get('anchor')!='selected':resolve_date(value,self.reference)
        if name in ('support','capabilities','unsupported'):
            text={'support':SUPPORT,
                  'capabilities':'אפשר לעזור עם רכבי המשפחה, הזמנות, טיפולים, זמינות והיסטוריית שימוש. אפשר גם להכין הזמנות וטיפולים חדשים או לשנות קיימים, בהתאם להרשאות שלך. כל שינוי דורש את האישור שלך בכרטיס.',
                  'unsupported':'את הפעולה הזאת אי אפשר לבצע דרך הסוכן. אפשר לעזור עם רכבים, הזמנות, טיפולים, זמינות והיסטוריית שימוש.'}[name]
            return {'retain':False,'code':name.upper(),'text':text}
        if name not in MUTATIONS:return self._read(conn,name,f,task)
        if 'reservation' in name and f.get('owner') not in (None,'self'):
            return {'retain':False,'code':'OWNERSHIP_DENIED','text':'אפשר לשנות רק הזמנות אישיות שלך.'}
        clarification=self._vehicle_clarification(conn,f,task,required=True)
        if clarification:return clarification
        vehicle=self._vehicle(conn,f.get('vehicle'),sole=True)
        f['vehicle']=str(vehicle[0]);old=None
        if name in EXISTING:
            if name.endswith('reservation'):
                clauses="r.user_id=%s AND v.family_id=%s AND v.vehicle_ref=%s AND v.retired_at IS NULL AND r.status='active' AND r.end_time::timestamp>%s"
                args=[self.user.user_id,self.user.family_id,vehicle[0],self.reference.astimezone(ZONE).replace(tzinfo=None)]
                if f.get('target_date'):
                    day=resolve_date(f['target_date'],self.reference);clauses+=' AND r.start_time::timestamp<%s AND r.end_time::timestamp>%s';args.extend([day+timedelta(days=1),day])
                rows=conn.execute('SELECT r.reservation_ref,r.start_time,r.end_time FROM reservations r JOIN vehicles v ON v.id=r.vehicle_id WHERE '+clauses+' ORDER BY r.start_time,r.id LIMIT 6',args).fetchall()
            else:
                creator=conn.execute('SELECT created_by_user_id FROM families WHERE id=%s',(self.user.family_id,)).fetchone()
                if not creator or creator[0]!=self.user.user_id:return {'retain':False,'code':'MAINTENANCE_FORBIDDEN','text':'רק יוצר המשפחה רשאי לנהל טיפולים.'}
                rows=conn.execute('SELECT m.maintenance_ref,m.description,m.scheduled_date,m.completed FROM vehicle_maintenance m JOIN vehicles v ON v.id=m.vehicle_id WHERE v.family_id=%s AND v.vehicle_ref=%s AND (%s::date IS NULL OR m.scheduled_date=%s) ORDER BY m.scheduled_date,m.id LIMIT 6',(self.user.family_id,vehicle[0],*[resolve_date(f['target_date'],self.reference) if f.get('target_date') else None]*2)).fetchall()
            if len(rows)>5:task.pop('candidates',None);return {'code':'NARROW_TARGET','text':'נמצאו כמה אפשרויות. באיזה תאריך מדובר?'}
            if not rows:return {'code':'NO_TARGET','text':'לא נמצאו הזמנות זמינות לשינוי ברכב ובתאריך שביקשת.' if name.endswith('reservation') else 'לא נמצאו טיפולים ברכב ובתאריך שביקשת.'}
            candidate=f.get('candidate');offers=task.get('candidates',[])
            if candidate:
                chosen=next((x for x in offers if x['handle']==candidate),None)
                if not chosen or datetime.fromisoformat(task['choice_expires'])<=self.reference:
                    f.pop('candidate',None);task.pop('candidates',None)
                    return {'code':'STALE_CHOICE','text':'האפשרות שבחרת כבר אינה זמינה. אפשר לבקש את הרשימה מחדש.'}
                old=next((r for r in rows if [str(x) for x in r]==chosen['fingerprint']),None)
                if old is None:task.pop('candidates',None);return {'code':'TARGET_CHANGED','text':'הפרטים השתנו מאז שהרשימה הוצגה. יש לבקש רשימה עדכנית ולבחור שוב.'}
            else:
                task['candidates']=[{'handle':str(uuid4()),'label':choice_label(name,r,vehicle[1],self.reference),'fingerprint':[str(x) for x in r]} for r in rows]
                task['choice_expires']=(self.reference+timedelta(seconds=600)).isoformat()
                return {'code':'SELECT_TARGET','text':choice_question(name)+'\n'+'\n'.join(f'{i+1}. {x["label"]}' for i,x in enumerate(task['candidates']))}
        data={'action':name,'vehicle_ref':str(vehicle[0])};temporal=None
        if old:
            data['reservation_ref' if name.endswith('reservation') else 'maintenance_ref']=str(old[0])
        if name=='cancel_reservation':data.pop('vehicle_ref')
        if name=='complete_maintenance' and old[3]:return {'retain':False,'code':'ALREADY_COMPLETED','text':'הטיפול כבר סומן כבוצע. לא בוצעה פעולה נוספת.'}
        if name in ('create_maintenance','update_maintenance'):
            desc=f.get('description',old[1] if old else None)
            day=resolve_date(f['date'],self.reference,old[2] if old else None) if f.get('date') else old[2] if old else None
            if not desc or not desc.strip():return {'code':'MISSING_DESCRIPTION','text':'מה תיאור הטיפול?'}
            if day is None:return {'code':'MISSING_DATE','text':'לאיזה תאריך לקבוע את הטיפול?'}
            if name=='update_maintenance' and not any(f.get(k) for k in ('date','description')):return {'code':'MISSING_CHANGES','text':'מה לשנות בטיפול?'}
            data.update(description=desc,temporal_ref=str(uuid4()));temporal={'date':day.isoformat(),'reference_at':self.reference.isoformat(),'timezone':'Asia/Jerusalem'}
        if name in ('create_reservation','update_reservation'):
            if name=='update_reservation' and not any(f.get(k) for k in ('date','end_date','start_time','end_time','replacement_vehicle')):return {'code':'MISSING_CHANGES','text':'מה לשנות בהזמנה?'}
            original=datetime.fromisoformat(str(old[1])) if old else None;original_end=datetime.fromisoformat(str(old[2])) if old else None
            day=resolve_date(f['date'],self.reference,original.date() if original else None) if f.get('date') else original.date() if original else None
            if day is None:return {'code':'MISSING_DATE','text':'לאיזה תאריך ההזמנה?'}
            start=parse_clock(f['start_time']) if f.get('start_time') else original.time() if original else None
            end=parse_clock(f['end_time']) if f.get('end_time') else original_end.time() if original_end else None
            if start is None or end is None:return {'code':'MISSING_TIME','text':'מה שעת ההתחלה ושעת הסיום?'}
            last=resolve_date(f['end_date'],self.reference,original_end.date() if old else None) if f.get('end_date') else day+((original_end.date()-original.date()) if old else timedelta())
            low,high=wall_instant(day,start),wall_instant(last,end)
            if low>=high:raise TemporalClarification('INVALID_INTERVAL')
            if f.get('replacement_vehicle') is not None or task.get('vehicle_choice',{}).get('field')=='replacement_vehicle':
                clarification=self._vehicle_clarification(conn,f,task,field='replacement_vehicle')
                if clarification:return clarification
                replacement=self._vehicle(conn,f['replacement_vehicle'])
                data['vehicle_ref']=str(replacement[0])
            check={'vehicle_ref':data['vehicle_ref'],'interval':{'start':low,'end':high}}
            if old:check['exclude_reservation_ref']=str(old[0])
            result=agent_reads.availability(conn,self.user,check)
            if not result['complete'] or not result['items'][0]['reservation_available']:return {'code':'CONFLICT','text':'הרכב מוזמן בטווח הזה. אפשר לבדוק שעות או רכב אחר.'}
            data['temporal_ref']=str(uuid4());temporal={'reference_at':self.reference.isoformat(),'date':str(day),'start_time':datetime.combine(day,start).isoformat(),'end_time':datetime.combine(last,end).isoformat(),'timezone':'Asia/Jerusalem'}
        p=prepare(conn,self.user,self.chat_id,data,temporal);self.proposals=[p]
        # prepare increments the same context revision; subsequent _save is in this transaction.
        return {'retain':False,'code':'PROPOSAL_PERSISTED','text':'הפרטים מוכנים לבדיקה בכרטיס. השינוי יתבצע רק לאחר האישור שלך.'}
    def _read(self,conn,name,f,task):
        if name=='more':
            saved=self._task(self.context)
            if not saved or not saved.get('read'):return {'retain':False,'code':'NO_PAGE','text':'איזה מידע תרצו לראות?'}
            name=saved['read']['action'];args=saved['read']['args'];task.update(saved)
        else:
            if name=='reservations' and (f.get('from_date') is not None or f.get('to_date') is not None) and f.get('period','upcoming')!='range':
                return {'code':'RESERVATION_FILTER_CONFLICT','text':'להציג הזמנות בטווח התאריכים שציינת, הזמנות קרובות או הזמנות מהעבר?'}
            args={}
            if 'vehicle' in MODELS[name].model_fields:
                clarification=self._vehicle_clarification(conn,f,task,required=name=='maintenance')
                if clarification:return clarification
            car=self._vehicle(conn,f.get('vehicle'),sole=name=='maintenance')
            if car:args['vehicle_ref']=str(car[0])
            member=f.get('member')
            if member:
                rows=conn.execute('SELECT member_public_id,id FROM users WHERE family_id=%s',(self.user.family_id,)).fetchall()
                found=[r for r in rows if str(r[0])==member or member=='self' and r[1]==self.user.user_id]
                if len(found)!=1:return {'code':'MISSING_MEMBER','text':'באיזה בן משפחה מדובר?'}
                args['member_ref']=str(found[0][0])
            for k in ('period','status','group_by','bucket','duration_minutes'):
                if f.get(k) is not None:args[k]=f[k]
            if name in ('history','statistics','availability') or f.get('period')=='range':
                if not f.get('from_date') or not f.get('to_date'):return {'code':'MISSING_RANGE','text':'מה תאריך תחילת הטווח ותאריך סיומו?'}
                lo=resolve_date(f['from_date'],self.reference);hi=resolve_date(f['to_date'],self.reference)
                a=b=time()
                if name=='availability':
                    if not f.get('start_time') or not f.get('end_time'):return {'code':'MISSING_TIME','text':'באילו שעות לבדוק זמינות?'}
                    a,b=parse_clock(f['start_time']),parse_clock(f['end_time'])
                else:hi+=timedelta(days=1)
                args['interval']={'start':wall_instant(lo,a).isoformat(),'end':wall_instant(hi,b).isoformat()}
            elif name=='maintenance':
                for k in ('from_date','to_date'):
                    if f.get(k):args[k]=resolve_date(f[k],self.reference).isoformat()
        if name=='family':result=agent_reads.family(conn,self.user,f.get('include_address',False))
        elif name=='vehicles':result=agent_reads.vehicles(conn,self.user,args.get('vehicle_ref'))
        elif name=='latest_event':result=agent_reads.latest_event(conn,self.user,args.get('vehicle_ref'))
        elif name in ('history','statistics'):result=agent_reads.usage(conn,self.user,args,aggregate=name=='statistics')
        else:result=getattr(agent_reads,name)(conn,self.user,args)
        if result.get('has_more'):
            task['read']={'action':name,'args':{**args,'cursor':result['next_cursor']}}
        else:task.pop('read',None)
        from agent_response import render
        return {'code':'READ_RESULT','text':render(name,result,self.reference),'result':result,'retain':bool(result.get('has_more'))}
