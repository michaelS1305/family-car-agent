"""Real local PostgreSQL tests. Exact migration; synthetic predecessor schema.

The connection is hard-bound to the disposable Unix socket. No environment URL
is accepted and no application/database module is imported before verification.
"""
import os
from pathlib import Path
import unittest
from uuid import uuid4
from datetime import datetime,timedelta,timezone
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

DSN='dbname=fca_agent_disposable host=/tmp/fca-agent-pg-cluster/socket port=55479 user=micha'
ENABLED=os.environ.get('FCA_AGENT_LOCAL_POSTGRES')=='1'

@unittest.skipUnless(ENABLED,'Explicit disposable PostgreSQL opt-in required')
class AgentPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.pg=psycopg
        cls.conn=psycopg.connect(DSN,autocommit=True)
        verified=cls.conn.execute("SELECT current_database(),inet_server_addr(),current_setting('port')").fetchone()
        if verified!=('fca_agent_disposable',None,'55479') or cls.conn.info.host!='/tmp/fca-agent-pg-cluster/socket':
            cls.conn.close();raise RuntimeError('Refusing non-disposable database')
        # This suite exclusively owns this disposable database, not another schema.
        for role in ('anon','authenticated','service_role'):
            if not cls.conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():
                cls.conn.execute('CREATE ROLE '+role+(' BYPASSRLS' if role=='service_role' else ''))
        # Supabase's existing roles already have schema USAGE; reproduce that prerequisite.
        cls.conn.execute('GRANT USAGE ON SCHEMA public TO anon,authenticated,service_role')
        if cls.conn.execute("SELECT to_regclass('public.chat_requests')").fetchone()[0]:
            raise RuntimeError('Test database already initialized; use a fresh disposable database')
        cls.conn.execute('''
          CREATE SCHEMA auth;
          CREATE TABLE auth.users(id uuid PRIMARY KEY);
          CREATE TABLE families(id serial PRIMARY KEY,name text,home_address text,created_by_user_id integer);
          CREATE TABLE users(id serial PRIMARY KEY,auth_user_id uuid REFERENCES auth.users, family_id integer REFERENCES families,
            name text,family_role text,member_public_id uuid DEFAULT gen_random_uuid());
          CREATE TABLE account_deletion_jobs(auth_user_id uuid PRIMARY KEY);
          CREATE TABLE vehicle_manufacturers(id serial PRIMARY KEY,name_he text);
          CREATE TABLE vehicles(id serial PRIMARY KEY,vehicle_ref uuid DEFAULT gen_random_uuid() UNIQUE,
            family_id integer REFERENCES families,display_name text,retired_at timestamptz,
            category text,manufacturer_id integer REFERENCES vehicle_manufacturers,model text,license_plate text);
          CREATE TABLE vehicle_driver_sessions(id serial PRIMARY KEY,session_ref uuid DEFAULT gen_random_uuid() UNIQUE,
            family_id integer REFERENCES families,vehicle_id integer REFERENCES vehicles,user_id integer REFERENCES users,
            started_at timestamptz,ended_at timestamptz,end_reason text,start_event_id uuid,end_event_id uuid);
          CREATE TABLE reservations(id serial PRIMARY KEY,reservation_ref uuid DEFAULT gen_random_uuid() UNIQUE,
            user_id integer REFERENCES users,vehicle_id integer REFERENCES vehicles,start_time text,end_time text,status text,created_at text);
          CREATE TABLE vehicle_maintenance(id serial PRIMARY KEY,maintenance_ref uuid DEFAULT gen_random_uuid() UNIQUE,
            vehicle_id integer REFERENCES vehicles,description text,scheduled_date date,completed boolean DEFAULT false,
            created_at timestamptz DEFAULT now(),created_by_user_id integer REFERENCES users);
          CREATE TABLE chat_requests(id bigserial PRIMARY KEY,request_id uuid,user_id integer REFERENCES users,
            family_id integer REFERENCES families,original_message text,status text DEFAULT 'processing',final_response jsonb,
            error_http_status integer,error_payload jsonb,lease_token uuid,lease_expires_at timestamptz,
            processing_attempts integer DEFAULT 1,created_at timestamptz DEFAULT clock_timestamp(),
            updated_at timestamptz DEFAULT clock_timestamp(),completed_at timestamptz,UNIQUE(user_id,request_id));
          CREATE TABLE chat_tool_actions(id bigserial PRIMARY KEY,chat_request_id bigint NOT NULL REFERENCES chat_requests,
            action_type text NOT NULL,arguments jsonb NOT NULL,status text NOT NULL,result jsonb,error_payload jsonb,
            lease_token_at_execution uuid NOT NULL,created_at timestamptz DEFAULT clock_timestamp(),completed_at timestamptz,
            CONSTRAINT chat_tool_actions_type_check CHECK(action_type IN ('create_reservation','update_reservation','cancel_reservation')),
            UNIQUE(chat_request_id));
          CREATE TABLE conversation_messages(id serial PRIMARY KEY,user_id integer REFERENCES users,role text,content text,created_at text,
            chat_request_id bigint REFERENCES chat_requests);
          CREATE TABLE gemini_capacity_policies(capacity_pool text PRIMARY KEY,max_concurrency integer NOT NULL);
          INSERT INTO gemini_capacity_policies VALUES('gemini-default',2);
          CREATE TABLE gemini_call_permits(permit_id uuid PRIMARY KEY,chat_request_id bigint REFERENCES chat_requests,attempt_token uuid,
            capacity_pool text DEFAULT 'gemini-default',acquired_at timestamptz DEFAULT clock_timestamp(),expires_at timestamptz);
        ''')
        # Reproduce broad creator defaults. The migration must strip all defaults,
        # including PostgreSQL 17 MAINTAIN, before granting service_role only CRUD.
        cls.conn.execute('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO PUBLIC, anon, authenticated, service_role')
        cls.conn.execute((Path(__file__).parents[2]/'supabase/manual_migrations/2026112901_agent_proposals.sql').read_text(encoding='utf-8-sig'))
        # No service calls: actual database helpers use this verified local pool only.
        os.environ['DATABASE_URL']=DSN
        os.environ.setdefault('GEMINI_API_KEY','synthetic-not-used')
        import database
        cls.database=database
        import agent_proposals
        cls.proposals=agent_proposals
        from identity import CurrentUser
        cls.User=CurrentUser

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls,'database'): cls.database.pool.close()
        cls.conn.close()

    def setUp(self):
        self.auth=uuid4()
        self.conn.execute('INSERT INTO auth.users VALUES(%s)',(self.auth,))
        self.family=self.conn.execute("INSERT INTO families(name,home_address) VALUES('Synthetic','Synthetic home') RETURNING id").fetchone()[0]
        self.uid=self.conn.execute("INSERT INTO users(auth_user_id,family_id,name) VALUES(%s,%s,'Synthetic') RETURNING id",(self.auth,self.family)).fetchone()[0]
        self.conn.execute('UPDATE families SET created_by_user_id=%s WHERE id=%s',(self.uid,self.family))
        self.vehicle=self.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'Synthetic car') RETURNING vehicle_ref",(self.family,)).fetchone()[0]
        self.user=self.User(self.uid,'Synthetic',self.family,auth_user_id=str(self.auth))
        self.ref=datetime.now(timezone.utc)
        self.temporal={'reference_at':self.ref.isoformat(),'date':'2031-01-06','start_time':'2031-01-06T17:00:00',
                       'end_time':'2031-01-06T19:00:00','weekday':0,'timezone':'Asia/Jerusalem'}

    def request(self,conn=None):
        conn=conn or self.conn;token=uuid4()
        rid=conn.execute("INSERT INTO chat_requests(request_id,user_id,family_id,original_message,lease_token,lease_expires_at) VALUES(%s,%s,%s,'synthetic',%s,clock_timestamp()+interval '120 seconds') RETURNING id",
                         (uuid4(),self.uid,self.family,token)).fetchone()[0]
        return rid,token

    def propose(self):
        rid,_=self.request()
        with self.pg.connect(DSN) as conn:
            self.proposals.scope(conn,self.user)
            return self.proposals.prepare(conn,self.user,rid,{'action':'create_reservation','vehicle_ref':str(self.vehicle),'temporal_ref':str(uuid4())},self.temporal)

    def business(self,action,message,args,reference=None,via_model=False):
        from agent_runtime import AgentTools
        rid,token=self.request()
        tools=AgentTools(self.database.pool,self.user,rid,token,message)
        if reference: tools.reference=reference
        if via_model:
            from google.genai import types
            from unittest.mock import Mock
            from tests.test_family_isolation import load_ai_service
            response=types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role='model',parts=[types.Part(function_call=types.FunctionCall(name='prepare_'+action,args=args),thought_signature=b'synthetic-signature')]))])
            model=Mock();model.generate_content.return_value=response
            service=load_ai_service(self.database,model)
            service.generate_agent_response(message,self.user,[],Mock(side_effect=AssertionError('no direct execution')),agent_tools=tools)
            self.assertEqual(model.generate_content.call_count,1)
            self.assertEqual(model.generate_content.call_args.kwargs['config']['tool_config']['function_calling_config']['mode'],'ANY')
            return tools.outcomes[-1][1]
        return tools.dispatch('prepare_'+action,args)

    def test_round2_all_seven_business_paths_execute_once(self):
        cases=[
            ('create_reservation','תזמין 06/01/2031 בין חמש לשבע בערב',{'date_expression':'06/01/2031','time_expression':'בין חמש לשבע בערב'}),
            ('update_reservation','תשנה לשמונה עד עשר בערב',{'time_expression':'לשמונה עד עשר בערב'}),
            ('cancel_reservation','בטל את ההזמנה',{}),
            ('create_maintenance','תוסיף טיפול שנתי ל 12/01/2031',{'description':'טיפול שנתי','date_expression':'12/01/2031'}),
            ('update_maintenance','שנה ל 13/01/2031',{'date_expression':'13/01/2031'}),
            ('complete_maintenance','סמן טיפול שנתי שבוצע',{'target':'טיפול שנתי'}),
            ('delete_maintenance','מחק טיפול שנתי',{'target':'טיפול שנתי'})]
        for action,message,args in cases:
            with self.subTest(action=action):
                before=self.conn.execute('SELECT count(*) FROM chat_tool_actions').fetchone()[0]
                before_reservations=self.conn.execute('SELECT reservation_ref,start_time,end_time,status FROM reservations WHERE user_id=%s ORDER BY id',(self.uid,)).fetchall()
                before_maintenance=self.conn.execute('SELECT maintenance_ref,description,scheduled_date,completed FROM vehicle_maintenance WHERE created_by_user_id=%s ORDER BY id',(self.uid,)).fetchall()
                p=self.business(action,message,args,via_model=True)
                self.assertEqual(p.get('state'),'pending',p)
                self.assertEqual(p['presentation']['action'],action)
                self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_tool_actions').fetchone()[0],before)
                self.assertEqual(before_reservations,self.conn.execute('SELECT reservation_ref,start_time,end_time,status FROM reservations WHERE user_id=%s ORDER BY id',(self.uid,)).fetchall())
                self.assertEqual(before_maintenance,self.conn.execute('SELECT maintenance_ref,description,scheduled_date,completed FROM vehicle_maintenance WHERE created_by_user_id=%s ORDER BY id',(self.uid,)).fetchall())
                if action=='create_reservation':
                    self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],0)
                if action=='update_maintenance': self.assertEqual(p['presentation']['details']['description'],'טיפול שנתי')
                first=self.decide(p);self.assertTrue(first['success'],first)
                if action=='update_maintenance':
                    self.assertEqual(self.conn.execute('SELECT description,scheduled_date::text FROM vehicle_maintenance WHERE created_by_user_id=%s',(self.uid,)).fetchone(),('טיפול שנתי','2031-01-13'))
                if action=='complete_maintenance':
                    self.assertTrue(self.conn.execute('SELECT completed FROM vehicle_maintenance WHERE created_by_user_id=%s',(self.uid,)).fetchone()[0])
                self.assertEqual(first,self.decide(p))
                self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_tool_actions WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],1)
        self.assertEqual(self.conn.execute('SELECT status,start_time,end_time FROM reservations WHERE user_id=%s',(self.uid,)).fetchone(),('cancelled','2031-01-06T20:00:00','2031-01-06T22:00:00'))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vehicle_maintenance WHERE created_by_user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_round2_followup_persistence_and_topic_switch(self):
        reference=datetime(2031,1,5,12,tzinfo=timezone.utc)
        missing=self.business('create_reservation','תזמין למחר',{'date_expression':'מחר'},reference)
        self.assertEqual(missing['code'],'MISSING_TIME_RANGE')
        p=self.business('create_reservation','משש עד שמונה בערב',{'continue_pending':True,'time_expression':'משש עד שמונה בערב'},reference+timedelta(days=1))
        self.assertEqual(p['presentation']['details']['start_time'],'2031-01-06T18:00:00')
        missing=self.business('create_maintenance','תוסיף טיפול שמן',{'description':'טיפול שמן'})
        self.assertEqual(missing['code'],'MISSING_DATE')
        # A new unrelated action cannot inherit the previous description/date.
        missing=self.business('create_reservation','תזמין רכב',{})
        self.assertEqual(missing['code'],'MISSING_DATE')

    def test_round2_context_before_missing_vehicle_and_then_resolution(self):
        self.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'Other car')",(self.family,))
        missing=self.business('create_maintenance','הוסף טיפול שנתי ב 06/01/2031',{'description':'טיפול שנתי','date_expression':'06/01/2031'})
        self.assertEqual(missing['code'],'AMBIGUOUS_VEHICLE')
        p=self.business('create_maintenance','Synthetic car',{'continue_pending':True,'vehicle':'Synthetic car'})
        self.assertEqual(p['state'],'pending');self.assertEqual(p['presentation']['details']['scheduled_date'],'2031-01-06')

    def test_round2_conflict_alternatives_exact_duration(self):
        vehicle=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        self.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2031-01-06T17:00:00','2031-01-06T19:00:00','active')",(self.uid,vehicle))
        result=self.business('create_reservation','תזמין 06/01/2031 בין חמש לשבע בערב',{'date_expression':'06/01/2031','time_expression':'בין חמש לשבע בערב'})
        self.assertEqual(result['code'],'RESERVATION_CONFLICT')
        context=self.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.uid,)).fetchone()[0]
        slots=context['pending_business']['alternatives']
        self.assertEqual(len(slots),2)
        for a,b in slots:self.assertEqual(datetime.fromisoformat(b)-datetime.fromisoformat(a),timedelta(hours=2))
        self.assertIn('15:00–17:00',result['clarification']);self.assertIn('19:00–21:00',result['clarification'])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_round2_wrong_reference_shape_is_clarification_not_keyerror(self):
        from agent_runtime import AgentTools
        rid,token=self.request();tools=AgentTools(self.database.pool,self.user,rid,token,'השבוע')
        temporal=tools.dispatch('resolve_calendar_range',{'expression':'השבוע'})
        result=tools.dispatch('prepare_action_proposal',{'action':'create_maintenance','vehicle_ref':str(self.vehicle),'description':'Synthetic','temporal_ref':temporal['temporal_ref']})
        self.assertEqual(result['code'],'CALENDAR_DATE_REQUIRED')

    def test_round2_no_cross_family_or_model_identity_selection(self):
        bad=self.business('create_maintenance','הוסף טיפול',{'vehicle_ref':str(uuid4()),'description':'טיפול'})
        self.assertEqual(bad['code'],'INVALID_MODEL_ARGUMENTS')
        self.conn.execute('UPDATE families SET created_by_user_id=NULL WHERE id=%s',(self.family,))
        denied=self.business('create_maintenance','הוסף טיפול',{'description':'טיפול'})
        self.assertEqual(denied['code'],'PERMISSION_DENIED')

    def test_round2_pending_vehicle_cannot_silently_change(self):
        result=self.business('create_reservation','תזמין ל 06/01/2031',{'date_expression':'06/01/2031'})
        self.assertEqual(result['code'],'MISSING_TIME_RANGE')
        self.conn.execute('UPDATE vehicles SET retired_at=clock_timestamp() WHERE vehicle_ref=%s',(self.vehicle,))
        self.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'Replacement')",(self.family,))
        result=self.business('create_reservation','בין 17:00 ל 19:00',{'continue_pending':True,'time_expression':'בין 17:00 ל 19:00'})
        self.assertEqual(result['code'],'VEHICLE_UNAVAILABLE')

    def test_round2_hours_before_date_and_overnight(self):
        missing=self.business('create_reservation','תזמין בין 23:00 ל 01:00',{'time_expression':'בין 23:00 ל 01:00'})
        self.assertEqual(missing['code'],'MISSING_DATE')
        result=self.business('create_reservation','מ 06/01/2031 עד 07/01/2031',{'continue_pending':True,'date_expression':'06/01/2031','end_date_expression':'07/01/2031'})
        self.assertEqual(result['state'],'pending')
        self.assertEqual(result['presentation']['details']['end_time'],'2031-01-07T01:00:00')

    def test_round2_description_only_update_preserves_calendar(self):
        vehicle=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        self.conn.execute("INSERT INTO vehicle_maintenance(vehicle_id,description,scheduled_date,created_by_user_id) VALUES(%s,'Old','2031-01-06',%s)",(vehicle,self.uid))
        p=self.business('update_maintenance','שנה ל החלפת שמן',{'description':'החלפת שמן'})
        self.assertEqual(p['state'],'pending');self.assertEqual(p['presentation']['details']['scheduled_date'],'2031-01-06')
        self.assertTrue(self.decide(p)['success'])

    def test_round2_real_read_topic_switch_clears_pending_business(self):
        from agent_runtime import AgentTools
        self.business('create_maintenance','הוסף טיפול שמן',{'description':'טיפול שמן'})
        rid,token=self.request();tools=AgentTools(self.database.pool,self.user,rid,token,'מי עם הרכב?')
        self.assertTrue(tools.dispatch('read_information',{})['read_ready'])
        result=self.business('create_maintenance','06/01/2031',{'continue_pending':True,'date_expression':'06/01/2031'})
        self.assertEqual(result['code'],'INVALID_MODEL_ARGUMENTS')

    def test_round2_actual_chat_route_budget_adapter_mocked_provider(self):
        import chat_service,ai_service,tempfile
        from unittest.mock import Mock,patch
        from google.genai import types
        from agent_evaluation import BudgetedGenerate
        from agent_evaluation_budget import EvaluationBudget
        response=types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role='model',parts=[types.Part(function_call=types.FunctionCall(name='prepare_create_maintenance',args={'description':'טיפול שנתי','date_expression':'06/01/2031'}))]))])
        external=Mock(return_value=response) # No real provider is authorized or invoked.
        with tempfile.TemporaryDirectory() as temp:
            budget=EvaluationBudget(Path(temp)/'budget.sqlite',environment='development',input_usd_per_million=1,output_usd_per_million=1,usd_ils=4,quoted_at=datetime.now(timezone.utc))
            try:
                guarded=BudgetedGenerate(external,budget,paid_execution_approved=True)
                rid=uuid4()
                with patch.dict(os.environ,{'SMART_AGENT_ENABLED':'true'}),patch.object(ai_service.client.models,'generate_content',guarded):
                    result=chat_service.process_chat_message(rid,'תוסיף טיפול שנתי ל 06/01/2031',self.user,agent_protocol='agent-proposals-v1')
                    replay=chat_service.process_chat_message(rid,'תוסיף טיפול שנתי ל 06/01/2031',self.user,agent_protocol='agent-proposals-v1')
                self.assertEqual(result,replay)
                self.assertEqual(len(result['proposals']),1);self.assertEqual(external.call_count,1)
                self.assertEqual(budget.conn.execute('SELECT count(*) FROM reserved').fetchone()[0],1)
                self.assertEqual(self.conn.execute('SELECT count(*) FROM vehicle_maintenance WHERE created_by_user_id=%s',(self.uid,)).fetchone()[0],0)
                self.assertEqual(self.conn.execute('SELECT count(*) FROM gemini_call_permits').fetchone()[0],0)
            finally:budget.close()

    def decide(self,proposal,fail=False):
        from agent_contracts import Decision
        rid,token=self.request()
        with self.pg.connect(DSN) as conn:
            self.proposals.scope(conn,self.user)
            result=self.proposals.execute(conn,self.user,Decision(request_id=uuid4(),proposal_id=proposal['proposal_id'],revision=proposal['revision'],decision='approve',protocol='agent-proposals-v1'),rid,token)
            if fail: raise RuntimeError('injected after final write')
            return result

    def test_acceptance_own_reservation_blocks_and_alternatives_are_free(self):
        from agent_reads import availability
        vehicle=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        own=self.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2026-12-01T17:00:00','2026-12-01T19:00:00','active') RETURNING reservation_ref",(self.uid,vehicle)).fetchone()[0]
        with self.pg.connect(DSN) as conn:
            self.proposals.scope(conn,self.user)
            result=availability(conn,self.user,{'vehicle_ref':str(self.vehicle),'interval':{'start':'2026-12-01T17:00:00+02:00','end':'2026-12-01T23:00:00+02:00'},'duration_minutes':120})
        self.assertTrue(result['complete'])
        self.assertFalse(result['items'][0]['reservation_available'])
        self.assertEqual([(datetime.fromisoformat(a),datetime.fromisoformat(b)) for a,b in result['items'][0]['free_intervals']],
                         [(datetime(2026,12,1,17,tzinfo=timezone.utc),datetime(2026,12,1,21,tzinfo=timezone.utc))])
        args={'vehicle_ref':str(self.vehicle),'interval':{'start':'2026-12-01T17:00:00+02:00','end':'2026-12-01T19:00:00+02:00'},'exclude_reservation_ref':str(own)}
        with self.pg.connect(DSN) as conn:
            self.proposals.scope(conn,self.user)
            self.assertTrue(availability(conn,self.user,args)['items'][0]['reservation_available'])
        self.conn.execute("INSERT INTO reservations(user_id,start_time,end_time,status) VALUES(%s,'2026-12-01T17:00:00','2026-12-01T19:00:00','active')",(self.uid,))
        with self.pg.connect(DSN) as conn:
            self.proposals.scope(conn,self.user)
            self.assertFalse(availability(conn,self.user,args)['items'][0]['reservation_available'])
        with self.assertRaises(self.proposals.ProposalError),self.pg.connect(DSN) as conn:
            self.proposals.scope(conn,self.user)
            availability(conn,self.user,{**args,'exclude_reservation_ref':str(uuid4())})

    def test_acceptance_exact_source_time_null_optionals_and_origin(self):
        from agent_runtime import AgentTools
        rid,token=self.request()
        tools=AgentTools(self.database.pool,self.user,rid,token,'תזמין ליום שלישי מחמש עד שבע בערב')
        tools.reference=datetime(2031,1,5,12,tzinfo=timezone.utc)
        temporal=tools.dispatch('resolve_temporal_expression',{'day':'יום שלישי','start':'מחמש','end':'שבע בערב'})
        result=tools.dispatch('prepare_action_proposal',{'action':'create_reservation','vehicle_ref':str(self.vehicle),
            'temporal_ref':temporal['temporal_ref'],'reservation_ref':None,'maintenance_ref':None,'description':None})
        self.assertEqual(result['state'],'pending')
        origin=self.conn.execute('SELECT request_id FROM chat_requests WHERE id=%s',(rid,)).fetchone()[0]
        self.assertEqual(result['origin_request_id'],str(origin))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_acceptance_followup_preserves_verified_date(self):
        from agent_runtime import AgentTools
        rid,token=self.request()
        tools=AgentTools(self.database.pool,self.user,rid,token,'מחר בחמש עד שבע')
        tools.reference=datetime(2031,1,5,12,tzinfo=timezone.utc)
        partial=tools.dispatch('resolve_temporal_expression',{'day':'מחר','start':'בחמש','end':'שבע'})
        self.assertTrue(partial['clarification_required'])
        rid2,token2=self.request()
        followup=AgentTools(self.database.pool,self.user,rid2,token2,'משש עד שמונה בערב')
        result=followup.dispatch('resolve_temporal_followup',{'temporal_ref':partial['temporal_ref'],'start':'משש','end':'שמונה בערב'})
        self.assertEqual(result['start_time'],'2031-01-06T18:00:00')
        self.assertEqual(result['end_time'],'2031-01-06T20:00:00')

    def test_acceptance_all_seven_actual_tool_preparations(self):
        from agent_runtime import AgentTools
        from agent_contracts import ACTIONS
        vehicle=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        reservation=self.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2031-01-06T10:00:00','2031-01-06T12:00:00','active') RETURNING reservation_ref",(self.uid,vehicle)).fetchone()[0]
        maintenance=self.conn.execute("INSERT INTO vehicle_maintenance(vehicle_id,description,scheduled_date,created_by_user_id) VALUES(%s,'Synthetic','2031-01-06',%s) RETURNING maintenance_ref",(vehicle,self.uid)).fetchone()[0]
        for action in ACTIONS:
            with self.subTest(action=action):
                rid,token=self.request()
                tools=AgentTools(self.database.pool,self.user,rid,token,'2031-01-07 17:00 19:00')
                args={'action':action}
                if action!='cancel_reservation':args['vehicle_ref']=str(self.vehicle)
                if action in ('update_reservation','cancel_reservation'):args['reservation_ref']=str(reservation)
                if action in ('update_maintenance','complete_maintenance','delete_maintenance'):args['maintenance_ref']=str(maintenance)
                if action in ('create_reservation','update_reservation','create_maintenance','update_maintenance'):
                    temporal=tools.dispatch('resolve_temporal_expression',{'day':'2031-01-07','start':'17:00','end':'19:00'})
                    args['temporal_ref']=temporal['temporal_ref']
                if action in ('create_maintenance','update_maintenance'):args['description']='Synthetic replacement'
                proposal=tools.dispatch('prepare_action_proposal',args)
                self.assertEqual(proposal['state'],'pending')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],1)
        self.assertEqual(self.conn.execute('SELECT description,completed FROM vehicle_maintenance WHERE maintenance_ref=%s',(maintenance,)).fetchone(),('Synthetic',False))

    def test_migration_permissions_and_expiry_constraint(self):
        self.assertTrue(self.conn.execute("SELECT relrowsecurity FROM pg_class WHERE oid='chat_action_proposals'::regclass").fetchone()[0])
        for role in ('anon','authenticated'):
            for privilege in ('SELECT','INSERT','UPDATE','DELETE'):
                self.assertFalse(self.conn.execute('SELECT has_table_privilege(%s,%s,%s)',(role,'chat_action_proposals',privilege)).fetchone()[0])
        self.assertTrue(self.conn.execute("SELECT has_table_privilege('service_role','chat_context','SELECT')").fetchone()[0])
        p=self.propose()
        self.assertEqual(self.conn.execute('SELECT extract(epoch FROM expires_at-created_at) FROM chat_action_proposals WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],600)
        with self.assertRaises(self.pg.errors.CheckViolation):
            self.conn.execute("UPDATE chat_action_proposals SET expires_at=created_at+interval '11 minutes' WHERE proposal_id=%s",(p['proposal_id'],))

    def test_transaction_commit_and_retry(self):
        p=self.propose();a=self.decide(p);b=self.decide(p)
        self.assertEqual(a,b);self.assertTrue(a['success'])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],1)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_tool_actions WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],1)

    def test_rollback_after_final_write(self):
        p=self.propose()
        with self.assertRaises(RuntimeError): self.decide(p,True)
        self.assertEqual(self.conn.execute('SELECT status FROM chat_action_proposals WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],'pending')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],0)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_tool_actions WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],0)
        self.assertTrue(self.decide(p)['success'])

    def test_concurrent_confirmation_executes_once(self):
        p=self.propose()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=list(pool.map(lambda _:self.decide(p),range(2)))
        self.assertEqual(a,b)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],1)

    def test_supersession_and_cross_account(self):
        p=self.propose();q=self.propose()
        self.assertEqual(self.conn.execute('SELECT status FROM chat_action_proposals WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],'superseded')
        with self.assertRaises(self.proposals.ProposalError): self.decide(p)
        other=self.User(self.uid+10000,'other',self.family,auth_user_id=str(uuid4()))
        with self.assertRaises(self.proposals.ProposalError): self.proposals.get(self.conn,other,q['proposal_id'])

    def test_account_scoped_cascade_and_context(self):
        p=self.propose()
        self.conn.execute('DELETE FROM conversation_messages WHERE user_id=%s',(self.uid,))
        self.conn.execute('DELETE FROM chat_requests WHERE user_id=%s',(self.uid,))
        self.conn.execute('DELETE FROM users WHERE id=%s',(self.uid,))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],0)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM chat_context WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_expired_proposal_never_mutates(self):
        p=self.propose()
        self.conn.execute("UPDATE chat_action_proposals SET created_at=transaction_timestamp()-interval '11 minutes',expires_at=transaction_timestamp()-interval '1 minute' WHERE proposal_id=%s",(p['proposal_id'],))
        result=self.decide(p)
        self.assertFalse(result['success']);self.assertEqual(result['code'],'PROPOSAL_EXPIRED')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_changed_target_requires_new_proposal(self):
        p=self.propose()
        self.conn.execute("UPDATE vehicles SET display_name='Changed' WHERE vehicle_ref=%s",(self.vehicle,))
        self.assertEqual(self.decide(p)['code'],'TARGET_CHANGED')
        self.assertEqual(self.conn.execute('SELECT status FROM chat_action_proposals WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],'failed')

    def test_stale_revision_and_other_family(self):
        p=self.propose();p['revision']+=1
        with self.assertRaises(self.proposals.ProposalError):self.decide(p)
        other=self.User(self.uid,'Synthetic',self.family+10000,auth_user_id=str(self.auth))
        with self.assertRaises(self.proposals.ProposalError):self.proposals.get(self.conn,other,p['proposal_id'])

    def test_deletion_gate_rejects_pending_deletion(self):
        p=self.propose()
        self.conn.execute('INSERT INTO account_deletion_jobs VALUES(%s)',(self.auth,))
        from deletion_gate import IdentityUnavailable
        with self.assertRaises(IdentityUnavailable): self.decide(p)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_deferred_failure_rolls_back_execution(self):
        p=self.propose()
        self.conn.execute('CREATE TEMP TABLE commit_guard(value int UNIQUE DEFERRABLE INITIALLY DEFERRED)')
        # Use a real deferred constraint on the same transaction as the actual executor.
        from agent_contracts import Decision
        rid,token=self.request()
        from contextlib import closing
        with self.assertRaises(self.pg.errors.UniqueViolation):
            with closing(self.pg.connect(DSN)) as conn, conn.transaction():
                conn.execute('CREATE TEMP TABLE commit_guard(value int UNIQUE DEFERRABLE INITIALLY DEFERRED)')
                self.proposals.scope(conn,self.user)
                self.proposals.execute(conn,self.user,Decision(request_id=uuid4(),proposal_id=p['proposal_id'],revision=p['revision'],decision='approve',protocol='agent-proposals-v1'),rid,token)
                conn.execute('INSERT INTO commit_guard VALUES(1),(1)')
        self.conn.execute('DROP TABLE commit_guard')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],0)
        self.assertEqual(self.conn.execute('SELECT status FROM chat_action_proposals WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0],'pending')
        self.assertTrue(self.decide(p)['success'])

    def test_actual_decision_route_cached_when_disabled(self):
        from agent_api import decision
        from agent_contracts import Decision
        from fastapi import Response,HTTPException
        from unittest.mock import patch
        p=self.propose()
        self.conn.execute("UPDATE chat_requests SET status='completed' WHERE user_id=%s",(self.uid,))
        body=Decision(request_id=uuid4(),proposal_id=p['proposal_id'],revision=p['revision'],decision='approve',protocol='agent-proposals-v1')
        with patch.dict(os.environ,{'SMART_AGENT_ENABLED':'true'}):
            first=decision(body,Response(),self.user)
        with patch.dict(os.environ,{'SMART_AGENT_ENABLED':'false'}):
            self.assertEqual(decision(body,Response(),self.user),first)
            with self.assertRaises(HTTPException): decision(body.model_copy(update={'decision':'cancel'}),Response(),self.user)
            with self.assertRaises(HTTPException): decision(body.model_copy(update={'request_id':uuid4()}),Response(),self.user)
        self.assertTrue(first['action_result']['success'])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],1)

    def test_account_deletion_exclusion_lock_fences_confirmation(self):
        from deletion_gate import lock_identity,IdentityUnavailable
        from threading import Event
        p=self.propose();started=Event()
        def confirm():
            started.set()
            return self.decide(p)
        deletion=self.pg.connect(DSN)
        try:
            lock_identity(deletion,self.auth,exclusive=True)
            deletion.execute('INSERT INTO account_deletion_jobs VALUES(%s)',(self.auth,))
            with ThreadPoolExecutor(max_workers=1) as executor:
                future=executor.submit(confirm);self.assertTrue(started.wait(2))
                deletion.commit()
                with self.assertRaises(IdentityUnavailable):future.result(timeout=10)
        finally:deletion.close()
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],0)

    def test_new_tables_access_with_backend_role(self):
        with self.pg.connect(DSN) as conn:
            conn.execute('SET LOCAL ROLE service_role')
            conn.execute('SELECT count(*) FROM chat_action_proposals').fetchone()
            conn.execute('SELECT count(*) FROM chat_context').fetchone()

    def test_all_maintenance_actions_use_existing_transactional_helpers(self):
        def proposal(action,**fields):
            rid,_=self.request()
            with self.pg.connect(DSN) as conn:
                self.proposals.scope(conn,self.user)
                return self.proposals.prepare(conn,self.user,rid,{'action':action,'vehicle_ref':str(self.vehicle),**fields},self.temporal if 'temporal_ref' in fields else None)
        first=proposal('create_maintenance',temporal_ref=str(uuid4()),description='Synthetic check')
        created=self.decide(first)
        ref=created['record']['maintenance_ref']
        import agent_reads
        listed=agent_reads.maintenance(self.conn,self.user,{'vehicle_ref':self.vehicle})
        self.assertEqual(len(listed['items']),1)
        self.assertTrue(listed['reminder_policy']['delivery_not_guaranteed'])
        changed=proposal('update_maintenance',maintenance_ref=ref,temporal_ref=str(uuid4()),description='Synthetic update')
        self.assertTrue(self.decide(changed)['success'])
        completed=proposal('complete_maintenance',maintenance_ref=ref)
        self.assertTrue(self.decide(completed)['record']['completed'])
        deleted=proposal('delete_maintenance',maintenance_ref=ref)
        self.assertTrue(self.decide(deleted)['success'])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM vehicle_maintenance WHERE maintenance_ref=%s',(ref,)).fetchone()[0],0)
        self.assertEqual(self.decide(deleted)['code'],'DELETE_MAINTENANCE_COMPLETED')

    def test_real_read_queries_page_history_and_aggregate_all_sessions(self):
        import agent_reads
        vehicle=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        start=datetime(2026,1,1,tzinfo=timezone.utc)
        for i in range(65):
            began=start+timedelta(hours=i)
            self.conn.execute("INSERT INTO vehicle_driver_sessions(family_id,vehicle_id,user_id,started_at,ended_at,end_reason,start_event_id,end_event_id) VALUES(%s,%s,%s,%s,%s,'return',%s,%s)",
                (self.family,vehicle,self.uid,began,began+timedelta(minutes=30),uuid4(),uuid4()))
        query={'interval':{'start':start,'end':start+timedelta(days=4)}}
        first=agent_reads.usage(self.conn,self.user,query)
        self.assertEqual(len(first['items']),50);self.assertTrue(first['has_more'])
        second=agent_reads.usage(self.conn,self.user,{**query,'cursor':first['next_cursor']})
        self.assertEqual(len(second['items']),15);self.assertFalse(second['has_more'])
        with self.pg.connect(DSN) as conn:
            self.proposals.scope(conn,self.user)
            stats=agent_reads.usage(conn,self.user,query,aggregate=True)
        self.assertTrue(stats['complete']);self.assertEqual(stats['items'][0]['usage_count'],65)
        self.assertEqual(stats['items'][0]['possession_seconds'],65*1800)
        self.assertIsNotNone(agent_reads.latest_usage(self.conn,self.user,self.vehicle)['item'])
        self.assertEqual(len(agent_reads.vehicles(self.conn,self.user)['items']),1)

    def test_availability_not_limited_to_first_reservation_page(self):
        import agent_reads
        vehicle=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        local=datetime(2031,1,6,10)
        for i in range(70):
            began=local+timedelta(minutes=i)
            self.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,%s,%s,'active')",
                (self.uid,vehicle,began.isoformat(),(began+timedelta(minutes=1)).isoformat()))
        interval={'start':datetime(2031,1,6,8,tzinfo=timezone.utc),'end':datetime(2031,1,6,10,tzinfo=timezone.utc)}
        page=agent_reads.reservations(self.conn,self.user,{'period':'range','interval':interval})
        self.assertEqual(len(page['items']),50);self.assertTrue(page['has_more'])
        result=agent_reads.availability(self.conn,self.user,{'interval':{'start':datetime(2031,1,6,9,9,tzinfo=timezone.utc),'end':datetime(2031,1,6,9,10,tzinfo=timezone.utc)},'vehicle_ref':self.vehicle})
        self.assertTrue(result['complete']);self.assertFalse(result['items'][0]['reservation_available'])

    def test_revise_proposal_preserves_server_owned_time(self):
        from agent_runtime import AgentTools
        p=self.propose();rid,token=self.request()
        tools=AgentTools(self.database.pool,self.user,rid,token,'change vehicle')
        revised=tools.dispatch('revise_action_proposal',{'proposal_ref':p['proposal_id'],'vehicle_ref':str(self.vehicle)})
        self.assertNotEqual(revised['proposal_id'],p['proposal_id'])
        self.assertEqual(revised['presentation']['temporal'],p['presentation']['temporal'])
        self.assertEqual(self.proposals.get(self.conn,self.user,p['proposal_id'])['state'],'superseded')

    def test_bounded_expiry_and_concurrent_preparation(self):
        jobs=[self.request()[0] for _ in range(2)]
        def prepare(rid):
            with self.pg.connect(DSN) as conn:
                self.proposals.scope(conn,self.user)
                return self.proposals.prepare(conn,self.user,rid,{'action':'create_reservation','vehicle_ref':str(self.vehicle),'temporal_ref':str(uuid4())},self.temporal)
        with ThreadPoolExecutor(max_workers=2) as executor:list(executor.map(prepare,jobs))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM chat_action_proposals WHERE user_id=%s AND status='pending'",(self.uid,)).fetchone()[0],1)
        self.conn.execute("UPDATE chat_action_proposals SET created_at=transaction_timestamp()-interval '11 minutes',expires_at=transaction_timestamp()-interval '1 minute' WHERE user_id=%s AND status='pending'",(self.uid,))
        self.assertEqual(len(self.proposals.expire_pending(self.conn,self.user)),1)
        self.assertEqual(len(self.proposals.expire_pending(self.conn,self.user)),0)

    def test_complete_dataset_performance_synthetic_5000_sessions(self):
        import agent_reads,time
        vehicle=self.conn.execute('SELECT id FROM vehicles WHERE vehicle_ref=%s',(self.vehicle,)).fetchone()[0]
        self.conn.execute("""INSERT INTO vehicle_driver_sessions(family_id,vehicle_id,user_id,started_at,ended_at,end_reason)
            SELECT %s,%s,%s,'2026-01-01T00:00:00+00'::timestamptz+n*interval '1 minute',
            '2026-01-01T00:00:00+00'::timestamptz+(n+1)*interval '1 minute','return' FROM generate_series(0,4999) n""",(self.family,vehicle,self.uid))
        began=time.monotonic()
        with self.pg.connect(DSN) as conn:
            result=agent_reads.usage(conn,self.user,{'interval':{'start':datetime(2026,1,1,tzinfo=timezone.utc),'end':datetime(2026,1,5,tzinfo=timezone.utc)}},aggregate=True)
        self.assertTrue(result['complete']);self.assertEqual(result['items'][0]['usage_count'],5000)
        print('Synthetic 5000-session complete aggregate: '+str(round((time.monotonic()-began)*1000))+' ms')

    def test_bounded_context_preserves_only_authorized_references(self):
        from agent_runtime import AgentTools
        rid,token=self.request()
        tools=AgentTools(self.database.pool,self.user,rid,token,'list vehicles')
        result=tools.dispatch('list_vehicles',{})
        self.assertEqual(len(result['items']),1)
        context=self.conn.execute('SELECT context FROM chat_context WHERE user_id=%s AND family_id=%s',(self.uid,self.family)).fetchone()[0]
        self.assertIn({'kind':'vehicle_ref','ref':str(self.vehicle)},context['recent_entities'])
        self.assertNotIn('Synthetic car',str(context))
        self.assertLessEqual(len(context['recent_entities']),32)

    def test_http_requires_authentication_and_structured_decisions(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from agent_api import router
        from auth_service import get_current_user
        app=FastAPI();app.include_router(router)
        with TestClient(app) as client:
            self.assertIn(client.get('/api/chat/agent/capabilities').status_code,(401,403))
            app.dependency_overrides[get_current_user]=lambda:self.user
            self.assertFalse(client.get('/api/chat/agent/capabilities').json()['enabled'])
            body={'request_id':str(uuid4()),'proposal_id':str(uuid4()),'revision':1,'protocol':'agent-proposals-v1','decision':'yes'}
            self.assertEqual(client.post('/api/chat/agent/decisions',json=body).status_code,422)
            self.assertEqual(client.post('/api/chat/agent/decisions',json={**body,'decision':'approve','user_id':999}).status_code,422)
            self.assertEqual(client.get('/api/chat/agent/proposals').status_code,200)


    def test_committed_evidence_restricts_parent_deletion_and_survives_rollback(self):
        p=self.propose();result=self.decide(p)
        origin=self.conn.execute('SELECT origin_request_id FROM chat_action_proposals WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0]
        for table,column,value in [('chat_action_proposals','proposal_id',p['proposal_id']),('chat_requests','id',origin)]:
            with self.assertRaises(self.pg.errors.ForeignKeyViolation):
                with self.pg.connect(DSN) as conn:
                    conn.execute('DELETE FROM '+table+' WHERE '+column+'=%s',(value,))
            self.assertEqual(self.decide(p),result)
        with self.assertRaises(RuntimeError):
            with self.pg.connect(DSN) as conn:
                conn.execute('DELETE FROM chat_tool_actions WHERE proposal_id=%s',(p['proposal_id'],))
                conn.execute('DELETE FROM chat_requests WHERE id=%s',(origin,))
                raise RuntimeError('rollback after explicit ledger cleanup')
        self.assertEqual(self.decide(p),result)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM reservations WHERE user_id=%s',(self.uid,)).fetchone()[0],1)


    def test_effective_privileges_after_broad_default_grants(self):
        privileges=['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']
        if int(self.conn.execute("SELECT current_setting('server_version_num')").fetchone()[0])>=170000:
            privileges.append('MAINTAIN')
        for table in ('chat_action_proposals','chat_context'):
            for role in ('anon','authenticated','service_role'):
                for privilege in privileges:
                    expected=role=='service_role' and privilege in ('SELECT','INSERT','UPDATE','DELETE')
                    with self.subTest(table=table,role=role,privilege=privilege):
                        actual=self.conn.execute('SELECT has_table_privilege(%s,%s,%s)',(role,table,privilege)).fetchone()[0]
                        self.assertEqual(actual,expected)
            public=self.conn.execute("SELECT count(*) FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a WHERE c.oid=%s::regclass AND a.grantee=0",(table,)).fetchone()[0]
            self.assertEqual(public,0)
        with self.pg.connect(DSN) as conn:
            conn.execute('SET LOCAL ROLE service_role')
            with self.assertRaises(self.pg.errors.InsufficientPrivilege):
                conn.execute('TRUNCATE chat_context')

if __name__=='__main__':unittest.main()
