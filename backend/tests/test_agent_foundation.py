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

if __name__=='__main__': unittest.main()
