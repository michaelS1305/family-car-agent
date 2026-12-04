import hashlib
import json
import socket
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from agent_inputs import INSTRUCTION, declarations
from ai_service import build_request, parse_call, generate_agent_response, ProviderResponseInvalid
from ai_usage import usage, cost_nano


class OpenAIAdapterTests(unittest.TestCase):
    def test_frozen_contract(self):
        self.assertEqual(hashlib.sha256(INSTRUCTION.encode()).hexdigest(), 'ab82ec9435eb9f540e01e730821c83a6a8b63ff20063c9242d65df3b982f21a4')
        self.assertEqual(hashlib.sha256(json.dumps(declarations(),sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest(), '553ef71d72c04e83bd68ed48a5aa0f31d7a62f16bd6a746895e4fb04d02964a3')

    def test_official_sdk_final_wire_and_response(self):
        from openai import OpenAI
        import httpx2
        captured = []
        def transport(request):
            captured.append(json.loads(request.content))
            self.assertLessEqual(len(captured[-1]["prompt_cache_key"]),64)
            return httpx2.Response(200,json={'id':'resp_synthetic','object':'response','created_at':0,
                'model':'gpt-6.1-sol','status':'completed','output':[{'type':'function_call','id':'fc_synthetic',
                    'call_id':'call_synthetic','name':'capabilities','arguments':'{}','status':'completed'}]})
        request = build_request('synthetic', {'task':None}, [], 'development')
        with patch.object(socket.socket, 'connect', side_effect=AssertionError('network prohibited')):
            with OpenAI(api_key='synthetic-not-a-key',max_retries=0,timeout=30,
                        http_client=httpx2.Client(transport=httpx2.MockTransport(transport))) as client:
                response = client.responses.create(**request)
                self.assertEqual(client.max_retries, 0)
        self.assertEqual(parse_call(response), ('capabilities', {}))
        self.assertEqual(captured, [request])
        self.assertEqual(len(request['tools']),20)
        for expected, actual in zip(declarations(),request['tools'],strict=True):
            self.assertEqual(actual['parameters'],expected['parameters_json_schema'])
            self.assertEqual(actual['description'],expected['description'])
            self.assertIs(actual['strict'],False)
        self.assertEqual(request['reasoning'],{'effort':'low'})
        self.assertEqual(request['service_tier'],'default')
        self.assertIs(request['store'],False)
        self.assertIs(request['parallel_tool_calls'],False)
        self.assertEqual(request['tool_choice'],'required')
        self.assertEqual(request['max_output_tokens'],2048)
        self.assertLessEqual(len(json.dumps(request,ensure_ascii=True,separators=(',',':')).encode()),24000)

    def test_cache_prefix_shared_but_dynamic_context_not_marked(self):
        a=build_request('one',{'family':'synthetic A'},[],'development')
        b=build_request('two',{'family':'synthetic B'},[],'development')
        self.assertEqual(a['input'][0], b['input'][0])
        self.assertEqual(a['prompt_cache_key'], b['prompt_cache_key'])
        self.assertNotIn('prompt_cache_breakpoint', a['input'][1]['content'][0])
        self.assertEqual(a['prompt_cache_options'], {'mode':'explicit','ttl':'30m'})

    def test_cache_key_length_stability_and_identity_isolation(self):
        import copy
        baseline=build_request('one',{'task':None},[],'development')
        key=baseline['prompt_cache_key']
        self.assertRegex(key,r'^[0-9a-f]{64}$')
        self.assertEqual(key,build_request('different user message',{'family':'synthetic B'},
            [('user','synthetic history')],'development')['prompt_cache_key'])
        production=build_request('one',{'task':None},[],'production')
        self.assertNotEqual(key,production['prompt_cache_key'])
        self.assertEqual(len(production['prompt_cache_key']),64)
        with patch('ai_service.AI_MODEL','synthetic-other-model'):
            self.assertNotEqual(key,build_request('one',{'task':None},[],'development')['prompt_cache_key'])
        with patch('ai_service.INSTRUCTION',INSTRUCTION+' synthetic contract revision'):
            self.assertNotEqual(key,build_request('one',{'task':None},[],'development')['prompt_cache_key'])
        changed=copy.deepcopy(declarations())
        changed[0]['description']+=' synthetic contract revision'
        with patch('ai_service.declarations',return_value=changed):
            self.assertNotEqual(key,build_request('one',{'task':None},[],'development')['prompt_cache_key'])

    def test_invalid_responses_never_dispatch(self):
        call=lambda args='{}',name='capabilities':NS(type='function_call',name=name,arguments=args)
        for status,output in [('incomplete',[call()]),('completed',[]),('completed',[call(),call()]),
            ('completed',[call(name='execute')]),('completed',[call('[]')]),('completed',[call('{"a":1,"a":2}')]),
            ('completed',[call('{"a":NaN}')]),('completed',[NS(type='message',content=[NS(type='refusal')]),call()])]:
            with self.subTest(status=status,output=output), self.assertRaises(ProviderResponseInvalid):
                parse_call(NS(status=status,output=output))

    def test_missing_environment_blocks_before_provider_and_context(self):
        provider,tools=Mock(),Mock()
        with patch.dict('os.environ',{},clear=True), self.assertLogs('fca.environment'):
            from environment import EnvironmentUnavailable
            with self.assertRaises(EnvironmentUnavailable):
                generate_agent_response('synthetic',NS(family_id=1),[],provider_call=provider,agent_tools=tools)
        provider.assert_not_called();tools.prompt_context.assert_not_called()

    def test_legacy_non_inference_response_does_not_require_environment(self):
        with patch.dict('os.environ',{},clear=True):
            self.assertIn('כרטיס אישור',generate_agent_response('synthetic',NS(family_id=1),[]))

    def test_usage_no_double_count_and_missing_metadata_unknown(self):
        response={'usage':{'input_tokens':100,'output_tokens':20,'total_tokens':120,
            'input_tokens_details':{'cached_tokens':30,'cache_write_tokens':40,
                'cache_write_tokens_details':{'ttl_30m_tokens':40,'ttl_12h_tokens':0}},
            'output_tokens_details':{'reasoning_tokens':15}}}
        self.assertEqual(cost_nano(usage(response)), 30*2000+30*100+40*2500+20*10000)
        self.assertIsNone(usage({}))
        response['usage']['input_tokens_details']['cached_tokens']=101
        self.assertIsNone(usage(response))
