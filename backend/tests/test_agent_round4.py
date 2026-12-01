"""AGENT-61–65 product tests. All arguments below are SYNTHETIC variants.

Physical provider arguments were not captured. No private request IDs or user
records are replayed here. Existing captured A–H fixtures are separate and frozen.
"""
import itertools
import unittest
from unittest.mock import patch, Mock
from datetime import datetime, timezone
import test_agent_provider_regressions as frozen


@unittest.skipUnless(frozen.ENABLED, 'Explicit disposable PostgreSQL opt-in required')
class Round4Tests(unittest.TestCase):
    setUpClass = classmethod(frozen.CapturedProviderTests.setUpClass.__func__)
    tearDownClass = classmethod(frozen.CapturedProviderTests.tearDownClass.__func__)
    setUp = frozen.CapturedProviderTests.setUp
    tools = frozen.CapturedProviderTests.tools
    dispatch = frozen.CapturedProviderTests.dispatch
    product = frozen.CapturedProviderTests.product
    reservation = frozen.CapturedProviderTests.reservation

    def call(self, action, message, args):
        return self.dispatch(self.tools(message), 'prepare_' + action, args)

    def approve(self, p):
        with patch('reservation_rules.local_now', return_value=datetime(2026,12,1,12)):
            r = self.t.decide(p)
        self.assertTrue(r['success'], r)
        return r

    def lifecycle(self):
        p=self.call('create_reservation','תזמין לי את היונדאי למחר בין 17:00 ל 19:00',
                    {'vehicle':'יונדאי','date_expression':'מחר','time_expression':'17:00-19:00'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p);self.approve(p)
        p=self.call('update_reservation','תשנה את ההזמנה שלי למחר לשמונה עד עשר בערב',
                    {'date_expression':'מחר','time_expression':'20:00-22:00'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p);self.approve(p)
        return p['presentation']['details']['reservation_ref']

    def test_61_lifecycle_context_target(self):
        ref=self.lifecycle()
        p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר',
                    {'target':'ההזמנה של יונדאי למחר','target_date_expression':'מחר'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.assertEqual(p['presentation']['details']['reservation_ref'],ref)
        self.approve(p)
        self.assertEqual(self.t.conn.execute('SELECT status FROM reservations WHERE reservation_ref=%s',(ref,)).fetchone()[0],'cancelled')

    def test_61_generic_equivalent_targets(self):
        self.reservation()
        for target in ('הזמנה שלי מחר','ההזמנה למחר','my reservation tomorrow',None):
            with self.subTest(target=target):
                args={'target_date_expression':'מחר'}
                if target: args['target']=target
                p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר',args)
                self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_61_unverified_name_not_unique_candidate_bypass(self):
        self.reservation()
        for target in ('מזדה','יונדאי','הזמנה של דני','ההזמנה שלי היום'):
            with self.subTest(target=target):
                p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר',{'target':target,'target_date_expression':'מחר'})
                self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_61_just_updated_reference(self):
        ref=self.lifecycle()
        p=self.call('cancel_reservation','תבטל את ההזמנה שעדכנו עכשיו',{'target':'יונדאי'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.assertEqual(p['presentation']['details']['reservation_ref'],ref)

    def test_62_combination_matrix(self):
        for vehicle,day,hours,flag in itertools.product(
                (None,'יונדאי'),(None,'מחר','2026-12-02'),
                ('משש עד שמונה בערב','18:00-20:00','6:00 PM - 8:00 PM'),(None,True)):
            with self.subTest(vehicle=vehicle,day=day,hours=hours,flag=flag):
                first=self.call('create_reservation','תזמין לי את הרכב למחר',{'date_expression':'מחר'})
                self.assertEqual(first['code'],'MISSING_TIME_RANGE')
                args={'time_expression':hours}
                if vehicle:args['vehicle']=vehicle
                if day:args['date_expression']=day
                if flag is not None:args['continue_pending']=flag
                p=self.call('create_reservation','משש עד שמונה בערב',args)
                self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
                self.assertEqual(p['presentation']['details']['start_time'],'2026-12-02T18:00:00')

    def test_62_negative_continuations(self):
        for extra in ({'vehicle':'מזדה'},{'date_expression':'2026-12-03'}, {'continue_pending':False}, {'vehicle_ref':str(self.t.vehicle)}):
            self.call('create_reservation','תזמין לי את הרכב למחר',{'date_expression':'מחר'})
            p=self.call('create_reservation','משש עד שמונה בערב',{'time_expression':'18:00-20:00',**extra})
            self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_62_retired_and_changed_vehicle(self):
        self.call('create_reservation','תזמין לי את הרכב למחר',{'date_expression':'מחר'})
        self.t.conn.execute('UPDATE vehicles SET retired_at=clock_timestamp() WHERE id=%s',(self.vid,))
        p=self.call('create_reservation','משש עד שמונה בערב',{'vehicle':'יונדאי','time_expression':'18:00-20:00'})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_63_conversation_support_distinction(self):
        answers=[]
        for message in ('איך אני מגדיר זיהוי אוטומטי של הרכב לאייפון?', 'מה אם אני משתמש בקארפליי?',
                        'ומה אם אין לי?', 'איך משתמשים בבלוטות?', 'ואיך זה באנדרואיד?'):
            tools=self.tools(message)
            result=tools.dispatch('lookup_support',{'query':'זיהוי אוטומטי','platform':'ios'})
            from agent_response import grounded
            answers.append(grounded(tools,''))
            self.assertTrue(result.get('workflow_terminal'),'Do not pay for rendering discarded by Backend')
        self.assertEqual(len(set(answers)),5,answers)
        self.assertIn('CarPlay',answers[1]);self.assertIn('Bluetooth',answers[2]);self.assertIn('Android',answers[-1])

    def test_64_connector_omitted_by_model(self):
        messages=('תוסיף לי טיפול החלפת שמן ליונדאי ביום חמישי בתאריך 06/12/2026',
                  'הוסף החלפת שמן בתאריך 06/12/2026 ביום חמישי',
                  'הוסף החלפת שמן ביום חמישי, בתאריך 06/12/2026',
                  'Add oil service on Thursday on 2026-12-06',
                  'Add oil service tomorrow, Thursday')
        for message in messages:
            with self.subTest(message=message):
                p=self.call('create_maintenance',message,{'description':'oil service' if message.startswith('Add') else 'החלפת שמן',
                       'date_expression':'tomorrow' if 'tomorrow' in message else '2026-12-06'})
                self.assertEqual(p.get('code'),'WEEKDAY_DATE_CONFLICT',p)
                self.assertFalse(self.tools('status').proposals)
        p=self.call('create_maintenance','בחרתי יום ראשון 06/12/2026 לטיפול החלפת שמן',
                    {'date_expression':'06/12/2026','description':'החלפת שמן'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.assertEqual(p['presentation']['details']['scheduled_date'],'2026-12-06')

    def test_64_target_and_replacement_dates_are_distinct(self):
        p=self.call('update_maintenance','שנה את החלפת שמן מיום רביעי 02/12/2026 ליום חמישי 03/12/2026',
                    {'target':'החלפת שמן','target_date_expression':'02/12/2026','date_expression':'03/12/2026'})
        self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_65_capabilities_authoritative(self):
        for message in ('איזה פעולות אתה יכול לבצע בשבילי ומה אני יכול לעשות רק דרך האפליקציה',
                        'What can you do and what requires the app?'):
            tools=self.tools(message);p=tools.dispatch('conversation_reply',{'kind':'unsupported'})
            text=p['clarification']
            self.assertIn('TAKE',text);self.assertIn('RETURN',text)
            self.assertTrue('אישור' in text or 'approval' in text)
            self.assertTrue('ביטול' in text or 'cancel' in text)
            self.assertTrue('טיפול' in text or 'maintenance' in text)
            self.assertTrue('היסטורי' in text or 'history' in text)

    def test_F_topic_switch_remains_safe(self):
        self.call('create_reservation','תזמין לי את הרכב למחר',{'date_expression':'מחר'})
        self.tools('מה מצב הרכבים?').dispatch('read_information',{})
        p=self.call('create_reservation','משש עד שמונה בערב',{'continue_pending':True,'time_expression':'18:00-20:00'})
        self.assertEqual(p['code'],'INVALID_CONTINUATION')
