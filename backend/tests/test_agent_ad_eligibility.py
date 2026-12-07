"""No network: exercise real interpretation and chat finalization boundaries."""
import json
import os
import sys
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

import ai_service
from agent_result import AgentResponse
from agent_runtime import AgentTools
from test_chat_service import load_chat_service


def interpreted(name='vehicles', arguments=None, outcome=None):
    tools = AgentTools.__new__(AgentTools)
    tools.request_id = 'synthetic'
    tools.prompt_context = lambda: {}
    if outcome is not None:
        tools.dispatch = Mock(return_value=outcome)
    response = SimpleNamespace(status='completed', output=[SimpleNamespace(
        type='function_call', name=name, arguments=json.dumps(arguments or {}))])
    # Validation failures in real dispatch return before any DB access.
    with patch.dict(os.environ, {'FCA_ENVIRONMENT': 'development'}, clear=True), \
         patch.dict(sys.modules, {'chat_service': load_chat_service()}):
        return ai_service.generate_agent_response('synthetic', SimpleNamespace(family_id=10), [],
            provider_call=lambda *a, **k: response, agent_tools=tools)


def process_answer(chat, user, request_id, rid, answer, finalize):
    """Real orchestration; replace admission/provider IO, optionally real finalizer."""
    tools = Mock(proposals=[])
    with ExitStack() as stack:
        # Deferred imports must resolve to this isolated service instance too.
        stack.enter_context(patch.dict(sys.modules, {'chat_service': chat}))
        stack.enter_context(patch.dict(os.environ, {'SMART_AGENT_ENABLED': 'true'}))
        stack.enter_context(patch.object(chat, '_claim_request', return_value={'outcome': 'claimed', 'id': rid}))
        stack.enter_context(patch.object(chat, '_get_completed_action', return_value=None))
        stack.enter_context(patch.object(chat, '_load_model_history', return_value=[]))
        stack.enter_context(patch.object(chat, '_renew_lease'))
        stack.enter_context(patch('agent_proposals.scope'))
        stack.enter_context(patch('agent_runtime.AgentTools', return_value=tools))
        stack.enter_context(patch.object(chat, 'generate_agent_response', return_value=answer))
        stack.enter_context(patch.object(chat, '_finalize_request', side_effect=finalize))
        stack.enter_context(patch.object(chat, 'pool', MagicMock()))
        chat.pool.connection.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
        return chat.process_chat_message(request_id, 'synthetic', user, agent_protocol='agent-proposals-v1')


class AgentAdEligibilityTests(unittest.TestCase):
    def test_context_guard_uses_isolated_service_and_enforces_revision(self):
        from chat_safe_retry import check_context
        chat = load_chat_service()
        user = SimpleNamespace(user_id=1, family_id=10)
        pool = MagicMock()
        execute = pool.connection.return_value.__enter__.return_value.execute
        execute.return_value.fetchone.return_value = (
            {'phase': 'accepted', 'context_revision': 7},
        )
        # Any accidental import of the real database must fail, not connect.
        with patch.dict(sys.modules, {'chat_service': chat, 'database': None}):
            check_context(pool, user, 1, 7)
            with self.assertRaises(chat.ChatError) as caught:
                check_context(pool, user, 1, 8)
        self.assertEqual(caught.exception.code, 'SAFE_RETRY_UNAVAILABLE')
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(execute.call_count, 2)
        for call in execute.call_args_list:
            self.assertEqual(call.args[1], (1, 1, 10))

    def test_real_model_validation_preserves_code_and_text(self):
        for name, arguments, code in (
            ('vehicles', {'vehicle': 123}, 'INVALID_MODEL_ARGUMENTS'),
            ('create_reservation', {'date': {'offset_days': 1}}, 'INVALID_CALENDAR_INPUT'),
        ):
            with self.subTest(code=code):
                result = interpreted(name, arguments)
                self.assertEqual(result.code, code)
                self.assertEqual(result.error_category, 'model_validation')
                self.assertEqual(str(result), result.result['text'])
                self.assertFalse(result.ad_eligible)

    def test_classification_never_uses_text_and_preserves_full_result(self):
        for code, eligible in (
            ('INVALID_ACTION', False), ('INVALID_INPUT', False),
            ('READ_RESULT', True), ('CLARIFICATION', True), ('PROPOSAL_PERSISTED', True),
            ('MISSING_VEHICLE', True), ('SELECT_TARGET', True),
            ('DATE_CLARIFICATION_REQUIRED', True), ('WEEKDAY_DATE_CONFLICT', True),
            ('OWNERSHIP_DENIED', True), ('MAINTENANCE_FORBIDDEN', True),
            ('CONFLICT', True), ('UNSUPPORTED', True), ('SUPPORT', True),
            ('RESERVATION_TIME_IN_PAST', True), ('', False),
        ):
            with self.subTest(code=code):
                outcome = {'code': code, 'text': 'identical text', 'result': {'items': [1]}}
                result = interpreted(outcome=outcome)
                self.assertEqual(result.ad_eligible, eligible)
                self.assertEqual(dict(result.result), outcome)
                outcome['result']['items'].clear()
                self.assertEqual(result.result['result']['items'], [1])

    def test_orchestration_changes_only_ad_eligibility_not_public_contract(self):
        user = SimpleNamespace(user_id=1, family_id=10)
        for code in ('INVALID_MODEL_ARGUMENTS', 'INVALID_CALENDAR_INPUT', 'INVALID_INPUT',
                     'READ_RESULT', 'CLARIFICATION', 'PROPOSAL_PERSISTED'):
            with self.subTest(code=code):
                answer = interpreted(outcome={'text': 'unchanged', 'code': code})
                finalizer = Mock(side_effect=lambda *a, **kw: a[3])
                result = process_answer(load_chat_service(), user, uuid4(), 1, answer, finalizer)
                self.assertEqual(finalizer.call_args.kwargs['ad_eligible'], answer.ad_eligible)
                self.assertEqual(set(result), {'request_id', 'status', 'assistant_message', 'proposals'})
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(result['assistant_message']['content'], 'unchanged')
                self.assertIs(type(result['assistant_message']['content']), str)
                self.assertNotIn(code, json.dumps(result))

    def test_provider_and_dispatch_exceptions_still_escape_without_result(self):
        tools = Mock()
        tools.prompt_context.return_value = {}
        with patch.dict(os.environ, {'FCA_ENVIRONMENT': 'development'}, clear=True):
            for error in (TimeoutError('synthetic'), RuntimeError('synthetic')):
                with self.assertRaises(type(error)):
                    ai_service.generate_agent_response('synthetic', SimpleNamespace(family_id=10), [],
                        provider_call=Mock(side_effect=error), agent_tools=tools)
            tools.dispatch.assert_not_called()
            response = SimpleNamespace(status='completed', output=[SimpleNamespace(
                type='function_call', name='vehicles', arguments='{}')])
            tools.dispatch.side_effect = RuntimeError('synthetic DB failure')
            with self.assertRaises(RuntimeError):
                ai_service.generate_agent_response('synthetic', SimpleNamespace(family_id=10), [],
                    provider_call=lambda *a, **k: response, agent_tools=tools)
