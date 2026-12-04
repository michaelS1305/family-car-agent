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


class ProviderDiagnosticTests(unittest.TestCase):
    def error(self, **values):
        import httpx2
        from openai import BadRequestError
        response = httpx2.Response(400, request=httpx2.Request('POST', 'https://synthetic.invalid'),
                                   headers={'x-request-id': 'req_' + 'a'*32})
        return BadRequestError('PRIVATE message', response=response,
            body={'code':'unsupported_parameter','type':'invalid_request_error',
                  'param':'prompt_cache_options.ttl', **values})

    def test_safe_metadata_and_nested_parameters(self):
        from agent_diagnostics import provider_error_metadata
        for param in ('prompt_cache_key', 'reasoning.effort', 'input[0].content[0].prompt_cache_breakpoint',
                      'tools[0].parameters.properties.question'):
            with self.subTest(param=param):
                result=provider_error_metadata(self.error(param=param))
                self.assertEqual(result['provider_error_param'],param)
                self.assertEqual(result['provider_error_code'],'unsupported_parameter')
                self.assertEqual(result['provider_error_type'],'invalid_request_error')
                self.assertEqual(result['provider_request_id'],'req_'+'a'*32)

    def test_untrusted_metadata_is_never_echoed(self):
        from agent_diagnostics import provider_error_metadata
        for value in ('PRIVATE', 'unsupported_parameter\nFORGED', 'input.PRIVATE',
                      'tools[9999].parameters', 'x'*1000, [], {}, 123):
            error=self.error(code=value, type=value, param=value)
            error.request_id=value
            self.assertEqual(set(provider_error_metadata(error).values()), {'OTHER'})
        self.assertEqual(set(provider_error_metadata(RuntimeError('PRIVATE')).values()),{None})
        self.assertEqual(set(provider_error_metadata(self.error(code=None,type=None,param=None)).values()),
                         {None,'req_'+'a'*32})

    def test_actual_failure_log_and_key_presence(self):
        from unittest.mock import patch
        from test_chat_service import load_chat_service
        chat=load_chat_service()
        for env,expected in (({},False),({'OPENAI_API_KEY':''},False),
                             ({'OPENAI_API_KEY':'   '},False),({'OPENAI_API_KEY':'PRIVATE-key'},True)):
            with patch.dict('os.environ',env,clear=True),self.assertLogs(chat.logger,level='WARNING') as logs:
                chat._log_chat_processing_failure(self.error(),'ai_initial_call',uuid4(),144)
            text=' '.join(logs.output)
            self.assertIn('ai_api_key_configured='+str(expected),text)
            self.assertIn('provider_error_code=unsupported_parameter',text)
            self.assertIn('provider_error_param=prompt_cache_options.ttl',text)
            self.assertNotIn('PRIVATE',text)
        error=self.error(code='PRIVATE\nFORGED',type='PRIVATE',param='input.PRIVATE')
        error.request_id='PRIVATE'
        with self.assertLogs(chat.logger,level='WARNING') as logs:
            chat._log_chat_processing_failure(error,'ai_initial_call',uuid4(),144)
        self.assertEqual(len(logs.output),1)
        self.assertNotIn('PRIVATE',' '.join(logs.output));self.assertNotIn('FORGED',' '.join(logs.output))
