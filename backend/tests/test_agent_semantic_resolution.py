"""Synthetic AGENT-66–71 product requirements, not historical provider payloads.

Real application dispatch and disposable PostgreSQL; no provider calls.
Assertions freeze product intent before the semantic implementation.
"""
import unittest
from test_agent_round4 import Round4Tests
import test_agent_provider_regressions as frozen


@unittest.skipUnless(frozen.ENABLED, 'Explicit disposable PostgreSQL opt-in required')
class SemanticProductTests(unittest.TestCase):
    setUpClass = classmethod(frozen.CapturedProviderTests.setUpClass.__func__)
    tearDownClass = classmethod(frozen.CapturedProviderTests.tearDownClass.__func__)
    setUp = frozen.CapturedProviderTests.setUp
    tools = frozen.CapturedProviderTests.tools
    dispatch = frozen.CapturedProviderTests.dispatch
    product = frozen.CapturedProviderTests.product
    reservation = frozen.CapturedProviderTests.reservation
    call = Round4Tests.call
    approve = Round4Tests.approve

    def propose(self, action, message, args):
        before = self.product()
        p = self.call(action, message, args)
        self.assertEqual(self.product(), before, 'Preparation must not mutate product records')
        self.assertEqual(p.get('code'), 'PROPOSAL_PERSISTED', p)
        return p['presentation']['details']

    def second_reservation(self):
        return self.t.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2026-12-02T20:00:00','2026-12-02T22:00:00','active') RETURNING reservation_ref", (self.t.uid, self.vid)).fetchone()[0]

    def test_66_contextual_noon(self):
        d = self.propose('create_reservation', 'תזמין לי את הרכב למחר בין עשר לשתים עשרה בבוקר',
                         {'changes': {'date': 'מחר', 'start_time': '10:00', 'end_time': '12:00'}})
        self.assertEqual(d['start_time'], '2026-12-02T10:00:00')
        self.assertEqual(d['end_time'], '2026-12-02T12:00:00')

    def test_67_choices_preserve_replacement(self):
        first = self.reservation(); self.second_reservation()
        p = self.call('update_reservation', 'תשנה את ההזמנה שלי למחר לשעות 14:00 עד 16:00',
                      {'target': {'date': 'מחר'}, 'changes': {'start_time': '14:00', 'end_time': '16:00'}})
        self.assertTrue(p.get('clarification_required'), p)
        for label in ('17:00', '19:00', '20:00', '22:00'):
            self.assertIn(label, p.get('clarification', ''))
        d = self.propose('update_reservation', 'הראשונה', {})
        self.assertEqual(d['reservation_ref'], str(first))
        self.assertEqual(d['start_time'], '2026-12-02T14:00:00')
        self.assertEqual(d['end_time'], '2026-12-02T16:00:00')

    def test_68_old_and_new_intervals(self):
        first = self.reservation(); self.second_reservation()
        d = self.propose('update_reservation', 'תשנה את ההזמנה שלי מחר בשעות 17:00 עד 19:00 לשעות 14:00 עד 16:00',
                         {'target': {'date': 'מחר', 'start_time': '17:00', 'end_time': '19:00'},
                          'changes': {'start_time': '14:00', 'end_time': '16:00'}})
        self.assertEqual(d['reservation_ref'], str(first))
        self.assertEqual(d['start_time'], '2026-12-02T14:00:00')

    def test_69_cancel_by_interval(self):
        first = self.reservation(); self.second_reservation()
        d = self.propose('cancel_reservation', 'תבטל את ההזמנה שלי למחר בשעות חמש עד שבע בערב',
                         {'target': {'date': 'מחר', 'start_time': '17:00', 'end_time': '19:00'}})
        self.assertEqual(d['reservation_ref'], str(first))

    def test_70_equivalent_date_representation(self):
        d = self.propose('update_maintenance', 'תשנה את התאריך של טיפול החלפת השמן של היונדאי ליום שני הקרוב',
                         {'target': {'title_hint': 'החלפת שמן', 'vehicle_hint': 'יונדאי'},
                          'changes': {'date': '2026-12-07T00:00:00'}})
        self.assertEqual(d['maintenance_ref'], str(self.maintenance))
        self.assertEqual(d['scheduled_date'], '2026-12-07')

    def test_71_typo_requires_selection(self):
        before = self.product()
        p = self.call('complete_maintenance', 'סמן את טיפול החלפת שנן כבוצע',
                      {'target': {'title_hint': 'החלפת שנן'}})
        self.assertTrue(p.get('clarification_required'), p)
        self.assertIn('החלפת שמן', p.get('clarification', ''))
        self.assertNotIn('proposal_id', p)
        self.assertEqual(self.product(), before)
        d = self.propose('complete_maintenance', '1', {})
        self.assertEqual(d['maintenance_ref'], str(self.maintenance))

    def test_control_legacy_success(self):
        d = self.propose('create_reservation', 'תזמין לי את הרכב למחר בין חמש לשבע בערב',
                         {'date_expression': 'מחר', 'time_expression': '17:00-19:00'})
        self.assertEqual(d['start_time'], '2026-12-02T17:00:00')

    def test_66_legacy_representation_same_product(self):
        d = self.propose('create_reservation', 'תזמין לי את הרכב למחר בין עשר לשתים עשרה בבוקר',
                         {'date_expression': 'מחר', 'time_expression': '10:00-12:00'})
        self.assertEqual(d['end_time'], '2026-12-02T12:00:00')

    def test_67_legacy_ambiguity_displays_actual_choices(self):
        self.reservation(); self.second_reservation()
        p = self.call('update_reservation', 'תשנה את ההזמנה שלי למחר לשעות 14:00 עד 16:00',
                      {'target_date_expression': 'מחר', 'time_expression': '14:00-16:00'})
        self.assertIn('17:00', p.get('clarification', ''))
        self.assertIn('20:00', p.get('clarification', ''))

    def test_71_legacy_typo_offers_record(self):
        p = self.call('complete_maintenance', 'סמן את טיפול החלפת שנן כבוצע', {'target': 'החלפת שנן'})
        self.assertIn('החלפת שמן', p.get('clarification', ''))
        self.assertNotIn('proposal_id', p)

    def ambiguous(self, action='update_reservation'):
        first=self.reservation();second=self.second_reservation()
        args={'target':{'date':'מחר'}}
        if action=='update_reservation':args['changes']={'start_time':'14:00','end_time':'16:00'}
        message='תשנה את ההזמנה שלי למחר לשעות 14:00 עד 16:00' if action=='update_reservation' else 'תבטל את ההזמנה שלי למחר'
        p=self.call(action,message,args)
        self.assertEqual(p['code'],'AMBIGUOUS_TARGET',p)
        return first,second

    def test_selection_number_cancellation(self):
        _,second=self.ambiguous('cancel_reservation')
        d=self.propose('cancel_reservation','2',{})
        self.assertEqual(d['reservation_ref'],str(second))

    def test_selection_natural_clock(self):
        first,_=self.ambiguous()
        d=self.propose('update_reservation','זאת של חמש',{})
        self.assertEqual(d['reservation_ref'],str(first))

    def test_selection_natural_evening_clock(self):
        _,second=self.ambiguous()
        d=self.propose('update_reservation','ההזמנה של שמונה בערב',{})
        self.assertEqual(d['reservation_ref'],str(second))

    def test_forged_handle_never_selects(self):
        self.ambiguous()
        p=self.call('update_reservation','1',{'selection':{'handle':'invented'}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_model_handle_without_user_selection(self):
        self.ambiguous()
        state=self.t.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.t.uid,)).fetchone()[0]
        handle=state['pending_business']['candidates'][0]['handle']
        p=self.call('update_reservation','שלום',{'selection':{'handle':handle}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_changed_target_fingerprint(self):
        first,_=self.ambiguous()
        self.t.conn.execute("UPDATE reservations SET start_time='2026-12-02T16:00:00' WHERE reservation_ref=%s",(first,))
        p=self.call('update_reservation','1',{})
        self.assertEqual(p.get('code'),'TARGET_CHANGED',p)

    def test_expired_choice_cannot_become_unqualified_action(self):
        self.ambiguous('cancel_reservation')
        p=self.dispatch(self.tools('1','2026-12-01T12:10:00+00:00'),'prepare_cancel_reservation',{})
        self.assertEqual(p.get('code'),'INVALID_CONTINUATION',p)

    def test_topic_switch_invalidates_choice(self):
        self.ambiguous()
        self.dispatch(self.tools('שלום'),'conversation_reply',{'kind':'greeting'})
        p=self.call('update_reservation','1',{})
        self.assertEqual(p.get('code'),'INVALID_CONTINUATION',p)

    def test_wrong_interval_role_never_proposes(self):
        self.reservation()
        p=self.call('update_reservation','תשנה את ההזמנה שלי מחר בשעות 17:00 עד 19:00 לשעות 14:00 עד 16:00',
                    {'target':{'date':'מחר','start_time':'14:00','end_time':'16:00'},
                     'changes':{'start_time':'17:00','end_time':'19:00'}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_omitted_target_clocks_cannot_broaden_selection(self):
        first=self.reservation();self.second_reservation()
        d=self.propose('cancel_reservation','תבטל את ההזמנה שלי למחר בשעות חמש עד שבע בערב',{'target':{'date':'מחר'}})
        self.assertEqual(d['reservation_ref'],str(first))

    def test_same_revision_and_expiry_preserved_on_ambiguous_reply(self):
        self.ambiguous()
        self.t.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2026-12-02T05:00:00','2026-12-02T07:00:00','active')",(self.t.uid,self.vid))
        self.call('update_reservation','תשנה את ההזמנה שלי למחר לשעות 14:00 עד 16:00',
                  {'target':{'date':'מחר'},'changes':{'start_time':'14:00','end_time':'16:00'}})
        old=self.t.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.t.uid,)).fetchone()[0]['pending_business']
        p=self.call('update_reservation','זאת של חמש',{})
        self.assertEqual(p['code'],'AMBIGUOUS_TARGET')
        new=self.t.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.t.uid,)).fetchone()[0]['pending_business']
        self.assertEqual(old['expires_at'],new['expires_at'])
        self.assertEqual(old['fields'],new['fields'])

    def test_typo_rejection_does_not_create_proposal(self):
        self.call('complete_maintenance','סמן את טיפול החלפת שנן כבוצע',{'target':{'title_hint':'החלפת שנן'}})
        p=self.call('complete_maintenance','לא',{})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        self.assertNotIn('pending_business',self.t.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.t.uid,)).fetchone()[0])

    def test_duplicate_typo_candidates_require_choice(self):
        self.t.conn.execute("INSERT INTO vehicle_maintenance(vehicle_id,description,scheduled_date,created_by_user_id) VALUES(%s,'החלפת שמן','2026-12-03',%s)",(self.vid,self.t.uid))
        p=self.call('complete_maintenance','סמן טיפול החלפת שנן כבוצע',{'target':{'title_hint':'החלפת שנן'}})
        self.assertIn('1.',p['clarification']);self.assertIn('2.',p['clarification'])
        self.assertNotIn('proposal_id',p)

    def test_new_description_is_not_autocorrected(self):
        p=self.call('create_maintenance','תוסיף החלפת שנן למחר',{'changes':{'description':'החלפת שמן','date':'מחר'}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_no_match_does_not_offer_unrelated_title(self):
        p=self.call('complete_maintenance','סמן החלפת צמיגים כבוצע',{'target':{'title_hint':'החלפת צמיגים'}})
        self.assertNotIn('החלפת שמן',p['clarification'])
        self.assertNotIn('proposal_id',p)

    def test_model_corrected_typo_still_requires_selection(self):
        p=self.call('complete_maintenance','סמן החלפת שנן כבוצע',{'target':{'title_hint':'החלפת שמן'}})
        self.assertIn('החלפת שמן',p['clarification'])
        self.assertNotIn('proposal_id',p)

    def test_candidate_list_over_limit_requires_narrowing(self):
        for day in range(2,9):
            self.t.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,%s,%s,'active')",
                                (self.t.uid,self.vid,f'2026-12-{day:02}T17:00:00',f'2026-12-{day:02}T19:00:00'))
        p=self.call('cancel_reservation','תבטל את ההזמנה שלי',{'target':{}})
        self.assertIn('לצמצם',p['clarification']);self.assertNotIn('1.',p['clarification'])

    def test_candidate_scope_not_exposed_to_model(self):
        self.ambiguous()
        state=self.tools('1').prompt_context()['conversation_context']['pending_business']
        for key in ('owner','family','target_ref','target_snapshot','vehicle_ref'):
            self.assertNotIn(key,state)
        self.assertTrue(all(set(x)=={'handle','label'} for x in state['candidates']))

    def test_multiple_vehicles_select_without_repeating_changes(self):
        other=self.t.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'מזדה') RETURNING vehicle_ref",(self.t.family,)).fetchone()[0]
        p=self.call('create_reservation','תזמין רכב למחר בין 17:00 ל19:00',
                    {'changes':{'date':'מחר','start_time':'17:00','end_time':'19:00'}})
        self.assertEqual(p['code'],'AMBIGUOUS_VEHICLE',p)
        self.assertIn('יונדאי',p['clarification']);self.assertIn('מזדה',p['clarification'])
        d=self.propose('create_reservation','2',{})
        self.assertEqual(d['vehicle_ref'],str(other))
        self.assertEqual(d['end_time'],'2026-12-02T19:00:00')

    def test_semantic_missing_hours_continuation(self):
        p=self.call('create_reservation','תזמין לי את הרכב למחר',{'changes':{'date':'מחר'}})
        self.assertEqual(p['code'],'MISSING_TIME_RANGE')
        d=self.propose('create_reservation','בין תשע לאחת עשרה בבוקר',
                       {'changes':{'start_time':'09:00','end_time':'11:00','date':'2026-12-02'}})
        self.assertEqual(d['start_time'],'2026-12-02T09:00:00')

    def test_semantic_malformed_redundancy_recovers_original(self):
        d=self.propose('create_reservation','תזמין לי את הרכב למחר בין 17:00 ל19:00',
                       {'changes':{'date':'not-a-date','start_time':'not-a-clock','end_time':'19:00'}})
        self.assertEqual(d['start_time'],'2026-12-02T17:00:00')

    def test_semantic_calendar_contradiction_and_resolution(self):
        p=self.call('create_maintenance','תוסיף החלפת שמן ביום חמישי בתאריך 06/12/2026',
                    {'changes':{'description':'החלפת שמן','date':'2026-12-06'}})
        self.assertEqual(p['code'],'WEEKDAY_DATE_CONFLICT',p)
        d=self.propose('create_maintenance','בחרתי יום ראשון 06/12/2026',{'changes':{'date':'2026-12-06'}})
        self.assertEqual(d['description'],'החלפת שמן')
        self.assertEqual(d['scheduled_date'],'2026-12-06')

    def test_explicit_overnight(self):
        d=self.propose('create_reservation','תזמין למחר בין 23:00 עד 01:00 עד מחרתיים',
                       {'changes':{'date':'מחר','start_time':'23:00','end_time':'01:00','end_date':'מחרתיים'}})
        self.assertEqual(d['start_time'],'2026-12-02T23:00:00')
        self.assertEqual(d['end_time'],'2026-12-03T01:00:00')

    def test_duration(self):
        d=self.propose('create_reservation','תזמין למחר לשעתיים החל מ17:00',
                       {'changes':{'date':'מחר','start_time':'17:00','duration':'שעתיים'}})
        self.assertEqual(d['end_time'],'2026-12-02T19:00:00')

    def test_permission_change_after_offer(self):
        self.call('complete_maintenance','סמן החלפת שנן כבוצע',{'target':{'title_hint':'החלפת שנן'}})
        self.t.conn.execute('UPDATE families SET created_by_user_id=NULL WHERE id=%s',(self.t.family,))
        p=self.call('complete_maintenance','1',{})
        self.assertEqual(p['code'],'PERMISSION_DENIED',p)
        state=self.t.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.t.uid,)).fetchone()[0]
        self.assertNotIn('pending_business',state)

    def test_other_family_handle_rejected(self):
        self.ambiguous()
        state=self.t.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.t.uid,)).fetchone()[0]['pending_business']
        state['family']+=100
        from psycopg.types.json import Jsonb
        self.t.conn.execute('UPDATE chat_context SET context=%s WHERE user_id=%s',(Jsonb({'pending_business':state}),self.t.uid))
        p=self.call('update_reservation','1',{})
        self.assertEqual(p['code'],'INVALID_CONTINUATION',p)

    def test_all_seven_semantic_execution_paths(self):
        from datetime import datetime
        from unittest.mock import patch
        sequence=[
            ('create_reservation','תזמין למחר בין 17:00 עד19:00',{'changes':{'date':'מחר','start_time':'17:00','end_time':'19:00'}}),
            ('update_reservation','תשנה את ההזמנה למחר לשעות 20:00 עד 22:00',{'target':{'date':'מחר'},'changes':{'start_time':'20:00','end_time':'22:00'}}),
            ('cancel_reservation','תבטל את ההזמנה שלי למחר',{'target':{'date':'מחר'}}),
            ('create_maintenance','תוסיף בדיקה שנתית למחר',{'changes':{'description':'בדיקה שנתית','date':'מחר'}}),
            ('update_maintenance','תשנה את בדיקה שנתית למחרתיים',{'target':{'title_hint':'בדיקה שנתית'},'changes':{'date':'מחרתיים'}}),
            ('complete_maintenance','סמן בדיקה שנתית כבוצע',{'target':{'title_hint':'בדיקה שנתית'}}),
            ('delete_maintenance','מחק בדיקה שנתית',{'target':{'title_hint':'בדיקה שנתית'}})]
        for action,message,args in sequence:
            with self.subTest(action=action):
                before=self.product()
                p=self.call(action,message,args)
                self.assertEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
                self.assertEqual(before,self.product())
                with patch('reservation_rules.local_now',return_value=datetime(2026,12,1,12)):
                    result=self.t.decide(p)
                self.assertTrue(result['success'],result)

    def test_omitted_explicit_wrong_vehicle_not_sole_fallback(self):
        p=self.call('create_reservation','תזמין לי את הרכב מזדה למחר בין 17:00 ל19:00',
                    {'changes':{'date':'מחר','start_time':'17:00','end_time':'19:00'}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_omitted_maintenance_title_not_unqualified_mutation(self):
        p=self.call('complete_maintenance','סמן החלפת צמיגים כבוצע',{'target':{}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_expired_proposal_lifetime_unchanged(self):
        p=self.call('create_reservation','תזמין למחר בין 17:00 עד 19:00',
                    {'changes':{'date':'מחר','start_time':'17:00','end_time':'19:00'}})
        self.assertEqual(p['code'],'PROPOSAL_PERSISTED')
        seconds=self.t.conn.execute('SELECT extract(epoch FROM expires_at-created_at) FROM chat_action_proposals WHERE proposal_id=%s',(p['proposal_id'],)).fetchone()[0]
        self.assertEqual(seconds,600)

    def test_source_evidence_cannot_reassign_old_interval(self):
        self.reservation()
        p=self.call('update_reservation','תשנה את ההזמנה שלי מחר בשעות 17:00 עד 19:00 לשעות 14:00 עד 16:00',
                    {'target':{'date':'מחר'},'changes':{'start_time':'14:00','end_time':'16:00'},
                     'evidence':{'changes.start_time':'17:00'}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_wrong_target_date_role_rejected(self):
        self.reservation()
        p=self.call('update_reservation','תשנה את ההזמנה שלי מחר לתאריך מחרתיים',
                    {'target':{'date':'מחרתיים'},'changes':{'date':'מחר'}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)

    def test_new_target_date_preserves_clocks(self):
        first=self.reservation()
        d=self.propose('update_reservation','תשנה את ההזמנה שלי מחר לתאריך מחרתיים',
                       {'target':{'date':'מחר'},'changes':{'date':'מחרתיים'}})
        self.assertEqual(d['reservation_ref'],str(first))
        self.assertEqual(d['start_time'],'2026-12-03T17:00:00')
        self.assertEqual(d['end_time'],'2026-12-03T19:00:00')

    def test_mocked_semantic_conversation_calls(self):
        from test_agent_round4_boundaries import BoundaryTests
        history=[]
        self.reservation();self.second_reservation()
        p,reply,size=BoundaryTests.model_turn(self,'תשנה את ההזמנה שלי למחר לשעות 14:00 עד 16:00',
            'prepare_update_reservation',{'target':{'date':'מחר'},'changes':{'start_time':'14:00','end_time':'16:00'}},history)
        self.assertEqual(p['code'],'AMBIGUOUS_TARGET')
        self.assertIn('17:00',reply)
        p,reply,size2=BoundaryTests.model_turn(self,'1','prepare_update_reservation',{},history)
        self.assertEqual(p['code'],'PROPOSAL_PERSISTED',p)
        self.assertEqual(p['presentation']['details']['start_time'],'2026-12-02T14:00:00')
        self.approve(p)  # No model object is involved in structured execution.
        self.assertLess(size,32768);self.assertLess(size2,32768)

    def test_final_deadline_rolls_back_proposal(self):
        from unittest.mock import patch
        before=self.product()
        with patch('agent_workflow.monotonic',side_effect=[0,0,4]):
            p=self.call('create_reservation','תזמין למחר בין 17:00 עד 19:00',
                        {'changes':{'date':'מחר','start_time':'17:00','end_time':'19:00'}})
        self.assertEqual(p['code'],'COMPLETE_DATASET_LIMIT_EXCEEDED',p)
        self.assertEqual(before,self.product())
        self.assertEqual(self.t.conn.execute('SELECT count(*) FROM chat_action_proposals WHERE user_id=%s',(self.t.uid,)).fetchone()[0],0)

    def test_other_owner_reservation_not_a_candidate(self):
        from uuid import uuid4
        other=self.t.conn.execute("INSERT INTO users(auth_user_id,family_id,name) VALUES(NULL,%s,'Other synthetic') RETURNING id",(self.t.family,)).fetchone()[0]
        self.t.conn.execute("INSERT INTO reservations(user_id,vehicle_id,start_time,end_time,status) VALUES(%s,%s,'2026-12-02T17:00:00','2026-12-02T19:00:00','active')",(other,self.vid))
        p=self.call('cancel_reservation','תבטל את ההזמנה שלי למחר בין 17:00 עד 19:00',
                    {'target':{'date':'מחר','start_time':'17:00','end_time':'19:00'}})
        self.assertEqual(p['code'],'TARGET_UNAVAILABLE',p)

    def test_old_context_version_cannot_select(self):
        self.ambiguous()
        self.t.conn.execute("UPDATE chat_context SET context=jsonb_set(context,'{pending_business,version}','1') WHERE user_id=%s",(self.t.uid,))
        p=self.call('update_reservation','1',{})
        self.assertEqual(p['code'],'INVALID_CONTINUATION',p)

    def test_rejected_model_field_preserves_verified_draft(self):
        self.call('create_reservation','תזמין לי את הרכב למחר',{'changes':{'date':'מחר'}})
        p=self.call('create_reservation','בין 17:00 עד 19:00',{'changes':{'date':'2026-12-03','start_time':'17:00','end_time':'19:00'}})
        self.assertNotEqual(p.get('code'),'PROPOSAL_PERSISTED',p)
        state=self.t.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.t.uid,)).fetchone()[0]['pending_business']
        self.assertEqual(state['temporal']['date'],'2026-12-02')

    def test_multiple_typo_suggestions_narrow_then_choose(self):
        vid=self.t.conn.execute("INSERT INTO vehicles(family_id,display_name) VALUES(%s,'מזדה') RETURNING id",(self.t.family,)).fetchone()[0]
        self.t.conn.execute("INSERT INTO vehicle_maintenance(vehicle_id,description,scheduled_date,created_by_user_id) VALUES(%s,'החלפת שמן','2026-12-02',%s)",(vid,self.t.uid))
        p=self.call('complete_maintenance','סמן החלפת שנן כבוצע',{'target':{'title_hint':'החלפת שנן'}})
        self.assertIn('יונדאי',p['clarification']);self.assertIn('מזדה',p['clarification'])
        p=self.call('complete_maintenance','ביונדאי',{'target':{'vehicle_hint':'יונדאי'}})
        self.assertNotIn('proposal_id',p)
        self.assertIn('יונדאי',p['clarification']);self.assertNotIn('מזדה',p['clarification'])
        d=self.propose('complete_maintenance','1',{})
        self.assertEqual(d['maintenance_ref'],str(self.maintenance))

    def test_semantic_conflict_alternatives_preserve_duration(self):
        self.reservation()
        p=self.call('create_reservation','תזמין למחר בין 17:00 עד 19:00',
                    {'changes':{'date':'מחר','start_time':'17:00','end_time':'19:00'}})
        self.assertEqual(p['code'],'RESERVATION_CONFLICT',p)
        state=self.t.conn.execute('SELECT context FROM chat_context WHERE user_id=%s',(self.t.uid,)).fetchone()[0]['pending_business']
        from datetime import datetime
        self.assertTrue(state['alternatives'])
        for a,b in state['alternatives']:
            self.assertEqual((datetime.fromisoformat(b)-datetime.fromisoformat(a)).total_seconds(),7200)

    def test_selected_record_moved_outside_filter_is_stale(self):
        first,_=self.ambiguous()
        self.t.conn.execute("UPDATE reservations SET start_time='2026-12-03T17:00:00',end_time='2026-12-03T19:00:00' WHERE reservation_ref=%s",(first,))
        p=self.call('update_reservation','1',{})
        self.assertEqual(p['code'],'TARGET_CHANGED',p)


class SemanticTemporalTests(unittest.TestCase):
    def test_range_matrix(self):
        from agent_time import resolve_business_time
        from datetime import datetime
        cases=[('עשר לשתים עשרה בבוקר','10:00','12:00'),
               ('עשר לשתיים עשרה בבוקר','10:00','12:00'),
               ('תשע לאחת עשרה בבוקר','09:00','11:00'),
               ('אחת עשרה וחצי לשתיים עשרה בבוקר','11:30','12:00'),
               ('חמש לשבע בערב','17:00','19:00'),
               ('עשרים ואחת לעשרים ושלוש','21:00','23:00'),
               ('17:00 עד 19:00 בערב','17:00','19:00'),
               ('אחת לשלוש בלילה','01:00','03:00'),
               ('noon to two in the afternoon','12:00','14:00'),
               ('10:00 AM to 12:00 PM','10:00','12:00')]
        for reference in ('2026-12-01T12:00:00+00:00','2026-06-01T05:00:00+00:00'):
            for phrase,start,end in cases:
                with self.subTest(reference=reference,phrase=phrase):
                    result=resolve_business_time(phrase,datetime.fromisoformat(reference),time_expression=phrase,retained={'date':'2026-12-02'})
                    self.assertEqual(result['start_time'][11:16],start)
                    self.assertEqual(result['end_time'][11:16],end)

    def test_explicit_midnight_is_not_noon(self):
        from agent_time import resolve_business_time,TemporalClarification
        from datetime import datetime
        for phrase in ('10:00 AM to 12:00 AM','עשר בבוקר עד חצות'):
            with self.subTest(phrase=phrase),self.assertRaises(TemporalClarification):
                resolve_business_time(phrase,datetime.fromisoformat('2026-12-01T12:00:00+00:00'),time_expression=phrase,retained={'date':'2026-12-02'})

    def test_deterministic_typo_bounds(self):
        from agent_clarification import approximate
        self.assertTrue(approximate('החלפת שנן','החלפת שמן'))
        self.assertFalse(approximate('החלפת צמיגים','החלפת שמן'))
        self.assertFalse(approximate('אב','אג'))

    def test_spoken_duration_forms(self):
        from agent_time import resolve_business_time
        from datetime import datetime
        for expression in ('two hours starting at 5:00 PM','5:00 PM for two hours','17:00 למשך שלוש שעות'):
            with self.subTest(expression=expression):
                result=resolve_business_time(expression,datetime.fromisoformat('2026-12-01T12:00:00+00:00'),
                                             time_expression=expression,retained={'date':'2026-12-02'})
                self.assertEqual(result['start_time'],'2026-12-02T17:00:00')
                self.assertEqual(result['end_time'],'2026-12-02T'+('20' if 'שלוש' in expression else '19')+':00:00')
