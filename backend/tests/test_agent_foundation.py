import unittest
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from pydantic import ValidationError
from agent_contracts import Decision,ProposalArguments,HistoryQuery,MaintenanceQuery
from agent_time import resolve,resolve_day,resolve_clock,calendar_range,wall_instant,TemporalClarification,ZONE
from agent_analytics import summarize,free_slots,validate_horizon

NOW=datetime(2026,11,28,21,45,tzinfo=timezone.utc)

class ContractTests(unittest.TestCase):
    def test_confirmation_requires_protocol_revision_uuid_and_explicit_choice(self):
        base={'request_id':str(uuid4()),'proposal_id':str(uuid4()),'revision':1,'decision':'approve','protocol':'agent-proposals-v1'}
        self.assertEqual(Decision(**base).decision,'approve')
        for field,value in [('revision',True),('revision',0),('decision','yes'),('protocol','legacy'),('proposal_id','bad')]:
            with self.subTest(field=field,value=value),self.assertRaises(ValidationError): Decision(**{**base,field:value})
        with self.assertRaises(ValidationError): Decision(**base,user_id=1)
    def test_proposal_never_accepts_execution_or_identity(self):
        base={'action':'cancel_reservation','reservation_ref':str(uuid4())}
        ProposalArguments(**base)
        for field in ('approved','user_id','family_id','execute','start_time'):
            with self.subTest(field=field),self.assertRaises(ValidationError): ProposalArguments(**base,**{field:True})
    def test_wrong_action_fields_fail(self):
        with self.assertRaises(ValidationError): ProposalArguments(action='cancel_reservation',reservation_ref=uuid4(),description='x')
        with self.assertRaises(ValidationError): ProposalArguments(action='create_maintenance',vehicle_ref=uuid4(),description='x')
    def test_page_limit_and_range(self):
        with self.assertRaises(ValidationError): MaintenanceQuery(vehicle_ref=uuid4(),limit=51)
        with self.assertRaises(ValidationError): HistoryQuery(interval={'start':'2026-01-01T00:00:00','end':'2026-01-02T00:00:00'})

class TemporalTests(unittest.TestCase):
    def test_reported_hebrew_request(self):
        text='אפשר להוסיף הזמנה ליום שלישי בחמש בערב עד שבע בערב'
        result=resolve(text,NOW,day='יום שלישי',start='בחמש בערב',end='שבע בערב')
        self.assertEqual(result['date'],'2026-12-01')
        self.assertEqual(result['start_time'],'2026-12-01T17:00:00')
        self.assertEqual(result['end_time'],'2026-12-01T19:00:00')
    def test_english_equivalent(self):
        result=resolve('Tuesday at five pm until seven pm',NOW,day='Tuesday',start='at five pm',end='seven pm')
        self.assertEqual(result['start_time'],'2026-12-01T17:00:00')
    def test_midnight_reference_is_immutable(self):
        text='tomorrow 17:00 19:00'
        first=resolve(text,NOW,day='tomorrow',start='17:00',end='19:00')
        self.assertEqual(first,resolve(text,NOW,day='tomorrow',start='17:00',end='19:00'))
        self.assertEqual(first['date'],'2026-11-29')
    def test_month_and_year(self):
        self.assertEqual(resolve_day('tomorrow',datetime(2026,12,31,10,tzinfo=timezone.utc)).isoformat(),'2027-01-01')
        self.assertEqual(resolve_day('מחר',datetime(2028,2,28,10,tzinfo=timezone.utc)).isoformat(),'2028-02-29')
    def test_week_begins_sunday(self):
        a,b=calendar_range('next week',NOW)
        self.assertEqual(a.astimezone(ZONE).date().isoformat(),'2026-11-29')
        self.assertEqual(b.astimezone(ZONE).date().isoformat(),'2026-12-06')
    def test_explicit_overnight(self):
        result=resolve('today 23:00 tomorrow 01:00',NOW,day='today',start='23:00',end='01:00',end_day='tomorrow')
        self.assertLess(result['start'],result['end'])
    def test_implicit_overnight_requires_clarification(self):
        with self.assertRaises(TemporalClarification): resolve('today 23:00 01:00',NOW,day='today',start='23:00',end='01:00')
    def test_untrusted_iso_not_in_message(self):
        with self.assertRaises(TemporalClarification): resolve('tomorrow',NOW,day='2030-01-01')
    def test_ambiguous_numeric_hours_and_dates(self):
        for clock in ('five','חמש','5','25:00','12:90'):
            with self.subTest(clock=clock),self.assertRaises(TemporalClarification): resolve_clock(clock)
        with self.assertRaises(TemporalClarification): resolve_day('01/02/2027',NOW)
    def test_dst_gaps_and_repeated_hour(self):
        from datetime import date,time
        with self.assertRaises(TemporalClarification): wall_instant(date(2026,3,27),time(2,30))
        with self.assertRaises(TemporalClarification): wall_instant(date(2026,10,25),time(1,30))
    def test_same_day_weekday_past_time_uses_next_week(self):
        reference=datetime(2026,12,1,18,tzinfo=timezone.utc)
        result=resolve('Tuesday 17:00 19:00',reference,day='Tuesday',start='17:00',end='19:00')
        self.assertEqual(result['date'],'2026-12-08')

class AnalyticsTests(unittest.TestCase):
    def row(self,member,start,end,reason='return'):
        return dict(member_ref=member,member_name=member,vehicle_ref='car',vehicle_name='car',started_at=start,ended_at=end,end_reason=reason)
    def test_cohort_overlap_open_and_provenance(self):
        start=NOW;end=NOW+timedelta(hours=4)
        rows=[self.row('a',start-timedelta(hours=1),start+timedelta(hours=1)),
              self.row('a',start+timedelta(hours=1),start+timedelta(hours=3),'current_state_reconciliation'),
              self.row('a',start+timedelta(hours=3),None)]
        result=summarize(rows,start,end,end)['items'][0]
        self.assertEqual(result['usage_count'],2)
        self.assertEqual(result['possession_seconds'],10800)
        self.assertEqual(result['average_completed_seconds'],7200)
        self.assertEqual(result['provisional_seconds'],3600)
        self.assertEqual(result['open_count'],1)
        self.assertIn('current_state_reconciliation',result['closure_reasons'])
    def test_equal_rank(self):
        end=NOW+timedelta(hours=1)
        result=summarize([self.row('a',NOW,end),self.row('b',NOW,end)],NOW,end,end)
        self.assertEqual([item['usage_count_rank'] for item in result['items']],[1,1])
    def test_invalid_evidence_disclosed(self):
        result=summarize([self.row('a',NOW,NOW-timedelta(seconds=1))],NOW,NOW+timedelta(hours=1),NOW)
        self.assertFalse(result['complete'])
        self.assertEqual(result['invalid_sessions'],1)
    def test_full_year_bound(self):
        validate_horizon(NOW,NOW.replace(year=2027))
        with self.assertRaises(ValueError): validate_horizon(NOW,NOW.replace(year=2027)+timedelta(seconds=1))
    def test_overlapping_conflicts_and_adjacent_slots(self):
        end=NOW+timedelta(hours=8)
        slots=free_slots(NOW,end,[(NOW+timedelta(hours=1),NOW+timedelta(hours=3)),
                                (NOW+timedelta(hours=2),NOW+timedelta(hours=4))],timedelta(hours=1))
        self.assertEqual(slots,[(NOW,NOW+timedelta(hours=1)),(NOW+timedelta(hours=4),end)])
    def test_30_day_search_bound(self):
        with self.assertRaises(ValueError): free_slots(NOW,NOW+timedelta(days=31),[],timedelta(hours=1))

class DiagnosticTests(unittest.TestCase):
    def test_all_emitted_stages_are_preserved_and_secret_free(self):
        from tests.test_chat_service import load_chat_service
        chat=load_chat_service()
        for stage in ('claim','claim_recovery','history','read_tool','mutation_tool','gemini_final_response','confirmation'):
            error=ValueError('secret prompt, credentials, address')
            error.chat_stage=stage
            with self.subTest(stage=stage),self.assertLogs(chat.logger,level='WARNING') as logs:
                chat._log_chat_processing_failure(error,stage,uuid4(),7)
            self.assertIn('stage='+stage,logs.output[0])
            self.assertNotIn('secret prompt',logs.output[0])
    def test_untrusted_stage_does_not_enter_logs(self):
        from tests.test_chat_service import load_chat_service
        chat=load_chat_service()
        error=RuntimeError('sensitive');error.chat_stage='Authorization: private'
        with self.assertLogs(chat.logger,level='WARNING') as logs:
            chat._log_chat_processing_failure(error,'generation',uuid4())
        self.assertIn('stage=unknown',logs.output[0])
        self.assertNotIn('Authorization',logs.output[0])


class BudgetTests(unittest.TestCase):
    def test_row_and_group_limits_fail_without_partial_results(self):
        from unittest.mock import patch
        from agent_analytics import AnalyticsLimit
        row=dict(member_ref='a',member_name='a',started_at=NOW,ended_at=NOW+timedelta(hours=1))
        with patch('agent_analytics.monotonic_time.monotonic',return_value=0):
            for rows in ((row for _ in range(50001)), ({**row,'member_ref':str(i)} for i in range(501))):
                with self.assertRaises(AnalyticsLimit): summarize(rows,NOW,NOW+timedelta(days=1),NOW)
            self.assertEqual(len(summarize(({**row,'member_ref':str(i)} for i in range(500)),NOW,NOW+timedelta(days=1),NOW)['items']),500)

    def test_deadline_crossed_inside_final_row_is_rejected(self):
        from unittest.mock import patch
        from agent_analytics import AnalyticsLimit
        clock=[0]
        class LateRow(dict):
            def __getitem__(self,key):
                clock[0]=3
                return super().__getitem__(key)
        row=LateRow(member_ref='a',member_name='a',started_at=NOW,ended_at=NOW+timedelta(hours=1))
        with patch('agent_analytics.monotonic_time.monotonic',side_effect=lambda:clock[0]):
            with self.assertRaises(AnalyticsLimit): summarize([row],NOW,NOW+timedelta(days=1),NOW)

    def test_expired_budget_rejects_empty_results_and_free_slots(self):
        from unittest.mock import patch
        from agent_analytics import ProcessingBudget,AnalyticsLimit
        with patch('agent_analytics.monotonic_time.monotonic',return_value=0):budget=ProcessingBudget()
        with patch('agent_analytics.monotonic_time.monotonic',return_value=3):
            with self.assertRaises(AnalyticsLimit):summarize([],NOW,NOW+timedelta(hours=1),NOW,budget=budget)
            with self.assertRaises(AnalyticsLimit):free_slots(NOW,NOW+timedelta(hours=1),[],timedelta(minutes=1),budget=budget)

    def test_free_slots_rejects_expiry_during_iteration(self):
        from unittest.mock import patch
        from agent_analytics import AnalyticsLimit
        clock=[0]
        def intervals():
            yield NOW,NOW+timedelta(minutes=1)
            clock[0]=3
        with patch('agent_analytics.monotonic_time.monotonic',side_effect=lambda:clock[0]):
            with self.assertRaises(AnalyticsLimit):free_slots(NOW,NOW+timedelta(hours=1),intervals(),timedelta(minutes=1))

    def test_analytics_rejects_expiry_during_final_sort(self):
        from unittest.mock import patch
        from agent_analytics import AnalyticsLimit
        clock=[0]
        def late_sort(*args,**kwargs):
            result=sorted(*args,**kwargs);clock[0]=3;return result
        with patch('agent_analytics.monotonic_time.monotonic',side_effect=lambda:clock[0]), patch('agent_analytics.sorted',side_effect=late_sort,create=True):
            with self.assertRaises(AnalyticsLimit):summarize([],NOW,NOW+timedelta(hours=1),NOW)

    def test_availability_rejects_record_and_vehicle_overflow(self):
        from unittest.mock import Mock,patch
        from agent_analytics import AnalyticsLimit
        from agent_proposals import ProposalError
        from agent_reads import availability
        arguments={'interval':{'start':NOW,'end':NOW+timedelta(hours=1)},'duration_minutes':10}
        for cars,rows,error in [([None]*501,[],AnalyticsLimit),([], [None]*50001,ProposalError)]:
            conn=Mock();conn.execute.side_effect=[Mock(fetchall=lambda:cars),Mock(fetchall=lambda:rows)]
            with patch('agent_analytics.monotonic_time.monotonic',return_value=0):
                with self.assertRaises(error):availability(conn,Mock(family_id=1),arguments)

    def test_availability_checks_final_deadline_after_fetch(self):
        from unittest.mock import Mock,patch
        from agent_analytics import AnalyticsLimit
        from agent_reads import availability
        conn=Mock();clock=[0]
        def execute(*args):
            clock[0]=4
            return Mock(fetchall=lambda:[])
        conn.execute.side_effect=execute
        with patch('agent_analytics.monotonic_time.monotonic',side_effect=lambda:clock[0]):
            with self.assertRaises(AnalyticsLimit):availability(conn,Mock(family_id=1),{'interval':{'start':NOW,'end':NOW+timedelta(hours=1)},'duration_minutes':10})

if __name__=='__main__': unittest.main()
