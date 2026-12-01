"""Frozen synthetic Gemini calendar sequence; real PostgreSQL, no provider calls."""
import json
from pathlib import Path
import unittest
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
