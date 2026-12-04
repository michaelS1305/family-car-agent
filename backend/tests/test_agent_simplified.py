"""Offline contract, calendar, SDK and safety checks. No provider connection."""
import hashlib,json,unittest
from datetime import datetime,date,time,timezone
from types import SimpleNamespace
from unittest.mock import Mock
from pathlib import Path
from pydantic import ValidationError
from agent_inputs import MODELS,declarations,INSTRUCTION
from agent_time import resolve_date,wall_instant,parse_clock,TemporalClarification
NOW=datetime(2031,1,6,12,tzinfo=timezone.utc)
def frozen_capture_digest(data):
    # Preserve original CRLF-based evidence hashes on every checkout platform.
    return hashlib.sha256(data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')).hexdigest()


class SimplifiedContractTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        p=patch.dict('os.environ',{'FCA_ENVIRONMENT':'development'},clear=True)
        p.start();self.addCleanup(p.stop)

    def test_action_specific_inputs_reject_identity_and_unrelated_fields(self):
        for name,model in MODELS.items():
            for key in ('user_id','family_id','approve','reservation_ref','maintenance_ref'):
                with self.subTest(name=name,key=key),self.assertRaises(ValidationError):model.model_validate({key:'forged'})
        with self.assertRaises(ValidationError):MODELS['cancel_reservation'].model_validate({'description':'x'})
    def test_all_seven_mutations_and_no_execution_capability(self):
        from agent_contracts import ACTIONS
        self.assertTrue(set(ACTIONS)<=set(MODELS))
        self.assertFalse(any(x in MODELS for x in ('execute','approve','take','return')))
    def test_sdk_preserves_approved_configuration_and_contract(self):
        from tests.test_openai_adapter import OpenAIAdapterTests
        OpenAIAdapterTests().test_official_sdk_final_wire_and_response()
    def test_calendar_absolute_offset_weekday_and_conflict(self):
        self.assertEqual(resolve_date({'date':'2031-01-06','weekday':0},NOW),date(2031,1,6))
        self.assertEqual(resolve_date({'anchor':'today','offset_days':2},NOW),date(2031,1,8))
        self.assertEqual(resolve_date({'anchor':'selected','offset_days':-1},NOW,date(2031,2,2)),date(2031,2,1))
        self.assertEqual(resolve_date({'weekday':0,'occurrence':'next'},NOW),date(2031,1,13))
        self.assertEqual(resolve_date({'weekday':6,'occurrence':'this_week'},NOW),date(2031,1,5))
        with self.assertRaises(TemporalClarification):resolve_date({'date':'2031-01-06','weekday':2},NOW)
    def test_missing_ambiguous_date_and_invalid_clock(self):
        for value in ({},{'weekday':0},{'offset_days':1},{'date':'2031-02-30'},{'date':'2031-01-06','offset_days':1}):
            with self.subTest(value=value),self.assertRaises(ValueError):resolve_date(value,NOW)
        with self.assertRaises(TemporalClarification):resolve_date({'anchor':'selected','offset_days':1},NOW)
        for value in ('5pm','24:00','12:70','12:00:00'):
            with self.assertRaises(ValueError):parse_clock(value)
    def test_dst_gap_and_fold_are_not_guessed(self):
        for day,clock in [(date(2026,3,27),time(2,30)),(date(2026,10,25),time(1,30))]:
            with self.assertRaises(TemporalClarification):wall_instant(day,clock)
    def test_frozen_captures_unchanged(self):
        expected={'agent_provider_regressions.json':'e166fa5d1b38a105ee0d3485094892cd3490cd79d16e07ad9eb68eeB4e8a7225'.lower(),'agent_calendar_capture.json':'f286aee69253ee5086dfcfc0b13c20d218a43c016c12af9ba938b942befadf65'}
        for file,digest in expected.items():self.assertEqual(frozen_capture_digest(Path(__file__).with_name(file).read_bytes()),digest)
    def test_capture_digest_normalizes_only_line_endings(self):
        original = b'{"value": 1}\n'
        self.assertEqual(frozen_capture_digest(original), frozen_capture_digest(original.replace(b'\n', b'\r\n')))
        self.assertNotEqual(frozen_capture_digest(original), frozen_capture_digest(b'{"value": 2}\n'))
        self.assertNotEqual(frozen_capture_digest(original), frozen_capture_digest(b'{"value":1}\n'))

    def test_read_renderer_hides_handles_and_includes_authoritative_conflict(self):
        from agent_response import render
        text=render('availability',{'items':[{'vehicle_ref':'private-handle','name':'Synthetic','reservation_available':False}]})
        self.assertNotIn('private-handle',text);self.assertIn('לא',text)
    def test_legacy_yes_cannot_call_provider_or_dispatcher(self):
        import ai_service
        provider=Mock();dispatcher=Mock()
        text=ai_service.generate_agent_response('yes',SimpleNamespace(family_id=1),[],dispatcher,provider_call=provider)
        provider.assert_not_called();dispatcher.assert_not_called();self.assertIn('לא בוצעה',text)
    def test_multiple_calls_missing_calls_and_oversized_input_fail_closed(self):
        import ai_service
        tool=Mock();tool.prompt_context.return_value={}
        for output in ([],[SimpleNamespace(type='function_call',name='support',arguments='{}')]*2):
            provider=Mock(return_value=SimpleNamespace(status='completed',output=output))
            with self.assertRaises(ai_service.ProviderResponseInvalid):
                ai_service.generate_agent_response('synthetic',SimpleNamespace(family_id=1),[],agent_tools=tool,provider_call=provider)
        tool.dispatch.assert_not_called()
        provider=Mock()
        with self.assertRaises(ValueError):ai_service.generate_agent_response('x'*24000,SimpleNamespace(family_id=1),[],agent_tools=tool,provider_call=provider)
        provider.assert_not_called()

    def test_evaluation_harness_rejects_bad_oracles_clocks_and_missing_prerequisites(self):
        from tests.local_agent.simplified_preflight import verify_case
        from datetime import timedelta
        base={'reference_at':NOW,'database_as_of':NOW}
        verify_case(**base,expected_available=True,actual_available=True)
        for invalid in ({'expected_available':True,'actual_available':False},
                        {'selection_handle':'offer','offered_handles':['offer'],'prerequisite_succeeded':False},
                        {'selection_handle':'invented','offered_handles':['offer'],'prerequisite_succeeded':True}):
            with self.assertRaises(ValueError):verify_case(**base,**invalid)
        with self.assertRaises(ValueError):verify_case(reference_at=NOW,database_as_of=NOW-timedelta(days=365))

    def test_history_eviction_preserves_current_task_and_request_bound(self):
        import ai_service
        tool=Mock();tool.prompt_context.return_value={'task':{'action':'create_maintenance','fields':{'description':'retain'}}}
        tool.dispatch.return_value={'text':'clarification'}
        provider=Mock(return_value=SimpleNamespace(status='completed',output=[SimpleNamespace(type='function_call',name='clarify',arguments='{}')]))
        history=[('user','older '*10000),('assistant','recent')]
        ai_service.generate_agent_response('synthetic',SimpleNamespace(family_id=1),history,agent_tools=tool,provider_call=provider)
        request=provider.call_args.kwargs
        self.assertLessEqual(len(json.dumps(request,ensure_ascii=True,separators=(',',':')).encode()),24000)
        self.assertIn('retain',request['input'][1]['content'][0]['text'])
        self.assertIn('recent',request['input'][1]['content'][0]['text'])

    def test_incomplete_or_oversized_reads_never_render_partial_success(self):
        from agent_response import render
        self.assertNotIn('secret-partial',render('statistics',{'complete':False,'items':[{'name':'secret-partial'}]}))
        with self.assertRaises(ValueError):render('statistics',{'complete':True,'items':[{'name':'x'*500}]*100})

    def test_phase2_description_coverage_and_blocked_wire(self):
        from agent_inputs import DESCRIPTIONS
        from tests.test_openai_adapter import OpenAIAdapterTests
        self.assertEqual(set(DESCRIPTIONS),set(MODELS))
        self.assertEqual(len(DESCRIPTIONS),20)
        self.assertTrue(all(len(x)>40 for x in DESCRIPTIONS.values()))
        OpenAIAdapterTests().test_official_sdk_final_wire_and_response()

    def test_phase3_calendar_shape_matrix_preserves_existing_rules(self):
        from itertools import product
        from agent_time import CalendarInput
        # Covers omission, null, valid values and all cross-field combinations.
        absent=object()
        keys=('date','offset_days','anchor','weekday','occurrence')
        choices=((absent,None,'2031-01-06'),(absent,None,1),(absent,None,'today','selected'),(absent,None,0),(absent,None,'next'))
        for values in product(*choices):
            value={k:v for k,v in zip(keys,values) if v is not absent}
            d,o,a,w,c=(value.get(k) for k in keys)
            expected=(o is None and not a and not c) if d is not None else (bool(a) and not c) if o is not None else (w is not None and c is not None and not a)
            try:CalendarInput.model_validate(value);actual=True
            except ValidationError:actual=False
            self.assertEqual(actual,bool(expected),value)
        for value in ({'offset_days':True,'anchor':'today'},{'offset_days':'1','anchor':'today'},{'weekday':7,'occurrence':'next'},{'offset_days':3661,'anchor':'today'},{'date':'2031-01-06','extra':1}):
            with self.assertRaises(ValidationError):CalendarInput.model_validate(value)

    def test_phase3_calendar_schema_gap_is_explicit_not_silently_relaxed(self):
        schema=declarations()[0]['parameters_json_schema']['$defs']['CalendarInput']
        self.assertNotIn('anyOf',schema)  # Deliberately deferred cross-field schema encoding.
        self.assertFalse(schema['additionalProperties'])
        self.assertIn('no offset_days',schema['properties']['date']['description'])
        self.assertIn('Requires anchor',schema['properties']['offset_days']['description'])
        self.assertIn('ask for the missing date',INSTRUCTION)
