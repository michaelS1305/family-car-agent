"""Round-two contracts and SDK-shaped orchestration. No paid calls."""
import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from agent_workflow import declarations, source_fields, question
from agent_time import resolve_business_time, TemporalClarification

NOW=datetime(2026,11,30,12,tzinfo=timezone.utc)

class BusinessContractTests(unittest.TestCase):
    def test_seven_serializable_source_only_contracts(self):
        from google.genai import types
        from google.genai.models import _GenerateContentParameters_to_mldev
        from google.genai import Client
        from agent_runtime import declarations as all_declarations
        tools=declarations()
        self.assertEqual(len(tools),7)
        for tool in tools:
            schema=tool['parameters_json_schema']
            self.assertFalse(schema['additionalProperties'])
            self.assertFalse(any('ref' in key or key.endswith('_id') for key in schema['properties']))
        self.assertNotIn('time_expression',tools[3]['parameters_json_schema']['properties'])
        complete=next(t for t in tools if t['name']=='prepare_complete_maintenance')['parameters_json_schema']
        self.assertEqual(set(complete['properties']),{'target','evidence','selection'})
        self.assertEqual(set(complete['properties']['target']['properties']),{'vehicle_hint','title_hint','date'})
        client=Client(api_key='synthetic-not-used')
        try:
            params=types._GenerateContentParameters(model='gemini-3.1-flash-lite',contents=[types.Content(role='user',parts=[types.Part(text='synthetic')])],config=types.GenerateContentConfig(tools=[types.Tool(function_declarations=all_declarations())],automatic_function_calling={'disable':True}))
            wire=_GenerateContentParameters_to_mldev(client._api_client,params,None,params)
            from google.genai import _common
            serialized=json.dumps(_common.encode_unserializable_types(_common.convert_to_dict(wire)))
            self.assertIn('parameters_json_schema',serialized) # SDK 2.17.0 emits protobuf snake_case here
            declared=_common.convert_to_dict(wire)['tools'][0]['functionDeclarations']
            self.assertEqual(declared[-7]['parameters_json_schema'],tools[0]['parameters_json_schema'])
            self.assertNotIn('prepare_action_proposal',serialized)
        finally: client.close()

    def test_source_only_and_no_identity_injection(self):
        from agent_proposals import ProposalError
        for args in ({'vehicle_id':1},{'date_expression':'2031-01-01'},{'continue_pending':'true'},{'description':12}):
            with self.assertRaises(ProposalError):source_fields('create_maintenance',args,'מחר טיפול')
        self.assertEqual(source_fields('create_maintenance',{'description':'טיפול','vehicle':None},'מחר טיפול'),{'description':'טיפול'})

    def test_exact_round_two_phrases(self):
        for message,day,hours in [('מחר בין חמש לשבע בערב','מחר','בין חמש לשבע בערב'),('תזמין 01/12/2026 בין 17:00 ל 19:00','01/12/2026','בין 17:00 ל 19:00')]:
            result=resolve_business_time(message,NOW,day=day,time_expression=hours)
            self.assertEqual(result['start_time'],'2026-12-01T17:00:00')
            self.assertEqual(result['end_time'],'2026-12-01T19:00:00')
            self.assertEqual(result['weekday'],1)
        result=resolve_business_time('יום ראשון הקרוב',NOW,day='יום ראשון הקרוב',date_only=True)
        self.assertEqual(result['date'],'2026-12-06');self.assertNotIn('start',result)

    def test_followup_original_date_not_reinterpreted(self):
        old=resolve_business_time('מחר',NOW,day='מחר',date_only=True)
        result=resolve_business_time('משש עד שמונה בערב',datetime(2026,12,1,1,tzinfo=timezone.utc),time_expression='משש עד שמונה בערב',retained=old)
        self.assertEqual(result['start_time'],'2026-12-01T18:00:00')

    def test_source_prefixes_and_english_range(self):
        for phrase in ('למחר','בתאריך 01/12/2026','ב-01/12/2026'):
            result=resolve_business_time(phrase+' 17:00–19:00',NOW,day=phrase,time_expression='17:00–19:00')
            self.assertEqual(result['start_time'],'2026-12-01T17:00:00')
        result=resolve_business_time('tomorrow between five and seven in the evening',NOW,day='tomorrow',time_expression='between five and seven in the evening')
        self.assertEqual(result['end_time'],'2026-12-01T19:00:00')

    def test_conflict_and_ambiguous_period_fail_closed(self):
        with self.assertRaises(TemporalClarification) as caught:
            resolve_business_time('יום רביעי, 3 בדצמבר',NOW,day='3 בדצמבר',date_only=True)
        self.assertEqual(caught.exception.code,'WEEKDAY_DATE_CONFLICT')
        with self.assertRaises(TemporalClarification):resolve_business_time('מחר בין חמש לשבע',NOW,day='מחר',time_expression='בין חמש לשבע')

    def test_contextual_support_is_not_unrelated_keyword_matches(self):
        from agent_support import lookup
        result=lookup('ומה אם אין לי קארפליי?',platform='ios',previous_topic='automatic_connection')
        self.assertEqual(result['items'],[])
        self.assertIn('Bluetooth',result['answer'])
        self.assertTrue(result['support_url'].endswith('/support'))
        self.assertNotIn('topic',lookup('הזמנות',platform='ios',previous_topic='automatic_connection'))

class OrchestrationTests(unittest.TestCase):
    def call(self,results,dispatch):
        from tests.test_family_isolation import load_ai_service
        from types import ModuleType
        from google.genai import types
        model=Mock();model.generate_content.side_effect=results
        tools=SimpleNamespace(reference=NOW,proposals=[],outcomes=[],chat_id=1,request_id=None,prompt_context=lambda:{})
        def run(name,args):
            result=dispatch(name,args);tools.outcomes.append((name,result));return result
        tools.dispatch=run
        database=ModuleType('database');database.__getattr__=lambda name:Mock()
        ai_service=load_ai_service(database,model)
        text=ai_service.generate_agent_response('synthetic',SimpleNamespace(family_id=1,name='synthetic'),[],Mock(side_effect=AssertionError('no execution')),agent_tools=tools)
        return text,model

    @staticmethod
    def response(name,args,signature=b'opaque-preserved'):
        from google.genai import types
        return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role='model',parts=[types.Part(function_call=types.FunctionCall(name=name,args=args),thought_signature=signature)]))])

    def test_specific_clarification_stops_after_one_provider_call(self):
        text,model=self.call([self.response('prepare_create_reservation',{'date_expression':'מחר'})],lambda *a:{'workflow_terminal':True,'clarification_required':True,'code':'MISSING_TIME_RANGE','clarification':'באילו שעות?'})
        self.assertEqual(text,'באילו שעות?');self.assertEqual(model.generate_content.call_count,1)

    def test_equivalent_no_progress_and_signatures_preserved(self):
        response=self.response('resolve_temporal_expression',{'day':'bad'})
        text,model=self.call([response,response],lambda *a:{'clarification_required':True,'code':'TEMPORAL_SOURCE_MISMATCH'})
        self.assertEqual(model.generate_content.call_count,2)
        contents=model.generate_content.call_args.kwargs['contents']
        self.assertIs(contents[2],response.candidates[0].content)
        self.assertEqual(contents[2].parts[0].thought_signature,b'opaque-preserved')
        self.assertIn('No action was performed',text)

    def test_round_exhaustion_returns_safe_outcome_not_runtime_error(self):
        responses=[self.response('list_vehicles',{'index':i}) for i in range(8)]
        text,model=self.call(responses,lambda n,a:{'items':[a]})
        self.assertEqual(model.generate_content.call_count,8);self.assertIn('No action was performed',text)

    def test_allowlisted_reason_diagnostics(self):
        from agent_diagnostics import emit,logger
        with self.assertLogs(logger,level='INFO') as log:
            emit(1,'prepare_create_maintenance','clarification',reason='MISSING_DATE')
            emit(1,'secret','application_failure',reason='private customer payload')
        self.assertIn('reason=MISSING_DATE',log.output[0]);self.assertNotIn('private',''.join(log.output))

class PaidEvaluationGuardTests(unittest.TestCase):
    def test_no_paid_call_without_separate_approval(self):
        from agent_evaluation import BudgetedGenerate,run_case
        with self.assertRaises(ValueError):BudgetedGenerate(Mock(),Mock())
        with self.assertRaises(ValueError):run_case(None,'synthetic',None,None,reviewed_prior_spend_micro_ils=0)

    def test_every_call_reserved_even_on_transport_failure(self):
        from agent_evaluation import BudgetedGenerate
        from google.genai import types
        budget=Mock();provider=Mock(side_effect=[TimeoutError(),types.GenerateContentResponse()])
        guarded=BudgetedGenerate(provider,budget,paid_execution_approved=True)
        kwargs={'model':'gemini-3.1-flash-lite','contents':[types.Content(role='user',parts=[types.Part(text='synthetic')])],'config':{}}
        with self.assertRaises(TimeoutError):guarded(**kwargs)
        guarded(**kwargs)
        self.assertEqual(budget.reserve.call_count,2);self.assertEqual(provider.call_count,2)
        self.assertEqual(provider.call_args.kwargs['config']['max_output_tokens'],2048)
        self.assertEqual(provider.call_args.kwargs['config']['http_options']['retry_options'],{'attempts':1})

    def test_exhaustion_input_bound_and_wrong_model_prevent_call(self):
        from agent_evaluation import BudgetedGenerate
        provider=Mock();budget=Mock();budget.reserve.side_effect=ValueError('EVALUATION_BUDGET_EXHAUSTED')
        guard=BudgetedGenerate(provider,budget,paid_execution_approved=True,max_input_bytes=1000)
        for kwargs in ({'model':'other'},{'model':'gemini-3.1-flash-lite','contents':'x'*1001},{'model':'gemini-3.1-flash-lite','contents':'synthetic'}):
            with self.assertRaises(ValueError):guard(**kwargs)
        provider.assert_not_called()

    def test_prior_spend_is_durable_and_never_reduced(self):
        from agent_evaluation_budget import EvaluationBudget
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'budget.sqlite'
            args=dict(environment='development',input_usd_per_million=1,output_usd_per_million=1,usd_ils=4,quoted_at=datetime.now(timezone.utc))
            budget=EvaluationBudget(path,**args)
            budget.reconcile_prior_spend(1_999_999)
            budget.reconcile_prior_spend(0);budget.close()
            budget=EvaluationBudget(path,**args)
            try:
                self.assertEqual(budget.conn.execute('SELECT sum(micro_ils) FROM reserved').fetchone()[0],1_999_999)
                with self.assertRaises(ValueError):budget.reserve('new',100,100)
            finally:budget.close()

if __name__=='__main__':unittest.main()
