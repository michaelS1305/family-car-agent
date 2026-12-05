"""Quota presentation uses the admission counter; no provider access."""
import unittest
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
import ai_budget

class QuotaTests(unittest.TestCase):
    def test_percentage_edges(self):
        for limit,used,percent,exhausted in [(20,0,100,False),(20,5,75,False),(600,599,1,False),(20,20,0,True),(20,21,0,True),(0,0,0,True),(3,1,66,False)]:
            self.assertEqual(ai_budget.quota_fraction(limit,used),dict(remaining_percentage=percent,exhausted=exhausted))

    def status(self,clock,limits=(20,600),usage=(5,48)):
        class Connection:
            statements=[]
            def execute(self,sql,params=None):
                self.statements.append((sql,params))
                row=(*limits,clock) if 'daily_messages,monthly_messages' in sql else usage
                return SimpleNamespace(fetchone=lambda:row)
        conn=Connection()
        class Pool:
            @contextmanager
            def connection(self):yield conn
        with patch('environment.resolve_environment',return_value='development'),patch('agent_proposals.scope') as scope:
            result=ai_budget.quota_status(Pool(),SimpleNamespace(user_id=17))
            scope.assert_called_once()
        return result,conn.statements

    def test_contract_is_read_only_and_private(self):
        value,sql=self.status(datetime(2026,12,31,23,59,59))
        self.assertEqual(set(value),{'daily','monthly','server_time'})
        for period in ['daily','monthly']:
            self.assertEqual(set(value[period]),{'remaining_percentage','exhausted','reset_at'})
            self.assertEqual(value[period]['reset_at'],'2027-01-01T00:00:00+00:00')
        self.assertEqual(value['daily']['remaining_percentage'],75)
        self.assertEqual(value['monthly']['remaining_percentage'],92)
        counter=sql[-1]
        self.assertIn('DISTINCT chat_request_id',counter[0]);self.assertIn("state<>'cancelled'",counter[0])
        self.assertEqual(counter[1][-2:],('development',17))
        self.assertTrue(all(s.lstrip().startswith(('SET','SELECT')) for s,_ in sql))

    def test_dynamic_limits_and_leap_month(self):
        value,_=self.status(datetime(2028,2,28),limits=(10,100),usage=(5,48))
        self.assertEqual(value['daily']['remaining_percentage'],50)
        self.assertEqual(value['monthly']['remaining_percentage'],52)
        self.assertEqual(value['daily']['reset_at'],'2028-02-29T00:00:00+00:00')
        self.assertEqual(value['monthly']['reset_at'],'2028-03-01T00:00:00+00:00')


import os
@unittest.skipUnless(os.getenv('FCA_QUOTA_LOCAL_POSTGRES')=='1','Explicit disposable PostgreSQL opt-in required')
class QuotaPostgresTests(unittest.TestCase):
    def test_distinct_periods_cancelled_identity_and_policy(self):
        import psycopg
        with psycopg.connect('postgresql://micha@127.0.0.1:5432/fca_agent_simplified_test',connect_timeout=5) as conn:
            self.assertEqual(conn.info.host,'127.0.0.1')
            self.assertEqual(conn.execute("SELECT current_database(),current_setting('server_version_num')::int/10000").fetchone(),('fca_agent_simplified_test',17))
            # Session-local synthetic tables only: no migrations or persistent writes.
            conn.execute('CREATE TEMP TABLE ai_provider_calls(chat_request_id bigint,quota_day date,quota_month date,environment text,user_id bigint,state text)')
            conn.execute("INSERT INTO ai_provider_calls VALUES (1,'2026-12-05','2026-12-01','development',1,'settled'),(1,'2026-12-05','2026-12-01','development',1,'unknown'),(2,'2026-12-05','2026-12-01','development',1,'cancelled'),(3,'2026-12-04','2026-12-01','development',1,'settled'),(4,'2026-11-30','2026-11-01','development',1,'settled'),(5,'2026-12-05','2026-12-01','development',2,'settled'),(6,'2026-12-05','2026-12-01','production',1,'settled')")
            from datetime import date
            counts=ai_budget.quota_usage(conn,'development',1,date(2026,12,5),date(2026,12,1))
            self.assertEqual(counts,(1,2))
            self.assertEqual(ai_budget.quota_usage(conn,'development',1,date(2027,1,1),date(2027,1,1)),(0,0))
            self.assertEqual(ai_budget.quota_fraction(2,counts[1])['exhausted'],True)
            self.assertEqual(ai_budget.quota_fraction(4,counts[1])['remaining_percentage'],50)
            self.assertEqual(conn.execute('SELECT count(*) FROM ai_provider_calls').fetchone()[0],7)
            conn.rollback()
