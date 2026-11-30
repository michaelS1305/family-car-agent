import unittest
from datetime import datetime,timezone
from agent_time import resolve,TemporalClarification
from agent_proposals import presentation_text

NOW=datetime(2026,11,30,12,tzinfo=timezone.utc)

class AcceptanceTemporalTests(unittest.TestCase):
    def test_shared_evening_period(self):
        result=resolve('תזמין לי למחר מחמש עד שבע בערב',NOW,day='מחר',start='מחמש',end='שבע בערב')
        self.assertEqual(result['start_time'],'2026-12-01T17:00:00')
        self.assertEqual(result['end_time'],'2026-12-01T19:00:00')
        self.assertEqual(result['display_date'],'יום שלישי, 01/12/2026')

    def test_hebrew_explicit_date(self):
        result=resolve('תוסיף טיפול ב-06/12/2026',NOW,day='06/12/2026')
        self.assertEqual(result['date'],'2026-12-06')
        self.assertEqual(result['weekday'],6)

    def test_conflict_cannot_be_bypassed_by_selecting_date_only(self):
        with self.assertRaises(TemporalClarification) as caught:
            resolve('יום רביעי, 3 בדצמבר 2026 משש עד שמונה בערב',NOW,day='3 בדצמבר 2026',start='משש',end='שמונה בערב')
        self.assertEqual(caught.exception.code,'WEEKDAY_DATE_CONFLICT')
        self.assertEqual(caught.exception.clarification,'3 בדצמבר חל ביום חמישי. התכוונת ליום רביעי, 2 בדצמבר, או ליום חמישי, 3 בדצמבר?')

    def test_unrelated_period_cannot_supply_missing_hours(self):
        with self.assertRaises(TemporalClarification):
            resolve('מחר חמש. בהמשך שבע בערב',NOW,day='מחר',start='חמש',end='שבע בערב')

    def test_upcoming_sunday(self):
        self.assertEqual(resolve('טיפול ביום ראשון הקרוב',NOW,day='יום ראשון הקרוב')['date'],'2026-12-06')

    def test_all_actions_have_specific_completion(self):
        from agent_contracts import ACTIONS
        results=[presentation_text(action,{}, {},None)['completion_text'] for action in ACTIONS]
        self.assertEqual(len(set(results)),7)

    def test_overnight_dates_remain_visible(self):
        lines=presentation_text('create_reservation',{'start_time':'2026-12-01T23:00:00','end_time':'2026-12-02T01:00:00'}, {},None)['lines']
        self.assertIn('01/12/2026',' '.join(lines))
        self.assertIn('02/12/2026',' '.join(lines))

    def test_duration_expression(self):
        result=resolve('מחר לשעתיים החל מחמש בערב',NOW,day='מחר',start='מחמש בערב',duration='לשעתיים')
        self.assertEqual(result['start_time'],'2026-12-01T17:00:00')
        self.assertEqual(result['end_time'],'2026-12-01T19:00:00')

class GroundingTests(unittest.TestCase):
    def tools(self,outcomes=(),proposals=()):
        from types import SimpleNamespace
        return SimpleNamespace(outcomes=list(outcomes),proposals=list(proposals))

    def test_availability_model_cannot_override_conflict(self):
        from agent_response import grounded
        result={'complete':True,'items':[{'name':'רכב','reservation_available':False,'free_intervals':[], 'alternatives_has_more':False}]}
        text=grounded(self.tools([('check_reservation_availability',result)]),'הרכב פנוי והכנתי הצעה')
        self.assertIn('חופפת',text)
        self.assertNotIn('פנוי',text)
        self.assertNotIn('הכנתי',text)

    def test_failed_availability_has_no_positive_claim(self):
        from agent_response import grounded
        self.assertIn('לא ניתן',grounded(self.tools([('check_reservation_availability',{'success':False})]),'פנוי'))

    def test_excluded_support_ignores_generated_instructions_and_links(self):
        from agent_response import grounded
        from agent_support import lookup
        result=lookup('אייפון',platform='ios')
        text=grounded(self.tools([('lookup_support',result)]),'Use AUX and https://evil.example and /support/iphone')
        self.assertIn('מרכז התמיכה הרשמי',text)
        self.assertNotIn('evil',text)
        self.assertNotIn('AUX',text)
        for row in result['items']:
            if row.get('requires_support'): self.assertNotIn(row.get('answer') or 'not-an-answer',text)

    def test_internal_fields_and_generated_links_are_removed(self):
        from agent_response import grounded
        text=grounded(self.tools(),'**can_manage_maintenance** lookup_support INVALID_TOOL_ARGUMENTS [קישור](https://evil.example)')
        for forbidden in ('can_manage','lookup_support','INVALID_TOOL','https://','**'): self.assertNotIn(forbidden,text)

    def test_connection_advice_without_catalog_is_replaced_with_official_links(self):
        from agent_response import grounded
        text=grounded(self.tools(),'Connect AUX and open Waze to enable Bluetooth')
        self.assertIn('מרכז התמיכה הרשמי',text)
        self.assertNotIn('AUX',text)
        self.assertNotIn('Waze',text)

    def test_availability_without_authority_is_not_claimed(self):
        from agent_response import grounded
        self.assertIn('לא אומתה',grounded(self.tools(),'הרכב פנוי מחר מחמש עד שבע'))

    def test_all_seven_mocked_prepare_tools_stop_without_extra_model_claim(self):
        from types import SimpleNamespace,ModuleType
        from unittest.mock import Mock
        from tests.test_family_isolation import load_ai_service
        from agent_contracts import ACTIONS
        for action in ACTIONS:
            with self.subTest(action=action):
                database=ModuleType('database');database.__getattr__=lambda name:Mock()
                part=SimpleNamespace(function_call=SimpleNamespace(name='prepare_action_proposal',args={'action':action}))
                model=SimpleNamespace(generate_content=Mock(return_value=SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])))
                service=load_ai_service(database,model)
                tools=self.tools();tools.prompt_context=lambda:{}
                def dispatch(name,args):
                    tools.proposals=[{'proposal_id':'synthetic','state':'pending'}]
                    return tools.proposals[0]
                tools.dispatch=dispatch
                result=service.generate_agent_response('synthetic',SimpleNamespace(family_id=1,name='synthetic'),[],Mock(side_effect=AssertionError('no execution')),agent_tools=tools)
                self.assertEqual(model.generate_content.call_count,1)
                self.assertEqual('אפשר לאשר בכרטיס.',result)

    def test_false_proposal_claim_requests_evidence_without_executing(self):
        from types import SimpleNamespace,ModuleType
        from unittest.mock import Mock
        from tests.test_family_isolation import load_ai_service
        database=ModuleType('database');database.__getattr__=lambda name:Mock()
        response=SimpleNamespace(text='הכנתי הצעה',candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]))])
        model=SimpleNamespace(generate_content=Mock(return_value=response))
        service=load_ai_service(database,model)
        tools=self.tools();tools.prompt_context=lambda:{}
        result=service.generate_agent_response('synthetic',SimpleNamespace(family_id=1,name='synthetic'),[],Mock(side_effect=AssertionError('no execution')),agent_tools=tools)
        self.assertIn('לא נוצרה',result)
        self.assertEqual(model.generate_content.call_count,2)

class ToolDiagnosticTests(unittest.TestCase):
    def test_failure_categories_are_distinct(self):
        import psycopg
        from agent_diagnostics import category
        self.assertEqual(category(psycopg.errors.UndefinedColumn('private sql')),'database_failure')
        self.assertEqual(category(psycopg.errors.QueryCanceled('private sql')),'database_timeout')
        self.assertEqual(category(ValueError('private argument')),'validation_failure')
        self.assertEqual(category(TypeError('private payload')),'application_failure')

    def test_success_and_unknown_tool_logs_contain_no_untrusted_text(self):
        from agent_diagnostics import emit,logger
        with self.assertLogs(logger,level='INFO') as captured:
            emit(66,'list_maintenance','success')
            emit(66,'private prompt secret','private error')
        self.assertIn('tool=list_maintenance outcome=success',captured.output[0])
        self.assertIn('chat_request_id=66',captured.output[0])
        self.assertNotIn('private',' '.join(captured.output))

    def test_null_unused_fields_do_not_disable_required_validation(self):
        from agent_contracts import ProposalArguments
        from pydantic import ValidationError
        from uuid import uuid4
        ProposalArguments(action='cancel_reservation',reservation_ref=uuid4(),description=None,maintenance_ref=None)
        with self.assertRaises(ValidationError):
            ProposalArguments(action='cancel_reservation',reservation_ref=uuid4(),description='not allowed')
        with self.assertRaises(ValidationError):
            ProposalArguments(action='create_reservation',temporal_ref=None)
