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
