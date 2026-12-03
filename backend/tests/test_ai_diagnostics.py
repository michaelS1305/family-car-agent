import unittest
from uuid import uuid4
from agent_diagnostics import event


class DiagnosticTests(unittest.TestCase):
    def test_metadata_only_and_invalid_identifiers_omitted(self):
        with self.assertLogs('fca.agent.lifecycle',level='INFO') as logs:
            event('context','saved',request_id='private-token',count='private payload')
        self.assertNotIn('private',str(logs.output))
        self.assertNotIn('request_id',str(logs.output))
    def test_valid_correlation_and_safe_numbers(self):
        key=uuid4()
        with self.assertLogs('fca.agent.lifecycle',level='INFO') as logs:
            event('provider','completed',request_id=key,elapsed_ms=12)
        self.assertIn(str(key),str(logs.output));self.assertIn('12',str(logs.output))
    def test_unknown_events_are_not_serialized(self):
        with self.assertNoLogs('fca.agent.lifecycle'):
            event('secret-message','completed')
