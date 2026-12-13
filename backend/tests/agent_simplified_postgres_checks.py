"""Actual runtime + real disposable PostgreSQL; provider responses are mocked."""
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from unittest.mock import Mock,patch

class SimplifiedRuntimeChecks:
    def test_context_init_rollback_and_lost_ack_preserve_one_revision(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from agent_runtime import AgentTools
        rid,token=self.request()
        def revisions():
            return self.conn.execute('SELECT revision FROM chat_context WHERE user_id=%s AND family_id=%s',
                                     (self.uid,self.family)).fetchall()
        for committed in (False,True):
            @contextmanager
            def connection():
                with self.database.pool.connection() as conn:
                    yield conn
                    if not committed:
                        raise self.pg.OperationalError('before commit')
                raise self.pg.OperationalError('lost acknowledgement')
            with self.assertRaises(self.pg.OperationalError):
                AgentTools(SimpleNamespace(connection=connection),self.user,rid,token,'synthetic')
            self.assertEqual(revisions(),[(0,)] if committed else [])
        tools=AgentTools(self.database.pool,self.user,rid,token,'synthetic')
        self.assertEqual(tools.revision,0)
        self.assertEqual(revisions(),[(0,)])

    def context_tools(self):
        from agent_runtime import AgentTools
        return AgentTools(self.database.pool,self.user,*self.request(),'synthetic')

    def test_context_lists_are_ordered_scoped_and_refreshed(self):
        tools=self.context_tools()
        self.assertEqual(tools.revision,0)
        other=self.conn.execute("INSERT INTO families(name) VALUES('Other') RETURNING id").fetchone()[0]
        self.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'Other'),(%s,'Second')",(other,self.family))
        self.conn.execute("INSERT INTO users(family_id,name) VALUES(%s,'Other'),(%s,'Second')",(other,self.family))
        view=tools.prompt_context()
        self.assertEqual([v['name'] for v in view['vehicles']],['Synthetic car','Second'])
        self.assertEqual([m['name'] for m in view['members']],['Synthetic','Second'])
        self.assertEqual(view['members'][0]['handle'],'self')
        self.conn.execute('UPDATE vehicles SET retired_at=now() WHERE vehicle_ref=%s',(self.vehicle,))
        self.assertEqual([v['name'] for v in tools.prompt_context()['vehicles']],['Second'])

    def test_context_limits_are_independent(self):
        from agent_proposals import ProposalError
        tools=self.context_tools()
        self.conn.execute("INSERT INTO vehicles(family_id,display_name) SELECT %s,'Car' FROM generate_series(1,63)",(self.family,))
        self.conn.execute("INSERT INTO users(family_id,name) SELECT %s,'Member' FROM generate_series(1,63)",(self.family,))
        view=tools.prompt_context()
        self.assertEqual((len(view['vehicles']),len(view['members'])),(64,64))
        self.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'Extra')",(self.family,))
        with self.assertRaisesRegex(ProposalError,'COMPLETE_DATASET_LIMIT_EXCEEDED'):
            tools.prompt_context()
        self.conn.execute("UPDATE vehicles SET retired_at=now() WHERE family_id=%s AND display_name='Extra'",(self.family,))
        self.conn.execute("INSERT INTO users(family_id,name) VALUES(%s,'Extra')",(self.family,))
        with self.assertRaisesRegex(ProposalError,'COMPLETE_DATASET_LIMIT_EXCEEDED'):
            tools.prompt_context()

    def test_context_rechecks_membership_after_initialization(self):
        from agent_proposals import ProposalError
        tools=self.context_tools()
        self.conn.execute('UPDATE users SET family_id=NULL WHERE id=%s',(self.uid,))
        with self.assertRaisesRegex(ProposalError,'CONTEXT_CHANGED'):
            tools.prompt_context()

    def test_missing_vehicle_all_business_paths_offer_family_choices(self):
        actions=('vehicles','reservations','maintenance','availability','history','statistics','latest_event',
                 'create_reservation','update_reservation','cancel_reservation','create_maintenance',
                 'update_maintenance','delete_maintenance','complete_maintenance')
        self.conn.execute("UPDATE vehicles SET license_plate='1234567' WHERE vehicle_ref=%s",(self.vehicle,))
        for action in actions:
            with self.subTest(action=action):
                result=self.turn(action,{'vehicle':str(uuid4())})
                self.assertEqual(result['code'],'MISSING_VEHICLE')
                self.assertIn('לא מצאתי',result['text'])
                self.assertIn('1. Synthetic car · מספר רישוי 12-345-67',result['text'])
                self.assertNotIn(str(self.vehicle),result['text'])
                self.assertNotIn('פנוי',result['text'])
                self.assertEqual(self.task()['vehicle_choice']['options'][0]['handle'],str(self.vehicle))
                self.assertEqual(self.last_tools.proposals,[])

    def test_vehicle_choice_preserves_read_filters_and_null_cannot_broaden_scope(self):
        original={'vehicle':str(uuid4()),'from_date':{'date':'2031-01-06'},'to_date':{'date':'2031-01-07'},'member':'self'}
        self.turn('history',original)
        self.assertEqual(self.turn('history',{'context':'continue','vehicle':None})['code'],'MISSING_VEHICLE')
        self.assertEqual(self.task()['fields']['from_date'],original['from_date'])
        result=self.turn('history',{'context':'continue','vehicle':str(self.vehicle)})
        self.assertEqual(result['code'],'READ_RESULT')
        self.assertEqual(self.last_tools.proposals,[])

    def test_vehicle_offer_changes_require_reselection_and_preserve_details(self):
        self.turn('create_maintenance',{'vehicle':str(uuid4()),'description':'preserve description','date':{'date':'2031-01-07'}})
        offered=self.last_tools.prompt_context()['task']['vehicle_choice']
        self.assertEqual(offered,self.task()['vehicle_choice'])
        self.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'Second synthetic')",(self.family,))
        result=self.turn('create_maintenance',{'context':'continue','vehicle':str(self.vehicle)})
        self.assertEqual(result['code'],'MISSING_VEHICLE');self.assertIn('השתנתה',result['text'])
        self.assertIn('2. Second synthetic',result['text'])
        result=self.turn('create_maintenance',{'context':'continue','vehicle':str(self.vehicle)})
        self.assertEqual(result['code'],'PROPOSAL_PERSISTED')
        self.assertEqual(self.last_tools.proposals[0]['presentation']['details']['description'],'preserve description')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vehicle_maintenance WHERE created_by_user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_vehicle_choice_empty_retired_and_foreign_are_not_exposed(self):
        other=self.conn.execute("INSERT INTO families(name) VALUES('Foreign') RETURNING id").fetchone()[0]
        foreign=self.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'Private foreign car') RETURNING vehicle_ref",(other,)).fetchone()[0]
        result=self.turn('vehicles',{'vehicle':str(foreign)})
        self.assertNotIn('Private foreign',result['text']);self.assertIn('Synthetic car',result['text'])
        self.conn.execute('UPDATE vehicles SET retired_at=now() WHERE vehicle_ref=%s',(self.vehicle,))
        result=self.turn('vehicles',{'context':'continue','vehicle':str(self.vehicle)})
        self.assertIn('אין כרגע רכבים פעילים',result['text'])
        self.assertEqual(self.task()['vehicle_choice']['options'],[])
        result=self.turn('create_maintenance',{})
        self.assertIn('אין כרגע רכבים פעילים',result['text'])

    def test_replacement_vehicle_choice_retains_original_record(self):
        self.seed_target()
        self.turn('update_reservation',{'replacement_vehicle':str(uuid4()),'start_time':'13:00','end_time':'15:00'})
        candidate=self.task()['candidates'][0]['handle']
        result=self.turn('update_reservation',{'context':'continue','candidate':candidate})
        self.assertEqual(result['code'],'MISSING_VEHICLE')
        self.assertIn('להעביר את ההזמנה',result['text'])
        self.assertEqual(self.task()['fields']['candidate'],candidate)
        result=self.turn('update_reservation',{'context':'continue','replacement_vehicle':str(self.vehicle)})
        self.assertEqual(result['code'],'PROPOSAL_PERSISTED')
        self.assertIn('13:00',self.last_tools.proposals[0]['presentation']['details']['start_time'])

    def test_vehicle_question_keeps_fields_and_offers_choices(self):
        self.turn('create_maintenance',{'vehicle':str(uuid4()),'description':'keep','question':'איזה רכב?'})
        task=self.task()
        self.assertEqual(task['fields']['description'],'keep')
        self.assertEqual(task['vehicle_choice']['field'],'vehicle')
        result=self.turn('create_maintenance',{'context':'continue','vehicle':str(self.vehicle)})
        self.assertEqual(result['code'],'MISSING_DATE')
        self.assertEqual(self.task()['fields']['description'],'keep')
        # A new independent read must not inherit the pending vehicle choice.
        self.turn('maintenance',{'vehicle':str(uuid4())})
        self.assertEqual(self.turn('vehicles',{})['code'],'READ_RESULT')

    def test_hebrew_presentation_preserves_selection_and_proposal_boundary(self):
        ref=self.seed_target(True)
        result=self.turn('update_maintenance',{'description':'תיאור חדש'})
        self.assertEqual(result['code'],'SELECT_TARGET')
        self.assertIn('איזה טיפול תרצה לעדכן?',result['text'])
        self.assertIn('Synthetic car',result['text'])
        self.assertIn('טרם בוצע',result['text'])
        self.assertNotIn('False',result['text'])
        task=self.task();candidate=task['candidates'][0]
        self.assertNotIn(candidate['handle'],result['text'])
        self.assertEqual(candidate['fingerprint'][0],str(ref))
        self.assertEqual(task['fields']['description'],'תיאור חדש')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.uid,)).fetchone()[0],0)
        result=self.turn('update_maintenance',{'context':'continue','candidate':candidate['handle']})
        self.assertEqual(result['code'],'PROPOSAL_PERSISTED')
        self.assertIn('רק לאחר האישור',result['text'])
        self.assertEqual(self.last_tools.proposals[0]['state'],'pending')
        self.assertEqual(self.last_tools.proposals[0]['presentation']['completion_text'],'הטיפול עודכן.')
        self.assertNotEqual(self.conn.execute('SELECT description FROM vehicle_maintenance WHERE maintenance_ref=%s',(ref,)).fetchone()[0],'תיאור חדש')

    def test_approval_survives_missing_environment_and_disabled_budget(self):
        from agent_contracts import Decision
        from agent_api import decision
        from fastapi import Response
        import os
        self.turn('create_maintenance',{'description':'Synthetic approval','date':{'date':'2031-01-07'}})
        proposal=self.last_tools.proposals[0]
        self.conn.execute('UPDATE ai_budget_policies SET enabled=false')
        try:
            with patch.dict(os.environ,{'SMART_AGENT_ENABLED':'true'},clear=True):
                reply=decision(Decision(request_id=uuid4(),proposal_id=proposal['proposal_id'],revision=proposal['revision'],decision='approve',protocol='agent-proposals-v1'),Response(),self.user)
            self.assertTrue(reply['action_result']['success'])
            self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],0)
        finally:self.conn.execute('UPDATE ai_budget_policies SET enabled=true')

    def turn(self,action,args):
        from agent_runtime import AgentTools
        from ai_service import generate_agent_response
        from types import SimpleNamespace
        import json
        rid,token=self.request()
        tools=AgentTools(self.database.pool,self.user,rid,token,'synthetic request')
        response=SimpleNamespace(status='completed',output=[SimpleNamespace(type='function_call',name=action,arguments=json.dumps(args))])
        provider=Mock(return_value=response)
        generate_agent_response('synthetic request',self.user,[],agent_tools=tools,provider_call=provider)
        self.assertEqual(provider.call_count,1)
        self.assertEqual(provider.call_args.kwargs['reasoning'],{'effort':'low'})
        self.last_tools=tools
        return tools.outcomes[-1][1] if tools.outcomes else None

    def task(self):
        return self.conn.execute('SELECT context FROM chat_context WHERE user_id=%s AND family_id=%s',(self.uid,self.family)).fetchone()[0]['task']

    def seed_target(self,maintenance=False):
        vid=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        if maintenance:
            return self.conn.execute("INSERT INTO vehicle_maintenance(vehicle_id,description,scheduled_date,created_by_user_id) VALUES(%s,'Synthetic original','2031-01-06',%s) RETURNING maintenance_ref",(vid,self.uid)).fetchone()[0]
        return self.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2031-01-06T10:00:00','2031-01-06T12:00:00','active') RETURNING reservation_ref",(self.uid,vid)).fetchone()[0]

    def test_simplified_seven_actions_actual_provider_to_proposal_path(self):
        for action,args in [
            ('create_reservation',{'date':{'date':'2031-01-07'},'start_time':'17:00','end_time':'19:00'}),
            ('update_reservation',{'start_time':'13:00','end_time':'15:00'}),
            ('cancel_reservation',{}),
            ('create_maintenance',{'description':'Synthetic new','date':{'date':'2031-01-07'}}),
            ('update_maintenance',{'description':'Synthetic changed'}),
            ('complete_maintenance',{}),('delete_maintenance',{})]:
            with self.subTest(action=action):
                if action=='update_reservation':self.seed_target()
                if action=='update_maintenance':self.seed_target(True)
                before=self.conn.execute('SELECT count(*) FROM chat_tool_actions').fetchone()[0]
                result=self.turn(action,args)
                if not action.startswith('create_'):
                    self.assertEqual(result['code'],'SELECT_TARGET',result)
                    self.assertEqual(len(self.task()['candidates']),1)
                    handle=self.task()['candidates'][0]['handle']
                    self.assertNotIn('fingerprint',str(self.last_tools.prompt_context()))
                    result=self.turn(action,{'context':'continue','candidate':handle})
                self.assertEqual(result['code'],'PROPOSAL_PERSISTED',result)
                self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_tool_actions').fetchone()[0],before)
                proposal=self.last_tools.proposals[0]
                self.assertEqual(proposal['state'],'pending')
                if action=='update_maintenance':self.assertEqual(proposal['presentation']['details']['scheduled_date'],'2031-01-06')
                # Actual existing transaction executor, not mocked business outcomes.
                outcome=self.decide(proposal)
                self.assertTrue(outcome['success'],outcome)
                self.assertEqual(self.decide(proposal),outcome)
                # Keep one synthetic existing record for subsequent target selection.
                if action=='create_reservation':
                    self.conn.execute('DELETE FROM reservations WHERE user_id=%s',(self.uid,))
                if action=='create_maintenance':
                    self.conn.execute('DELETE FROM vehicle_maintenance WHERE created_by_user_id=%s',(self.uid,))

    def test_simplified_selection_survives_missing_changes(self):
        self.seed_target(True)
        self.assertEqual(self.turn('update_maintenance',{})['code'],'SELECT_TARGET')
        handle=self.task()['candidates'][0]['handle']
        self.assertEqual(self.turn('update_maintenance',{'context':'continue','candidate':handle})['code'],'MISSING_CHANGES')
        self.assertEqual(self.turn('update_maintenance',{'context':'continue','description':'replacement'})['code'],'PROPOSAL_PERSISTED')

    def test_simplified_forged_changed_and_expired_handles(self):
        ref=self.seed_target(True)
        self.turn('delete_maintenance',{})
        self.assertEqual(self.turn('delete_maintenance',{'context':'continue','candidate':str(uuid4())})['code'],'STALE_CHOICE')
        self.turn('delete_maintenance',{})
        handle=self.task()['candidates'][0]['handle']
        self.conn.execute("UPDATE vehicle_maintenance SET description='changed' WHERE maintenance_ref=%s",(ref,))
        self.assertEqual(self.turn('delete_maintenance',{'context':'continue','candidate':handle})['code'],'TARGET_CHANGED')
        self.turn('delete_maintenance',{})
        handle=self.task()['candidates'][0]['handle']
        self.conn.execute("UPDATE chat_context SET context=jsonb_set(context,'{task,choice_expires}',to_jsonb((clock_timestamp()-interval '1 second')::text)) WHERE user_id=%s",(self.uid,))
        self.assertEqual(self.turn('delete_maintenance',{'context':'continue','candidate':handle})['code'],'STALE_CHOICE')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_simplified_changed_scope_reoffers_and_retains_values(self):
        self.seed_target(True);self.turn('update_maintenance',{'description':'replacement'})
        first=self.task()['candidates'][0]['handle']
        result=self.turn('update_maintenance',{'context':'continue','target_date':{'date':'2031-01-06'},'candidate':first})
        self.assertEqual(result['code'],'SELECT_TARGET')
        self.assertNotEqual(first,self.task()['candidates'][0]['handle'])
        self.assertEqual(self.task()['fields']['description'],'replacement')

    def test_simplified_other_owner_vehicle_and_creator_permissions(self):
        self.assertEqual(self.turn('cancel_reservation',{'owner':str(uuid4())})['code'],'OWNERSHIP_DENIED')
        self.assertEqual(self.turn('create_maintenance',{'vehicle':str(uuid4()),'description':'x','date':{'date':'2031-01-06'}})['code'],'MISSING_VEHICLE')
        self.conn.execute('UPDATE families SET created_by_user_id=NULL WHERE id=%s',(self.family,))
        self.assertEqual(self.turn('delete_maintenance',{})['code'],'MAINTENANCE_FORBIDDEN')

    def test_simplified_no_partial_candidate_list(self):
        for _ in range(6):self.seed_target(True)
        self.assertEqual(self.turn('delete_maintenance',{})['code'],'NARROW_TARGET')
        self.assertNotIn('candidates',self.task())

    def test_simplified_continuation_dates_and_read_switch(self):
        self.assertEqual(self.turn('create_reservation',{'date':{'offset_days':1,'anchor':'today'}})['code'],'MISSING_TIME')
        saved=self.task()['fields']['date']
        self.assertEqual(set(saved),{'date'})
        self.assertEqual(self.turn('create_reservation',{'context':'continue','start_time':'17:00','end_time':'19:00'})['code'],'PROPOSAL_PERSISTED')
        self.turn('create_maintenance',{'description':'preserve me'})
        self.assertEqual(self.turn('vehicles',{})['code'],'READ_RESULT')
        self.assertIsNone(self.task())
        self.assertEqual(self.turn('create_maintenance',{'context':'continue','date':{'date':'2031-01-06'}})['code'],'MISSING_DESCRIPTION')

    def test_simplified_read_capabilities_actual_database(self):
        self.seed_target();self.seed_target(True)
        for action,args in [('family',{}),('vehicles',{}),('reservations',{}),('maintenance',{}),('history',{'from_date':{'date':'2031-01-01'},'to_date':{'date':'2031-01-07'}}),('statistics',{'from_date':{'date':'2031-01-01'},'to_date':{'date':'2031-01-07'}}),('availability',{'from_date':{'date':'2031-01-06'},'to_date':{'date':'2031-01-06'},'start_time':'10:00','end_time':'12:00'})]:
            with self.subTest(action=action):
                result=self.turn(action,args);self.assertEqual(result['code'],'READ_RESULT',result)
                if action=='availability':self.assertFalse(result['result']['items'][0]['reservation_available'])
        self.assertEqual(self.turn('support',{})['code'],'SUPPORT')

    def test_simplified_concurrent_context_and_lease_fences(self):
        from agent_runtime import AgentTools
        from agent_proposals import ProposalError
        rid,token=self.request();old=AgentTools(self.database.pool,self.user,rid,token,'synthetic')
        self.turn('create_maintenance',{'description':'new context'})
        with self.assertRaises(ProposalError):old.dispatch('create_maintenance',{'description':'old','date':{'date':'2031-01-06'}})
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def grant_chat_consent(self):
        import ai_consent
        from types import SimpleNamespace
        result = ai_consent.change(self.database.pool, self.auth, SimpleNamespace(
            state='granted', notice_version=ai_consent.VERSION,
            expected_revision=0, operation_id=uuid4()))
        self.assertTrue(result['allowed'])

    def test_simplified_actual_chat_route_and_lost_ack_recovery(self):
        self.grant_chat_consent()
        import chat_service,ai_service,os
        from types import SimpleNamespace
        import json
        response=SimpleNamespace(status='completed',output=[SimpleNamespace(type='function_call',name='create_maintenance',arguments=json.dumps({'description':'Synthetic route','date':{'date':'2031-01-07'}}))])
        request=uuid4()
        with patch.dict(os.environ,{'SMART_AGENT_ENABLED':'true','OPENAI_API_KEY':'synthetic-not-used'}),patch('openai.resources.responses.responses.Responses.create',return_value=response) as provider:
            result=chat_service.process_chat_message(request,'synthetic',self.user,agent_protocol='agent-proposals-v1')
            replay=chat_service.process_chat_message(request,'synthetic',self.user,agent_protocol='agent-proposals-v1')
        self.assertEqual(result,replay);self.assertEqual(provider.call_count,1)
        self.assertEqual(len(result['proposals']),1)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vehicle_maintenance WHERE created_by_user_id=%s',(self.uid,)).fetchone()[0],0)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM ai_call_permits').fetchone()[0],0)

    def test_simplified_latest_event_is_return_not_last_session_start(self):
        vid=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        for kind,minutes,outcome in [('take',3,'accepted'),('return',2,'accepted'),('take',1,'rejected')]:
            self.conn.execute('INSERT INTO vehicle_events(family_id,vehicle_id,user_id,event_type,occurred_at,admission_outcome) VALUES(%s,%s,%s,%s,clock_timestamp()-%s*interval \'1 minute\',%s)',(self.family,vid,self.uid,kind,minutes,outcome))
        self.assertEqual(self.turn('latest_event',{})['result']['item']['event_type'],'return')

    def test_simplified_contradiction_preserves_replacements_without_proposal(self):
        self.turn('create_maintenance',{'description':'retain','date':{'date':'2031-01-06','weekday':2}})
        self.assertEqual(self.task()['fields']['description'],'retain')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.uid,)).fetchone()[0],0)
        self.assertEqual(self.turn('create_maintenance',{'context':'continue','date':{'date':'2031-01-08'}})['code'],'PROPOSAL_PERSISTED')

    def test_simplified_permission_change_after_offer(self):
        self.seed_target(True);self.turn('delete_maintenance',{})
        handle=self.task()['candidates'][0]['handle']
        self.conn.execute('UPDATE families SET created_by_user_id=NULL WHERE id=%s',(self.family,))
        self.assertEqual(self.turn('delete_maintenance',{'context':'continue','candidate':handle})['code'],'MAINTENANCE_FORBIDDEN')

    def test_simplified_delayed_final_fence_rolls_back_proposal_and_context(self):
        from agent_runtime import AgentTools
        from chat_service import ChatLeaseLostError,_check_attempt_on_connection
        rid,token=self.request();tools=AgentTools(self.database.pool,self.user,rid,token,'synthetic')
        calls=[]
        def fence(conn,*args):
            calls.append(1)
            if len(calls)==2:raise ChatLeaseLostError()
            return _check_attempt_on_connection(conn,*args)
        with patch('chat_service._check_attempt_on_connection',side_effect=fence),self.assertRaises(ChatLeaseLostError):
            tools.dispatch('create_maintenance',{'description':'rollback','date':{'date':'2031-01-07'}})
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.uid,)).fetchone()[0],0)
        self.assertEqual(self.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.uid,)).fetchone()[0],{})

    def test_phase1_terminal_routes_ignore_question(self):
        from agent_runtime import AgentTools
        for action in ('support','unsupported','capabilities'):
            self.turn('create_maintenance',{'description':'retained'})
            rid,token=self.request();tools=AgentTools(self.database.pool,self.user,rid,token,'synthetic')
            result=tools.dispatch(action,{'context':'continue','question':'must not appear'})
            self.assertEqual(result['code'],action.upper())
            self.assertNotIn('must not appear',result['text'])
            self.assertIsNone(self.task())
        self.turn('create_maintenance',{'description':'keep'})
        rid,token=self.request();tools=AgentTools(self.database.pool,self.user,rid,token,'synthetic')
        result=tools.dispatch('create_maintenance',{'context':'continue','question':'Which date?'})
        self.assertEqual(result['code'],'CLARIFICATION')
        self.assertEqual(self.task()['fields']['description'],'keep')

    def test_phase1_invalid_calendar_preserves_existing_context(self):
        from agent_runtime import AgentTools
        self.turn('create_maintenance',{'description':'keep'})
        before=self.task()
        for value in ({'anchor':'today'},{'date':'2031-01-06','anchor':'today'},'2031-01-06'):
            rid,token=self.request();tools=AgentTools(self.database.pool,self.user,rid,token,'synthetic')
            result=tools.dispatch('create_maintenance',{'context':'continue','description':'do not save','date':value})
            self.assertEqual(result['code'],'INVALID_CALENDAR_INPUT')
            self.assertEqual(self.task(),before)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_phase1_reservation_filter_requires_explicit_range(self):
        self.seed_target()
        for period in ('upcoming','history'):
            with patch('agent_reads.reservations',side_effect=AssertionError('must not read')):
                result=self.turn('reservations',{'period':period,'from_date':{'date':'2031-01-06'}})
            self.assertEqual(result['code'],'RESERVATION_FILTER_CONFLICT')
        result=self.turn('reservations',{'period':'range','from_date':{'date':'2031-01-07'},'to_date':{'date':'2031-01-07'}})
        self.assertEqual(result['code'],'READ_RESULT')
        self.assertEqual(result['result']['items'],[])

    def test_phase1_create_denial_actual_chat_and_replay(self):
        self.grant_chat_consent()
        import chat_service,ai_service,os
        from types import SimpleNamespace
        import json
        self.conn.execute('UPDATE families SET created_by_user_id=NULL WHERE id=%s',(self.family,))
        response=SimpleNamespace(status='completed',output=[SimpleNamespace(type='function_call',name='create_maintenance',arguments=json.dumps({'description':'Synthetic','date':{'date':'2031-01-07'}}))])
        request=uuid4()
        with patch.dict(os.environ,{'SMART_AGENT_ENABLED':'true','OPENAI_API_KEY':'synthetic-not-used'}),patch('openai.resources.responses.responses.Responses.create',return_value=response) as provider:
            result=chat_service.process_chat_message(request,'synthetic',self.user,agent_protocol='agent-proposals-v1')
            replay=chat_service.process_chat_message(request,'synthetic',self.user,agent_protocol='agent-proposals-v1')
        self.assertEqual(result,replay)
        self.assertEqual(provider.call_count,1)
        self.assertIn('רק יוצר המשפחה',str(result))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.uid,)).fetchone()[0],0)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vehicle_maintenance WHERE created_by_user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_phase1_denial_rolls_back_and_infrastructure_propagates(self):
        from agent_proposals import ProposalError
        self.turn('create_maintenance',{'description':'keep'})
        before=self.task()
        def fail(conn,*args):
            conn.execute("UPDATE chat_context SET revision=revision+100 WHERE user_id=%s",(self.uid,))
            raise ProposalError('MAINTENANCE_FORBIDDEN',403)
        revision=self.conn.execute('SELECT revision FROM chat_context WHERE user_id=%s',(self.uid,)).fetchone()[0]
        with patch('agent_runtime.prepare',side_effect=fail):
            result=self.turn('create_maintenance',{'context':'continue','date':{'date':'2031-01-07'}})
        self.assertEqual(result['code'],'MAINTENANCE_FORBIDDEN')
        self.assertEqual(self.task(),before)
        self.assertEqual(self.conn.execute('SELECT revision FROM chat_context WHERE user_id=%s',(self.uid,)).fetchone()[0],revision)
        for error in (RuntimeError('synthetic storage failure'),ProposalError('CONTEXT_CHANGED',403)):
            with patch('agent_runtime.prepare',side_effect=error),self.assertRaises(type(error)):
                self.turn('create_maintenance',{'context':'continue','date':{'date':'2031-01-07'}})

    def test_phase2_read_state_pagination_and_task_switch(self):
        vid=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        for day in range(55):
            start=datetime(2031,1,6,10)+timedelta(days=day)
            self.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,%s,%s,'active')",(self.uid,vid,start.isoformat(),(start+timedelta(hours=1)).isoformat()))
        first=self.turn('reservations',{})
        context=self.last_tools.prompt_context()['task']
        self.assertEqual(context['read_state'],{'action':'reservations','has_more':True})
        self.assertNotIn('cursor',str(context))
        second=self.turn('more',{'context':'continue'})
        a={x['reservation_ref'] for x in first['result']['items']}
        b={x['reservation_ref'] for x in second['result']['items']}
        self.assertFalse(a & b)
        self.assertEqual(len(a|b),55)
        self.assertIsNone(self.task())
        self.turn('reservations',{})
        changed=self.turn('reservations',{'context':'new','period':'range','from_date':{'date':'2031-01-06'},'to_date':{'date':'2031-01-06'}})
        self.assertEqual(len(changed['result']['items']),1)
        self.assertIsNone(self.task())
        self.turn('reservations',{})
        self.turn('create_maintenance',{'description':'retain replacement'})
        self.assertNotIn('read_state',self.last_tools.prompt_context()['task'])
