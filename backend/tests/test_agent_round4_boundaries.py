"""Synthetic conversation/provider boundary tests. No paid/network calls."""
import unittest
import json
from unittest.mock import Mock,patch
from datetime import datetime
import test_agent_round4 as base
import test_agent_provider_regressions as frozen


@unittest.skipUnless(frozen.ENABLED,'Explicit disposable PostgreSQL opt-in required')
class BoundaryTests(unittest.TestCase):
    setUpClass=classmethod(base.Round4Tests.setUpClass.__func__)
    tearDownClass=classmethod(base.Round4Tests.tearDownClass.__func__)
    setUp=base.Round4Tests.setUp
    tools=base.Round4Tests.tools
    dispatch=base.Round4Tests.dispatch
    call=base.Round4Tests.call
    approve=base.Round4Tests.approve
    lifecycle=base.Round4Tests.lifecycle
    product=base.Round4Tests.product
    reservation=base.Round4Tests.reservation

    def model_turn(self,message,name,args,history):
        from google.genai import types
        from tests.test_family_isolation import load_ai_service
        response=types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role='model',parts=[types.Part(function_call=types.FunctionCall(name=name,args=args),thought_signature=b'synthetic')]))])
        model=Mock();model.generate_content.return_value=response
        service=load_ai_service(self.t.database,model);tools=self.tools(message)
        with patch('reservation_rules.local_now',return_value=datetime(2026,12,1,12)):
            reply=service.generate_agent_response(message,self.t.user,history,Mock(side_effect=AssertionError('Direct execution forbidden')),agent_tools=tools)
        self.assertEqual(model.generate_content.call_count,1)
        history.extend([('user',message),('assistant',reply)])
        return tools.outcomes[-1][1],reply,len(json.dumps(model.generate_content.call_args.kwargs,ensure_ascii=False,default=str).encode())

    def test_mocked_lifecycle_preserves_conversation_and_executes_separately(self):
        history=[]
        turns=[('תזמין לי את היונדאי למחר בין חמש לשבע בערב','create_reservation',{'vehicle':'יונדאי','date_expression':'מחר','time_expression':'17:00-19:00'}),
               ('תשנה את ההזמנה שלי למחר לשמונה עד עשר בערב','update_reservation',{'date_expression':'מחר','time_expression':'20:00-22:00'}),
               ('תבטל את ההזמנה שלי למחר','cancel_reservation',{'target':'הזמנה של יונדאי מחר'})]
        for message,action,args in turns:
            before=self.product();p,_,size=self.model_turn(message,'prepare_'+action,args,history)
            self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p);self.assertEqual(before,self.product())
            self.approve(p);self.assertLess(size,48000)
        self.assertEqual(len(history),6)
        self.assertEqual(self.t.conn.execute('SELECT status FROM reservations WHERE user_id=%s',(self.t.uid,)).fetchone()[0],'cancelled')

    def test_mocked_hours_and_support_sequences(self):
        history=[]
        p,_,_=self.model_turn('תזמין לי את הרכב למחר','prepare_create_reservation',{'date_expression':'מחר'},history)
        self.assertEqual(p['code'],'MISSING_TIME_RANGE')
        p,_,_=self.model_turn('משש עד שמונה בערב','prepare_create_reservation',{'vehicle':'יונדאי','date_expression':'2026-12-02','time_expression':'6:00 PM - 8:00 PM'},history)
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        answers=[];sizes=[]
        for message in ('איך מגדירים זיהוי אוטומטי באייפון?','מה אם משתמשים בקארפליי?','ומה אם אין לי?','ומה לגבי Bluetooth?','ואיך באנדרואיד?'):
            _,reply,size=self.model_turn(message,'lookup_support',{'query':message},history);answers.append(reply);sizes.append(size)
        self.assertEqual(len(set(answers)),5);self.assertLess(max(sizes),48000)
        print('Synthetic support one-call request bytes:',sizes)

    def test_context_receipt_needs_commit_and_unchanged_target(self):
        ref=self.lifecycle()
        self.t.conn.execute("UPDATE reservations SET start_time='2026-12-02T21:00:00' WHERE reservation_ref=%s",(ref,))
        p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר',{'target':'יונדאי'})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED')

    def test_unapproved_proposal_not_context_authority(self):
        self.reservation()
        self.call('update_reservation','שנה למחר בין 20:00 ל 22:00',{'date_expression':'מחר','time_expression':'20:00 ל 22:00'})
        p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר',{'target':'יונדאי'})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED')

    def test_generic_output_cannot_erase_explicit_vehicle(self):
        self.reservation()
        for args in ({},{'target':'ההזמנה'}):
            p=self.call('cancel_reservation','תבטל את ההזמנה של מזדה למחר',args)
            self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED')

    def test_general_and_ambiguous_reservations(self):
        self.t.conn.execute("INSERT INTO reservations(user_id,start_time,end_time,status) VALUES(%s,'2026-12-02T17:00:00','2026-12-02T19:00:00','active')",(self.t.uid,))
        p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר',{'target':'my reservation tomorrow'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.reservation()
        p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר',{'target':'my reservation tomorrow'})
        self.assertEqual(p.get('code'),'AMBIGUOUS_TARGET',p)

    def test_support_validation_and_context_switch(self):
        for query in (None,False,'', 'x'*4001):
            p=self.tools('איך משתמשים בקארפליי?').dispatch('lookup_support',{'query':query})
            self.assertEqual(p.get('code'),'INVALID_TOOL_ARGUMENTS')
        self.lifecycle()
        self.tools('איך משתמשים בקארפליי?').dispatch('lookup_support',{'query':'CarPlay'})
        p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר',{'target':'יונדאי'})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED')

    def test_no_cross_family_receipt_or_continuation(self):
        self.lifecycle()
        other=self.fixture();other.setUp()
        from agent_runtime import AgentTools
        rid,token=other.request();tools=AgentTools(self.t.database.pool,other.user,rid,token,'תבטל את ההזמנה שלי למחר')
        tools.reference=datetime.fromisoformat('2026-12-01T12:00:00+00:00')
        self.assertNotEqual(self.dispatch(tools,'prepare_cancel_reservation',{'target':'יונדאי'}) .get('code'),'PROPOSAL_PERSISTED')

    def test_renamed_anchor_and_wrong_action_rejected(self):
        self.call('create_reservation','תזמין לי את הרכב למחר',{'date_expression':'מחר'})
        self.t.conn.execute("UPDATE vehicles SET display_name='שם חדש' WHERE id=%s",(self.vid,))
        p=self.call('create_reservation','משש עד שמונה בערב',{'vehicle':'יונדאי','time_expression':'18:00-20:00'})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED')
        p=self.call('update_maintenance','משש עד שמונה בערב',{'continue_pending':True})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED')

    def test_current_date_without_new_reference_clock(self):
        self.call('create_reservation','תזמין לי את הרכב למחר',{'date_expression':'מחר'})
        tools=self.tools('משש עד שמונה בערב','2026-12-02T12:00:00+00:00')
        p=self.dispatch(tools,'prepare_create_reservation',{'vehicle':'יונדאי','date_expression':'מחר','time_expression':'18:00-20:00'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.assertEqual(p['presentation']['details']['start_time'],'2026-12-02T18:00:00')

    def test_temporal_contradictions_all_seven_paths(self):
        from agent_workflow import FIELDS
        for action in FIELDS:
            p=self.call(action,'ביום חמישי בתאריך 06/12/2026',{})
            self.assertEqual(p.get('code'),'WEEKDAY_DATE_CONFLICT',p)
        self.assertEqual(self.t.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.t.uid,)).fetchone()[0],0)

    def test_capabilities_then_role_denial(self):
        history=[]
        _,reply,_=self.model_turn('What can you do?','conversation_reply',{'kind':'capabilities'},history)
        self.assertIn('approval',reply)
        self.t.conn.execute('UPDATE families SET created_by_user_id=NULL WHERE id=%s',(self.t.family,))
        p,reply,_=self.model_turn('מחק החלפת שמן','prepare_delete_maintenance',{'target':'החלפת שמן'},history)
        self.assertEqual(p['code'],'PERMISSION_DENIED');self.assertIn('יוצר',reply) if 'יוצר' in reply else self.assertIn('יצר',reply)


class SupportTests(unittest.TestCase):
    def test_calendar_roles_and_uncertain_association(self):
        from agent_time import validate_operation_calendar,TemporalClarification
        from datetime import timezone
        now=datetime(2026,12,1,12,tzinfo=timezone.utc)
        for message,action in (
            ('Move maintenance from Wednesday 2026-12-02 to Thursday 2026-12-03','update_maintenance'),
            ('מ 06/12/2026 עד 07/12/2026','create_reservation')):
            validate_operation_calendar(message,now,action)
        for message in ('הוסף טיפול ביום חמישי עבור החלפת שמן בתאריך 06/12/2026',
                        'הוסף טיפול בתאריך 06/12/2026 או בתאריך 07/12/2026'):
            with self.assertRaises(TemporalClarification): validate_operation_calendar(message,now,'create_maintenance')

    def test_platform_topics_exclusions_and_no_external_content(self):
        from agent_support import lookup
        for language in ('איך משתמשים ב','How do I use '):
            a=lookup(language+'CarPlay',platform='ios');b=lookup(language+'Bluetooth',platform='ios')
            self.assertNotEqual(a['answer'],b['answer']);self.assertEqual(a['items'],[])
            self.assertTrue(a['support_url'].endswith('/support'))
        self.assertIn('Android',lookup('Android CarPlay',platform='ios')['answer'])

    def test_capability_contract_and_natural_variations(self):
        from agent_capabilities import requested,explain,OPERATIONS
        from agent_contracts import ACTIONS
        self.assertEqual(set(OPERATIONS),set(ACTIONS))
        for text in ('אילו פעולות אפשר לבצע?','במה תוכל לעזור?','What could you do?','מה אפשר לעשות רק באפליקציה?'):
            self.assertTrue(requested(text),text);self.assertIn('RETURN',explain(text))
