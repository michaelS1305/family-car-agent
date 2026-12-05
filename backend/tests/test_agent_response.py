"""Presentation-only regression tests, using synthetic authoritative data."""
import copy
import unittest
from datetime import date, datetime, timezone
from agent_response import (render, day, interval, duration, choice_label, choice_question,
                            decision_text, vehicle_choice_text, COMPLETIONS, EVENTS, CATEGORIES)
from agent_proposals import presentation_text

REF = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)


class AgentResponseTests(unittest.TestCase):
    def test_vehicle_choices_identify_active_not_available_cars(self):
        choices=[{'handle':'private-1','label':'יונדאי · מספר רישוי 1234567'},
                 {'handle':'private-2','label':'יונדאי · מספר רישוי 7654321'}]
        text=vehicle_choice_text(choices,missing=True)
        self.assertIn('לא מצאתי',text)
        self.assertIn('1. יונדאי · מספר רישוי 1234567',text)
        self.assertIn('2. יונדאי · מספר רישוי 7654321',text)
        self.assertNotIn('private',text);self.assertNotIn('פנוי',text)
        self.assertIn('להעביר את ההזמנה',vehicle_choice_text(choices,replacement=True))
        self.assertIn('השתנתה',vehicle_choice_text(choices,changed=True))

    def test_empty_vehicle_choices_do_not_ask_to_choose(self):
        text=vehicle_choice_text([],missing=True)
        self.assertIn('אין כרגע רכבים פעילים',text)
        self.assertNotIn('?',text);self.assertNotIn('1.',text)

    def test_dates_keep_wall_time_and_convert_aware_instants(self):
        self.assertEqual(day(date(2026, 12, 5), REF), 'יום שבת, 05/12')
        self.assertIn('2031', day('2031-01-06', REF))
        self.assertIn('2026', day('2026-12-05'))
        self.assertIn('14:00 ל־16:00', interval('2026-12-05T14:00:00', '2026-12-05T16:00:00', REF))
        self.assertIn('14:00 ל־16:00', interval('2026-12-05T12:00:00Z', '2026-12-05T14:00:00Z', REF))
        self.assertIn('15:00 ל־17:00', interval('2026-07-05T12:00:00Z', '2026-07-05T14:00:00Z', REF))

    def test_cross_midnight_and_year_are_explicit(self):
        text = interval('2026-12-05T23:00:00', '2026-12-06T01:00:00', REF)
        for part in ('05/12', '06/12', '23:00', '01:00'): self.assertIn(part, text)
        text = interval('2026-12-31T23:00:00', '2027-01-01T01:00:00', REF)
        self.assertIn('2026', text); self.assertIn('2027', text)

    def test_vehicle_values_and_unknowns(self):
        for status, label in [('available', 'פנוי'), ('in_use', 'בשימוש'), ('new-private-code', 'המצב אינו ידוע')]:
            text = render('vehicles', {'items': [{'display_name': 'יונדאי', 'status': status, 'vehicle_ref': 'secret-handle'}]}, REF)
            self.assertIn(label, text); self.assertNotIn(status, text); self.assertNotIn('secret-handle', text)
        for category, label in CATEGORIES.items():
            self.assertIn(label, render('vehicles', {'items': [{'category': category}]}, REF))

    def test_vehicle_identifying_details_preserved(self):
        text = render('vehicles', {'items': [{'display_name': 'רכב בדיקה', 'status': 'in_use',
            'current_driver': 'דנה', 'manufacturer': 'יצרן', 'model': 'דגם', 'license_plate': '1234567'}]}, REF)
        for part in ('רכב בדיקה', 'דנה', 'יצרן', 'דגם', '12-345-67'): self.assertIn(part, text)

    def test_single_multiple_and_empty(self):
        row = {'display_name': 'יונדאי', 'status': 'available'}
        self.assertNotIn('1.', render('vehicles', {'items': [row]}, REF))
        self.assertIn('2.', render('vehicles', {'items': [row, row]}, REF))
        for action in ('vehicles', 'reservations', 'maintenance', 'family', 'history', 'statistics', 'availability'):
            text = render(action, {'items': []}, REF)
            self.assertTrue(text)
            if action != 'history': self.assertNotIn('רשומות', text)
            self.assertNotIn('זמן נהיגה', text)
        self.assertIn('לא נמצא אירוע', render('latest_event', {'item': None}, REF))

    def test_reservation_and_maintenance_are_not_raw(self):
        row = {'vehicle': 'יונדאי', 'member': 'דנה', 'start_time': '2026-12-05T14:00:00',
               'end_time': '2026-12-05T16:00:00', 'status': 'cancelled'}
        text = render('reservations', {'items': [row]}, REF)
        for value in ('יונדאי', 'דנה', 'מבוטלת', 'יום שבת, 05/12', '14:00 ל־16:00'): self.assertIn(value, text)
        self.assertNotIn('2026-', text)
        for completed, expected in [(True, 'בוצע'), (False, 'טרם בוצע'), (None, 'אינו ידוע')]:
            text = render('maintenance', {'items': [{'description': 'החלפת שמן', 'scheduled_date': date(2026,12,5), 'completed': completed}]}, REF)
            self.assertIn(expected, text); self.assertNotIn(str(completed), text)
            self.assertIn('נקבע ל', text)  # Scheduled date is never presented as completion date.

    def test_choice_labels_preserve_identity_and_explicit_choice(self):
        for action in ('update_reservation', 'cancel_reservation'):
            label = choice_label(action, ('private-id', '2026-12-05T14:00:00', '2026-12-05T16:00:00'), 'יונדאי', REF)
            self.assertIn('יונדאי', label); self.assertIn('14:00', label); self.assertNotIn('private-id', label)
            self.assertTrue(choice_question(action).endswith('?'))
        for action in ('update_maintenance', 'delete_maintenance', 'complete_maintenance'):
            label = choice_label(action, ('private-id', 'החלפת שמן', date(2026,12,5), False), 'יונדאי', REF)
            self.assertIn('יונדאי', label); self.assertIn('טרם בוצע', label); self.assertNotIn('False', label)
            self.assertTrue(choice_question(action).endswith('?'))

    def test_availability_nested_ranges_and_partial_alternatives(self):
        row = {'name': 'יונדאי', 'reservation_available': False,
               'free_intervals': [('2026-12-05T12:00:00Z', '2026-12-05T14:00:00Z')],
               'suggested_intervals': [('2026-12-05T12:00:00Z', '2026-12-05T13:00:00Z')],
               'alternatives_has_more': True}
        text = render('availability', {'items': [row]}, REF)
        for part in ('לא פנוי להזמנה', '14:00 ל־16:00', '14:00 ל־15:00', 'נוספים', 'ולא על מועד החזרת'): self.assertIn(part, text)
        for part in ('2026-', "('", 'False'): self.assertNotIn(part, text)
        row['suggested_intervals'] = list(row['free_intervals'])
        self.assertEqual(render('availability', {'items': [row]}, REF).count('14:00 ל־16:00'), 1)

    def test_family_permissions_are_preserved(self):
        result = {'name': 'בדיקה', 'home_address': 'כתובת סינתטית', 'members': [
            {'name': 'דנה', 'role': 'הורה', 'is_current_user': True, 'permissions': ['צפייה', 'ניהול טיפולים']}]}
        text = render('family', result, REF)
        for value in ('בדיקה', 'כתובת סינתטית', 'דנה', 'הורה', 'צפייה', 'ניהול טיפולים'): self.assertIn(value, text)

    def test_history_and_all_event_types(self):
        for code, label in EVENTS.items():
            text = render('latest_event', {'item': {'event_type': code, 'vehicle': 'יונדאי', 'member': 'דנה', 'occurred_at': REF}}, REF)
            self.assertIn(label, text); self.assertNotIn(code, text)
        row = {'vehicle_name': 'יונדאי', 'member_name': 'דנה', 'started_at': REF, 'ended_at': None}
        self.assertIn('טרם נרשם', render('history', {'items': [row]}, REF))
        row.update(ended_at=REF, end_reason='handover')
        self.assertIn('העברת רכב', render('history', {'items': [row]}, REF))

    def test_statistics_durations_rankings_and_open_sessions(self):
        row = {'name': 'יונדאי', 'period': '2026-12-01', 'usage_count': 1, 'possession_seconds': 3660,
               'average_completed_seconds': 1830.5, 'open_count': 2, 'provisional_seconds': 60,
               'usage_count_rank': 1, 'possession_seconds_rank': 2}
        text = render('statistics', {'items': [row]}, REF)
        for part in ('החזקה רשומה אחת', 'שעה ו־דקה', 'כ־30 דקות', 'שטרם הסתיימו: 2', 'דירוג לפי מספר החזקות: 1'): self.assertIn(part, text)
        self.assertEqual(duration(0), '0 שניות')
        self.assertEqual(duration(None), 'לא ידוע')

    def test_no_mutation_of_authoritative_result_and_no_handle_leak(self):
        result = {'items': [{'name': 'רכב', 'vehicle_ref': 'internal', 'reservation_available': True}], 'has_more': True}
        original = copy.deepcopy(result)
        text = render('availability', result, REF)
        self.assertEqual(result, original); self.assertNotIn('internal', text); self.assertIn('להציג עוד', text)

    def test_no_partial_success_on_missing_or_oversized_results(self):
        self.assertNotIn('secret', render('statistics', {'complete': False, 'items': [{'name': 'secret'}]}, REF))
        with self.assertRaisesRegex(ValueError, 'COMPLETE_DATASET_LIMIT_EXCEEDED'):
            render('vehicles', {'items': [{'display_name': 'x'*1000}]*20}, REF)

    def test_action_completion_never_overrides_failed_or_duplicate_state(self):
        for action, expected in COMPLETIONS.items():
            self.assertEqual(decision_text('completed', True, {'completion_text': expected}), expected)
            self.assertIn('כבר בוצעה', decision_text('completed', False, {'completion_text': expected}))
            for state in ('failed', 'expired', 'cancelled', 'executing'):
                self.assertNotEqual(decision_text(state, False, {'completion_text': expected}), expected)

    def test_all_seven_approval_presentations_preserve_data(self):
        for action in COMPLETIONS:
            args = {'start_time': '2031-01-06T17:00:00', 'end_time': '2031-01-07T01:00:00'} if 'reservation' in action else {'scheduled_date': '2031-01-06', 'description': 'טיפול בדיקה'}
            target = {'vehicle': ['private-id', 'רכב בדיקה']}
            before = copy.deepcopy((args, target))
            p = presentation_text(action, args, target, None)
            self.assertEqual((args, target), before)
            self.assertEqual(p['completion_text'], COMPLETIONS[action])
            self.assertIn('רכב בדיקה', '\n'.join(p['lines']))
            self.assertNotIn('private-id', str(p)); self.assertNotIn('2031-', str(p))


if __name__ == '__main__': unittest.main()
