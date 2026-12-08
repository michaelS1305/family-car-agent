"""Offline wire encoding, continuation context and budget regression."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID
import httpx
import ai_service
import ai_budget
from ai_request_encoding import request_bytes, MAX_REQUEST_BYTES


class InputSizeTests(unittest.TestCase):
    def context(self, action, count, length=12):
        return {'timezone':'Asia/Jerusalem', 'local_date':'2026-12-07',
                'vehicles':[{'handle':str(UUID(int=i+1)), 'name':'רכב משפחתי'} for i in range(4)],
                'members':[{'handle':str(UUID(int=i+30)), 'name':'בן משפחה'} for i in range(6)],
                'task':{'action':action, 'fields':{'vehicle':str(UUID(int=1))},
                        'candidates':[{'handle':str(UUID(int=i+100)), 'label':'טיפול ברכב '+('א'*length)+' — 07/12, טרם בוצע'} for i in range(count)]}}

    def test_all_target_paths_keep_every_option_and_existing_context(self):
        for action in ('update_reservation','cancel_reservation','update_maintenance','delete_maintenance','complete_maintenance'):
            for count in (4,5):
                for description in (12,500):
                    for text in ('4','הטיפול האחרון ברכב המשפחתי'):
                        with self.subTest(action=action,count=count,description=description,text=text):
                            context=self.context(action,count,description);before=copy.deepcopy(context)
                            request=ai_service.build_request(text,context,[('user','היסטוריה '*1000)]*8,'development')
                            wire=httpx.Request('POST','https://synthetic.invalid',json=request).content
                            self.assertEqual(request_bytes(request),wire)
                            self.assertLessEqual(len(wire),MAX_REQUEST_BYTES)
                            payload=request['input'][1]['content'][0]['text'].rsplit('\n',1)[0]
                            self.assertEqual(json.loads(payload)['task'],context['task'])
                            self.assertEqual(context,before)
                            self.assertEqual(ai_budget.reservation(request),2*((len(wire)+4096)*ai_budget.WRITE_RATE+2048*ai_budget.OUTPUT_RATE))

    def test_input_limit_keeps_essential_data_and_blocks_provider(self):
        context=self.context('complete_maintenance',5,10000);before=copy.deepcopy(context)
        tools=Mock();tools.prompt_context.return_value=context
        provider=Mock(side_effect=AssertionError('no provider permitted'))
        with patch.object(ai_service,'resolve_environment',return_value='development'), patch.object(ai_service,'event') as event:
            with self.assertRaises(ai_service.AgentInputLimit) as caught:
                ai_service.generate_agent_response('PRIVATE_SENTINEL',SimpleNamespace(family_id=1),[],provider_call=provider,agent_tools=tools)
            self.assertEqual(caught.exception.chat_stage,'generation')
            self.assertEqual(caught.exception.chat_failure_reason,'AGENT_INPUT_LIMIT')
            self.assertGreater(caught.exception.request_bytes,MAX_REQUEST_BYTES)
            self.assertNotIn('PRIVATE_SENTINEL',str(event.call_args))
        provider.assert_not_called();tools.dispatch.assert_not_called();self.assertEqual(context,before)

    def test_shared_boundary_and_invalid_json(self):
        request=ai_service.build_request('ok',self.context('complete_maintenance',4),[],'development')
        request['padding']='x'*(MAX_REQUEST_BYTES-len(request_bytes(request))-13)
        # Determine exact remaining byte space including the added JSON key.
        request['padding'] += 'x'*(MAX_REQUEST_BYTES-len(request_bytes(request)))
        self.assertEqual(len(request_bytes(request)),MAX_REQUEST_BYTES)
        ai_budget.reservation(request)
        request['padding']+='x'
        with self.assertRaises(ai_budget.BudgetUnavailable):ai_budget.reservation(request)
        with self.assertRaises(ValueError):request_bytes({'invalid':float('nan')})

    def test_continuation_uses_original_candidate_handle(self):
        context=self.context('complete_maintenance',5)
        for text in ('4','האפשרות הרביעית'):
            tools=Mock();tools.prompt_context.return_value=context
            tools.dispatch.return_value={'code':'PROPOSAL_PERSISTED','text':'synthetic'}
            args={'context':'continue','candidate':context['task']['candidates'][3]['handle']}
            response=SimpleNamespace(status='completed',output=[SimpleNamespace(type='function_call',name='complete_maintenance',arguments=json.dumps(args))])
            with patch.object(ai_service,'resolve_environment',return_value='development'):
                result=ai_service.generate_agent_response(text,SimpleNamespace(family_id=1),[],provider_call=Mock(return_value=response),agent_tools=tools)
            tools.dispatch.assert_called_once_with('complete_maintenance',args)
            self.assertTrue(result.ad_eligible)

    def test_safe_failure_log_classifies_pre_provider_stage(self):
        from test_chat_service import load_chat_service
        chat=load_chat_service()
        with self.assertLogs(chat.logger,level='WARNING') as captured:
            chat._log_chat_processing_failure(ai_service.AgentInputLimit(32001),'finalization','synthetic',193)
        log=' '.join(captured.output)
        self.assertIn('stage=generation',log)
        self.assertIn('failure_reason=AGENT_INPUT_LIMIT',log)
        self.assertIn('exception_class=AgentInputLimit',log)

    def test_maximum_reservation_is_fully_bounded_without_cache_discount(self):
        request=ai_service.build_request('ok',{},[],'development')
        request['padding']=''
        request['padding']='x'*(MAX_REQUEST_BYTES-len(request_bytes(request)))
        self.assertEqual(ai_budget.reservation(request),221440000)
