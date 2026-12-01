"""Frozen synthetic Gemini calendar sequence; real PostgreSQL, no provider calls."""
import json
from pathlib import Path
import unittest
from datetime import datetime
import test_agent_provider_regressions as frozen

CAPTURE = json.loads(Path(__file__).with_name('agent_calendar_capture.json').read_text(encoding='utf-8'))


@unittest.skipUnless(frozen.ENABLED, 'Explicit disposable PostgreSQL opt-in required')
class CalendarContinuationTests(unittest.TestCase):
    setUpClass = classmethod(frozen.CapturedProviderTests.setUpClass.__func__)
    tearDownClass = classmethod(frozen.CapturedProviderTests.tearDownClass.__func__)
    setUp = frozen.CapturedProviderTests.setUp
    tools = frozen.CapturedProviderTests.tools
    dispatch = frozen.CapturedProviderTests.dispatch
    product = frozen.CapturedProviderTests.product

    def begin(self, action='create_maintenance', message=None, args=None, reference=None):
        first=CAPTURE['turns'][0]
        result=self.dispatch(self.tools(message or first['message'],reference or first['reference']),
                             'prepare_'+action,first['arguments'] if args is None else args)
        self.assertEqual(result['code'],'WEEKDAY_DATE_CONFLICT',result)
        return result

    def follow(self, message='בחרתי יום ראשון 06/12/2026', args=None, action='create_maintenance', reference=None):
        return self.dispatch(self.tools(message,reference or CAPTURE['turns'][1]['reference']),
                             'prepare_'+action, CAPTURE['turns'][1]['arguments'] if args is None else args)

    def assert_proposal(self,p,day='2026-12-06'):
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.assertEqual(p['presentation']['details']['scheduled_date'],day)
        self.assertEqual(p['presentation']['details']['description'],'החלפת שמן')

    def test_offered_and_different_dates_flags_and_omissions(self):
        for message,day in (('בחרתי יום ראשון 06/12/2026','2026-12-06'),
                            ('בחרתי יום חמישי 03/12/2026','2026-12-03'),
                            ('יום ראשון','2026-12-06'),('יום חמישי','2026-12-03'),
                            ('2026-12-06','2026-12-06'),('בחרתי 08/12/2026','2026-12-08')):
            for redundant in (False,True):
                for flag in (None,True):
                    with self.subTest(message=message,redundant=redundant,flag=flag):
                        self.begin();args={'date_expression':day}
                        if redundant:args.update(vehicle='יונדאי',description='החלפת שמן')
                        if flag is not None:args['continue_pending']=flag
                        self.assert_proposal(self.follow(message,args),day)

    def test_no_authoritative_date_before_choice(self):
        self.begin()
        context=self.tools('status').context['pending_business']
        self.assertNotIn('temporal',context)
        self.assertNotIn('date_expression',context['fields'])
        self.assertEqual(context['calendar_conflict']['reference_at'],CAPTURE['turns'][0]['reference'])
        self.assertEqual(context['vehicle_ref'],str(self.t.vehicle))

    def test_false_flag_does_not_reuse_evidence(self):
        self.begin()
        p=self.follow(args={**CAPTURE['turns'][1]['arguments'],'continue_pending':False})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED')

    def test_ambiguous_and_contradictory_reply(self):
        for text in ('בחרתי יום חמישי 06/12/2026','בחרתי 06/12/2026 או 08/12/2026','בחרתי אולי ראשון או חמישי','06/12/2026'):
            self.begin();self.assertNotEqual(self.follow(text).get('code'),'PROPOSAL_PERSISTED')

    def test_invented_replacements_rejected(self):
        for extra in ({'vehicle':'מזדה'},{'description':'טיפול בלמים'},{'date_expression':'2026-12-08'}):
            self.begin()
            p=self.follow(args={**CAPTURE['turns'][1]['arguments'],**extra})
            self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED')

    def test_user_supported_replacements(self):
        ref=self.t.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'מזדה') RETURNING vehicle_ref",(self.t.family,)).fetchone()[0]
        self.begin()
        p=self.follow('בחרתי 06/12/2026 טיפול בלמים למזדה',{'date_expression':'06/12/2026','description':'טיפול בלמים','vehicle':'מזדה'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.assertEqual(p['presentation']['details']['description'],'טיפול בלמים')
        self.assertEqual(p['presentation']['details']['vehicle_ref'],str(ref))

    def test_retired_and_renamed_vehicle(self):
        self.begin()
        self.t.conn.execute('UPDATE vehicles SET retired_at=clock_timestamp() WHERE id=%s',(self.vid,))
        self.assertNotEqual(self.follow().get('code'),'PROPOSAL_PERSISTED')
        self.t.conn.execute('UPDATE vehicles SET retired_at=NULL WHERE id=%s',(self.vid,))
        self.begin()
        self.t.conn.execute("UPDATE vehicles SET display_name='מזדה' WHERE id=%s",(self.vid,))
        self.assertNotEqual(self.follow().get('code'),'PROPOSAL_PERSISTED')

    def test_changed_permissions(self):
        self.begin()
        self.t.conn.execute('UPDATE families SET created_by_user_id=NULL WHERE id=%s',(self.t.family,))
        self.assertEqual(self.follow()['code'],'PERMISSION_DENIED')

    def test_other_account_and_family(self):
        self.begin();other=self.fixture();other.setUp()
        from agent_runtime import AgentTools
        rid,token=other.request()
        tools=AgentTools(self.t.database.pool,other.user,rid,token,CAPTURE['turns'][1]['message'])
        tools.reference=datetime.fromisoformat(CAPTURE['turns'][1]['reference'])
        self.assertNotEqual(self.dispatch(tools,'prepare_create_maintenance',CAPTURE['turns'][1]['arguments']).get('code'),'PROPOSAL_PERSISTED')

    def test_topic_switch_and_unrelated_dated_text(self):
        self.begin()
        self.tools('איך משתמשים בקארפליי?').dispatch('lookup_support',{'query':'CarPlay'})
        self.assertNotEqual(self.follow().get('code'),'PROPOSAL_PERSISTED')
        self.begin()
        self.assertNotEqual(self.follow('מה מזג האוויר ב 06/12/2026').get('code'),'PROPOSAL_PERSISTED')

    def test_stale_incompatible_and_future_context(self):
        for ref in ('2026-12-01T17:22:45+00:00','2026-12-01T15:22:45+00:00'):
            self.begin();self.assertNotEqual(self.follow(reference=ref).get('code'),'PROPOSAL_PERSISTED')
        self.begin()
        self.assertNotEqual(self.follow(action='update_maintenance',args={'continue_pending':True,'date_expression':'06/12/2026'}).get('code'),'PROPOSAL_PERSISTED')

    def test_original_clock_across_midnight(self):
        self.begin(reference='2026-12-01T21:59:00+00:00')
        p=self.follow('בחרתי מחר',{'date_expression':'מחר'},reference='2026-12-01T22:01:00+00:00')
        self.assert_proposal(p,'2026-12-02')

    def test_reservation_retains_clock_range(self):
        self.begin('create_reservation','תזמין לי את היונדאי ביום חמישי בתאריך 06/12/2026 בין 17:00-19:00',
                   {'vehicle':'יונדאי','date_expression':'2026-12-06','time_expression':'17:00-19:00'})
        p=self.follow(args={'date_expression':'06/12/2026'},action='create_reservation')
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.assertEqual(p['presentation']['details']['start_time'],'2026-12-06T17:00:00')
        self.assertEqual(p['presentation']['details']['end_time'],'2026-12-06T19:00:00')

    def test_target_revalidation(self):
        self.begin('update_maintenance','שנה החלפת שמן ליום חמישי בתאריך 06/12/2026',
                   {'target':'החלפת שמן','date_expression':'2026-12-06'})
        self.t.conn.execute("UPDATE vehicle_maintenance SET scheduled_date='2026-12-03' WHERE maintenance_ref=%s",(self.maintenance,))
        p=self.follow(args={'date_expression':'06/12/2026'},action='update_maintenance')
        self.assertEqual(p['code'],'TARGET_CHANGED',p)

    def test_all_seven_paths_unresolved_never_propose(self):
        from agent_workflow import FIELDS
        before=self.product()
        for action in FIELDS:
            self.begin(action,args={})
        self.assertEqual(self.product(),before)
        self.assertEqual(self.t.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.t.uid,)).fetchone()[0],0)

    def test_all_seven_paths_resolution_stays_preparation_only(self):
        from agent_workflow import FIELDS
        self.t.conn.execute("UPDATE vehicle_maintenance SET scheduled_date='2026-12-06' WHERE maintenance_ref=%s",(self.maintenance,))
        self.t.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2026-12-06T13:00:00','2026-12-06T14:00:00','active')",(self.t.uid,self.vid))
        before=self.product()
        for action in FIELDS:
            with self.subTest(action=action):
                args={'vehicle':'יונדאי'}
                text='יונדאי ביום חמישי בתאריך 06/12/2026'
                if 'maintenance' in action:
                    text+=' החלפת שמן'
                    args['description' if action=='create_maintenance' else 'target']='החלפת שמן'
                if action in ('create_reservation','update_reservation'):
                    text+=' 17:00-19:00';args['time_expression']='17:00-19:00'
                if action=='cancel_reservation':args={'target':'יונדאי'}
                self.begin(action,text,args)
                slot='target_date_expression' if action in ('cancel_reservation','complete_maintenance','delete_maintenance') else 'date_expression'
                p=self.follow(action=action,args={slot:'06/12/2026'})
                self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
                self.assertEqual(self.product(),before)

    def test_scope_marker_cannot_be_reused_for_other_owner(self):
        self.begin()
        self.t.conn.execute("UPDATE chat_context SET context=jsonb_set(context,'{pending_business,calendar_conflict,user_id}',to_jsonb(999999)) WHERE user_id=%s",(self.t.uid,))
        self.assertNotEqual(self.follow().get('code'),'PROPOSAL_PERSISTED')

    def test_exact_provider_two_turn_sequence(self):
        before = self.product()
        first, second = CAPTURE['turns']
        result = self.dispatch(self.tools(first['message'], first['reference']), first['tool'], first['arguments'])
        self.assertEqual(result['code'], 'WEEKDAY_DATE_CONFLICT')
        self.assertEqual(self.product(), before)
        self.assertEqual(self.t.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s', (self.t.uid,)).fetchone()[0], 0)
        result = self.dispatch(self.tools(second['message'], second['reference']), second['tool'], second['arguments'])
        self.assertEqual(result.get('code'), 'PROPOSAL_PERSISTED', result)
        details = result['presentation']['details']
        self.assertEqual(details['vehicle_ref'], str(self.t.vehicle))
        self.assertEqual(details['description'], 'החלפת שמן')
        self.assertEqual(details['scheduled_date'], '2026-12-06')
        self.assertEqual(self.product(), before)
