"""Isolated Postgres fixtures only, requires the standard synthetic cluster roles."""
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import product_analytics as a
import deletion_gate
from tests import test_multicar_reservations as reservations

MIGRATION = Path(__file__).resolve().parents[2] / 'supabase/manual_migrations/2026122301_product_analytics.sql'


@unittest.skipUnless(os.getenv('FCA_ANALYTICS_SYNTHETIC') == '1', 'Requires isolated PostgreSQL')
class Analytics(unittest.TestCase):
    def setUp(self):
        f = self.f = reservations.MultiCarReservationPostgresTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        name = self.name = 'a_' + f.schema

        f.query("""ALTER TABLE chat_requests ADD COLUMN final_response jsonb;
          CREATE TABLE ai_budget_policies(environment text,daily_messages integer,monthly_messages integer);
          CREATE TABLE ai_provider_calls(environment text,user_id int,chat_request_id int,
            quota_day date,quota_month date,state text);
          INSERT INTO ai_budget_policies VALUES ('development',2,3)""")
        with f.psycopg.connect(f.dsn, autocommit=True) as c:
            c.execute("SET fca.analytics_environment='development'")
            c.execute(MIGRATION.read_text().replace('public.',f.schema+'.').replace('fca_analytics',name))
        self.addCleanup(f.query, 'DROP SCHEMA '+name+' CASCADE')
        self.q = lambda sql,params=None: f.query(sql.replace('fca_analytics',name),params)
        self.q("update fca_analytics.product_day set day_utc=current_date-45,cohort=current_date-45")
        env = patch.dict(os.environ, FCA_ENVIRONMENT="development")
        self.addCleanup(env.stop)
        env.start()

    @contextmanager
    def connection(self):
        with self.f.connection() as c:
            execute = c.execute
            c.execute = lambda q,p=None: execute(q.replace('public.',self.f.schema+'.').replace('fca_analytics',self.name),p)
            yield c

    def test_real_reservation_and_role(self):
        f = self.f
        r = f.create()
        self.assertTrue(r['success'])
        self.assertFalse(f.create()['success'])
        self.q('update reservations set end_time=end_time')
        self.assertTrue(f.cancel(r['reservation_ref'])['success'])
        self.assertFalse(f.cancel(r['reservation_ref'])['success'])
        self.assertEqual(self.q('select created,changed,cancelled,first_activation from fca_analytics.product_user_day'),[(1,0,1,False)])
        for role in ('anon','authenticated'):
            with self.assertRaises(f.psycopg.errors.InsufficientPrivilege):
                self.q('set local role '+role+';select * from fca_analytics.product_user_day')
        with self.connection() as c:
            c.execute('set local role service_role')
            self.assertEqual(c.execute('select count(*) from fca_analytics.product_user_day').fetchone(),(1,))
            with self.assertRaises(f.psycopg.errors.InsufficientPrivilege):
                c.execute('truncate fca_analytics.product_user_day')

    def test_activation_rollback_quota_and_automatic_cancel(self):
        p = self.f.person(self.f.family)
        u = p[1]
        with self.assertRaises(ValueError):
            with self.connection() as c:
                c.execute("insert into reservations(user_id,status) values(%s,'active')",(u,))
                raise ValueError()
        self.assertEqual(self.q('select activation_seen from users where id=%s',(u,)),[(False,)])
        self.f.vehicle()
        self.q("insert into reservations(user_id,status,vehicle_id) select %s,'active',id from vehicles",(u,))
        self.q("update vehicles set retired_at=now();update reservations set status='cancelled'")
        self.assertEqual(self.q('select created,cancelled,first_activation from fca_analytics.product_user_day'),[(1,0,True)])
        for i in (1,1,2,3):
            self.q("insert into ai_provider_calls values('development',%s,%s,current_date,date_trunc('month',now()),'reserved')",(u,i))
        self.assertEqual(self.q('select daily_hit,monthly_hit from fca_analytics.product_user_day'),[(True,True)])
        self.q("update ai_provider_calls set state='cancelled' where chat_request_id in (2,3)")
        self.assertEqual(self.q('select daily_hit,monthly_hit from fca_analytics.product_user_day'),[(False,False)])

    def test_deletion_fence(self):
        p = self.f.person(self.f.family)
        with ThreadPoolExecutor(1) as pool:
            with self.connection() as c:
                deletion_gate.require_user(c,p[1])
                future=pool.submit(self.f.delete,p)
                for _ in range(60):
                    if self.q("select 1 from pg_locks where not granted and locktype='advisory'"):
                        break
                    time.sleep(.01)
                else:
                    self.fail('deletion did not wait')
                c.execute('insert into fca_analytics.product_user_day(account_id,day_utc) values(%s,current_date-1)',(p[1],))
            future.result()
        self.assertFalse(self.q('select * from fca_analytics.product_user_day'))
        self.assertTrue(self.q("select 1 from fca_analytics.product_day where metric='gap'"))
        with self.assertRaises(deletion_gate.IdentityUnavailable), self.connection() as c:
            deletion_gate.require_user(c,p[1])

    def cohort(self,n):
        # This success fixture represents uninterrupted prior maintenance.
        self.q("insert into fca_analytics.product_day(day_utc,metric,cohort,value,complete) values(current_date-3,'closed',current_date-3,null,true)")
        self.q("""insert into fca_analytics.product_user_day(account_id,day_utc,first_activation,chats,families,vehicles)
          select id,current_date-31+i,i=0,1,array[1],array[1,2] from
          (select id,row_number() over(order by id) r from users) u cross join (values(0),(1),(7),(30)) t(i)
          where i=0 or u.r<=%s""",(n,))

    def test_concurrent_release(self):
        for _ in range(8):
            self.f.person(self.f.family)
        self.cohort(5)
        with ThreadPoolExecutor(4) as pool:
            self.assertTrue(any(list(pool.map(lambda _:a.maintain(self), range(4)))))
        snapshot="select metric,value from fca_analytics.product_day where metric like 'release.%' and day_utc=current_date-1 order by metric"
        old=self.q(snapshot)
        with self.connection() as c:
            day=c.execute('select current_date-1').fetchone()[0]
            self.assertEqual(a.released_retention(c,day),dict(status='published',n=10,d1=5,d7=5,d30=5))
        self.assertEqual(self.q("""select count(*),count(value) from fca_analytics.product_day
            where metric like 'release.%' and day_utc=current_date-2"""),[(4,4)])
        for change in ('delete from','update'):
            with self.assertRaises(self.f.psycopg.errors.RaiseException):
                self.q(change+' fca_analytics.product_day '+('set value=1' if change=='update' else '')+
                       " where metric='release.n'")
        self.assertEqual(old,[('release.d1',5),('release.d30',5),('release.d7',5),('release.n',10)])
        self.q('delete from fca_analytics.product_user_day')
        self.assertTrue(a.maintain(self))
        self.assertEqual(self.q(snapshot),old)
        with self.assertRaises(ValueError),self.connection() as c:
            a.close_days(c,'production')

    def test_small_complement_purge_replay(self):
        for _ in range(8):
            self.f.person(self.f.family)
        self.cohort(6)
        self.q('insert into fca_analytics.product_user_day(day_utc,account_id) select current_date-33,id from users')
        self.assertTrue(a.maintain(self))
        self.assertFalse(self.q('select 1 from fca_analytics.product_user_day where day_utc<=current_date-33'))
        self.q('delete from fca_analytics.product_user_day where account_id=(select min(id) from users) and not first_activation')
        self.assertTrue(a.maintain(self))
        self.assertEqual(self.q("select count(*),count(value) from fca_analytics.product_day where metric like 'release.%' and day_utc=current_date-1"),[(4,4)])

    def test_exact_pattern_intersections(self):
        for _ in range(22):
            self.f.person(self.f.family)
        self.cohort(0)
        ids = [x[0] for x in self.q('select id from users order by id')]
        for d,selected in [(1,set(range(12))), (7,set(range(6))|set(range(12,18))),
                           (30,{0,18}|set(range(6,11))|set(range(12,17)))]:
            self.q("""insert into fca_analytics.product_user_day(account_id,day_utc,chats)
                   select id,current_date-31+%s,1 from users where id=any(%s)""",
                   (d,[ids[i] for i in selected]))
        self.assertTrue(a.maintain(self))
        self.assertEqual(self.q("""select count(*),count(value) from fca_analytics.product_day
            where metric like 'release.%' and day_utc=current_date-1"""),[(4,4)])

    def test_chat_replay_and_projection(self):
        f = self.f
        u = f.creator[1]
        for result in ('{"status":"completed","assistant_message":{}}',
                       '{"status":"completed","assistant_message":{},"recovery_receipt":"proposal_saved"}',
                       '{"status":"completed","assistant_message":{},"proposals":[{}]}'):
            self.q("insert into chat_requests(user_id,family_id,status,final_response) values(%s,%s,'processing',%s)",(u,f.family,result))
            self.q("update chat_requests set status='completed'")
        self.assertEqual(self.q('select chats from fca_analytics.product_user_day'),[(1,)])
        self.q("""update fca_analytics.product_user_day set day_utc=current_date-1,vehicles=array[7,9];
            insert into fca_analytics.product_user_day(account_id,day_utc,chats,families,vehicles)
            select id,current_date-7,1,array[2],array[9,11] from users""")
        self.assertTrue(a.maintain(self))
        self.assertEqual(self.q("""select value from fca_analytics.product_day where day_utc=current_date-1
            and metric in ('confirmed.families.7','confirmed.users.7','confirmed.vehicles.7') order by metric"""),
            [(2,),(2,),(3,)])
        self.q("update fca_analytics.product_user_day set vehicles=array[7] where day_utc=current_date-1")
        self.assertTrue(a.maintain(self))
        self.assertEqual(self.q("select value,revision from fca_analytics.product_day where day_utc=current_date-1 and metric='confirmed.vehicles.1'"),[(1,2)])

    def test_partial_gap_and_publication_failure(self):
        self.q("insert into fca_analytics.product_day values(current_date-4,'gap',current_date-4,null,false,1)")
        self.assertTrue(a.maintain(self))
        with self.connection() as c:
            day=c.execute('select current_date-1').fetchone()[0]
            self.assertEqual(a.released_retention(c,day),dict(status='partial'))
        self.assertEqual(self.q("""select complete from fca_analytics.product_day
          where day_utc=current_date-1 and metric='confirmed.users.30'"""),[(False,)])

    def test_vehicle_canonical_no_admission_inflation(self):
        f=self.f
        f.vehicle()
        v=self.q('select id from vehicles')[0][0]
        u=f.creator[1]
        refs=[]
        for _ in range(2):
            refs.append(self.q("""insert into vehicle_events
             (event_id,family_id,vehicle_id,user_id,source,event_type,occurred_at,received_at,admission_outcome)
             values(gen_random_uuid(),%s,%s,%s,'legacy_shortcut','take',now()-interval '1 day',
             now()-interval '1 day','accepted') returning event_id""",(f.family,v,u))[0][0])
        self.q("""insert into vehicle_driver_sessions(session_ref,family_id,vehicle_id,user_id,
             started_at,start_event_id) values(gen_random_uuid(),%s,%s,%s,now()-interval '1 day',%s)""",
             (f.family,v,u,refs[0]))
        self.assertTrue(a.maintain(self))
        s="select value,revision from fca_analytics.product_day where metric='canonical.take' and day_utc=current_date-1"
        self.assertEqual(self.q(s),[(1,1)])
        self.q('delete from vehicle_driver_sessions')
        self.assertTrue(a.maintain(self))
        self.assertEqual(self.q(s),[(0,2)])
        self.assertFalse(self.q('select * from fca_analytics.product_user_day'))

    def test_role_writer_and_summary_delete_race(self):
        f=self.f
        self.q('grant usage on schema '+f.schema+' to service_role')
        self.q('grant select,update on users to service_role')
        self.q('grant insert,select on reservations to service_role')
        self.q('grant usage on all sequences in schema '+f.schema+' to service_role')
        with self.connection() as c:
            c.execute('set local role service_role')
            c.execute("insert into reservations(user_id,status) values(%s,'active')",(f.member[1],))
            self.assertEqual(c.execute("select created from fca_analytics.product_user_day").fetchone(),(1,))
        self.q("update fca_analytics.product_user_day set day_utc=current_date-1")
        with ThreadPoolExecutor(1) as pool, self.connection() as c:
            c.execute("set transaction isolation level repeatable read")
            day=c.execute('select current_date-1').fetchone()[0]
            pool.submit(f.delete,f.member).result()
            a._roll(c,day,day-a.timedelta(days=40))
        self.assertFalse(self.q("select * from fca_analytics.product_user_day"))
        self.assertTrue(a.maintain(self))
        self.assertEqual(self.q("""select value,complete from fca_analytics.product_day
            where metric='confirmed.users.1' and day_utc=current_date-1"""),[(0,False)])

    def test_atomic_failure_does_not_undo_retention(self):
        self.q("insert into fca_analytics.product_user_day(account_id,day_utc) select id,current_date-33 from users")
        with patch.object(a,'_retention',side_effect=RuntimeError('fault')):
            self.assertFalse(a.maintain(self))
        self.assertFalse(self.q("select * from fca_analytics.product_user_day"))
        self.assertFalse(self.q("select 1 from fca_analytics.product_day where metric='closed'"))
        self.assertTrue(a.maintain(self))

    def test_concurrent_first_success_and_real_contention(self):
        u=self.f.person(self.f.family)[1]
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _: self.q(
                "insert into reservations(user_id,status) values(%s,'active')",(u,)),range(4)))
        self.assertEqual(self.q("""select created,first_activation from fca_analytics.product_user_day
            where account_id=%s""",(u,)),[(4,True)])
        with self.assertRaises(self.f.psycopg.errors.LockNotAvailable), self.connection() as holder:
            holder.execute("select 1 from fca_analytics.product_user_day where account_id=%s for update",(u,))
            with self.connection() as writer:
                writer.execute("set local lock_timeout='100ms'")
                writer.execute("insert into reservations(user_id,status) values(%s,'active')",(u,))
        with self.assertRaises(self.f.psycopg.errors.SerializationFailure), self.connection() as writer:
            writer.execute('set transaction isolation level repeatable read')
            writer.execute("select 1 from fca_analytics.product_user_day where account_id=%s",(u,))
            self.q("insert into reservations(user_id,status) values(%s,'active')",(u,))
            writer.execute("insert into reservations(user_id,status) values(%s,'active')",(u,))
        self.assertEqual(self.q("select count(*) from reservations where user_id=%s",(u,)),[(5,)])
        self.assertEqual(self.q("select created from fca_analytics.product_user_day where account_id=%s",(u,)),[(5,)])

    def test_retention_cutoffs(self):
        self.q("""insert into fca_analytics.product_day(day_utc,metric,cohort,value,complete)
            select d,'old',d,1,true from (values
              ((current_date-interval '13 months')::date),
              ((current_date-interval '13 months')::date-1)) dates(d)""")
        self.q("""insert into fca_analytics.product_user_day(day_utc,account_id)
               select current_date-i,id from users cross join (values(32),(33)) t(i)""")
        self.assertTrue(a.maintain(self))
        self.assertEqual(self.q("select count(*) from fca_analytics.product_day where metric='old'"),[(1,)])
        self.assertEqual(self.q("select distinct current_date-day_utc from fca_analytics.product_user_day"),[(32,)])

    def test_closed_export_and_missing_fence(self):
        from product_summary import summary
        for _ in range(8):
            self.f.person(self.f.family)
        self.cohort(5)
        self.q("insert into fca_analytics.product_day values(current_date-9,'missing',current_date-9,null,false,1)")
        self.assertTrue(a.maintain(self))
        original = summary(self,'development')
        self.assertEqual(original['retention'],{'status':'partial'})
        self.assertEqual(original['activity'],'partial')
        self.q("delete from fca_analytics.product_day where metric='missing'")
        self.f.person(self.f.family)
        self.assertTrue(a.maintain(self))
        self.assertEqual(summary(self,'development'),original)
        with self.assertRaises(ValueError):
            summary(self,'production')
        self.q("insert into fca_analytics.product_user_day(account_id,day_utc) select id,current_date-33 from users")
        with self.assertRaises(ValueError):
            summary(self,'development')
        self.assertTrue(a.maintain(self))
        self.assertEqual(summary(self,'development'),original)

    def test_internal_endpoint(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import product_summary as api
        app=FastAPI()
        app.include_router(api.router)
        path='/internal/v1/product-summary'
        key='x'*48
        headers={'authorization':'Bearer '+key,'x-product-environment':'development'}
        with patch.dict(os.environ,FCA_PRODUCT_READ_DEVELOPMENT=key), patch('database.pool',self):
            with TestClient(app,base_url='https://testserver') as client:
                for auth,url in [({},path),(headers,path+'?segment=any'),
                                 (dict(headers,authorization='Bearer bad'),path),
                                 ({**headers,'x-product-environment':'production'},path)]:
                    r=client.get(url,headers=auth)
                    self.assertEqual(r.status_code,403)
                    self.assertIn('no-store',r.headers['cache-control'])
                self.assertEqual(client.get(path,headers=headers).status_code,503)
                self.assertTrue(a.maintain(self))
                r=client.get(path,headers=headers)
                self.assertEqual(r.status_code,200)
                self.assertLess(len(r.content),16384)
                self.assertNotIn(key,r.text)
                self.assertEqual(set(r.json()['scope']),{'accounts','families','vehicles'})
                with patch.object(api,'summary',return_value={'unsafe':'x'*17000}):
                    self.assertEqual(client.get(path,headers=headers).status_code,503)
            with TestClient(app) as client:
                self.assertEqual(client.get(path,headers=headers).status_code,403)

    def test_intent_cannot_be_asserted_by_client(self):
        for value in ('manual','carplay','native','legacy_shortcut','return',None):
            self.assertEqual(a.vehicle_intent(value),'unknown')
        for value in ('handover','vehicle_switch','current_state_reconciliation'):
            self.assertEqual(a.vehicle_intent(value),'automatic')

    def test_business_snapshot(self):
        from product_summary import summary
        for _ in range(18):
            self.f.person(self.f.family)
        self.cohort(6)
        self.q("update fca_analytics.product_user_day set chats=2 where day_utc=current_date-1")
        self.assertTrue(a.maintain(self))
        x = summary(self,'development')
        self.assertEqual(x['v'],3)
        m = x['metrics']
        self.assertEqual(len(m),22)
        self.assertEqual(m['users1'],6)
        self.assertEqual(m['chats'],12)
        self.assertEqual(m['families1'],1)
        self.assertEqual(m['users7'],6)
        self.assertEqual(m['daily_hit'],0)
        self.q("update fca_analytics.product_user_day set chats=4")
        self.assertTrue(a.maintain(self))
        self.assertEqual(summary(self,'development'),x)

    def test_fixed_month_and_quota(self):
        import datetime
        for _ in range(18):
            self.f.person(self.f.family)
        day = datetime.date(2026, 1, 31)
        self.q("update fca_analytics.product_day set day_utc='2025-12-01',cohort='2025-12-01'")
        self.q("""insert into fca_analytics.product_day(day_utc,metric,cohort,value,complete)
            select %s,metric,%s,20,true from unnest(array['scope.accounts','scope.families',
            'scope.vehicles']) metric""",(day,day))
        self.q("""insert into fca_analytics.product_user_day(account_id,day_utc,chats,daily_hit,families)
            select id,%s,2,r<=5,array[1] from (select id,row_number() over(order by id) r
            from users) u where r<=10""",(day,))
        self.q("""insert into ai_provider_calls select 'development',account_id,n,%s,%s,s
            from fca_analytics.product_user_day cross join (values(1,'done'),(1,'done'),
            (2,'cancelled')) x(n,s)""",(day,day.replace(day=1)))
        with self.connection() as c:
            a._roll(c, day, datetime.date(2025,12,1))
            a._freeze_business(c, day, 'development')
        m = dict(self.q("""select metric,value from fca_analytics.product_day
            where metric like 'scope.exact.%'"""))
        self.assertEqual(m['scope.exact.usersMonth'],10)
        self.assertEqual(m['scope.exact.familiesMonth'],1)
        self.assertEqual(m['scope.exact.usage'],10)
        self.assertEqual(m['scope.exact.daily_hit'],5)

    def exact_population(self, n):
        from product_summary import summary
        for _ in range(max(0, n-2)):
            self.f.person(self.f.family)
        self.q("update users set auth_user_id=null where id not in (select id from users order by id limit %s)", (n,))
        self.q("insert into fca_analytics.product_day values(current_date-3,'closed',current_date-3,null,true,1)")
        self.q("""insert into fca_analytics.product_user_day(day_utc,account_id,chats,first_activation,families,vehicles)
            select current_date-d,id,case when d=1 then 7 else 1 end,d=31,array[1],array[1]
            from users cross join unnest(array[31,30,24,1]) d where auth_user_id is not null""")
        self.assertTrue(a.maintain(self))
        x = summary(self,'development')
        self.assertEqual(x['scope']['accounts'], n)
        self.assertEqual(x['retention'],dict(status='observed',n=n,d1=n,d7=n,d30=n))
        m = x['metrics']
        for window in ('1','7','30'):
            self.assertEqual(m['users'+window],n)
            self.assertEqual(m['families'+window],int(n>0))
            self.assertEqual(m['vehicles'+window],int(n>0))
        self.assertEqual(m['chats'],7*n)
        for k in ('new','first','created','changed','cancelled','usage','daily_hit','monthly_hit','take','return'):
            self.assertEqual(m[k],0,k)
        for k in ('usersMonth','familiesMonth'):
            self.assertEqual(m[k], (n if k=='usersMonth' else int(n>0))
                             if self.q('select extract(day from current_date)=1')[0][0] else 'partial')
        self.assertEqual(len(m),22)
        with self.assertRaises(self.f.psycopg.errors.RaiseException):
            self.q("update fca_analytics.product_day set value=12 where metric='scope.exact.chats'")

    def test_zero_population(self):
        self.exact_population(0)

    def test_single_population(self):
        self.exact_population(1)

    def test_three_population(self):
        self.exact_population(3)

    def test_five_population(self):
        self.exact_population(5)

    def test_ten_population(self):
        self.exact_population(10)

    def test_preexisting_publication_is_not_reinterpreted(self):
        from product_summary import summary
        self.q("""insert into fca_analytics.product_day(day_utc,metric,cohort,value,complete)
            select current_date-1,k,current_date-1,5,true from unnest(array[
            'scope.at','scope.accounts','scope.families','scope.vehicles','scope.biz.users1']) k""")
        self.assertTrue(a.maintain(self))
        with self.assertRaises(ValueError):
            summary(self,'development')
        self.assertEqual(self.q("select value from fca_analytics.product_day where metric='scope.biz.users1'"),[(5,)])
        self.assertFalse(self.q("select 1 from fca_analytics.product_day where metric like 'scope.exact.%'"))

    def test_vehicle_exact_return_and_replay(self):
        from product_summary import summary
        self.f.vehicle()
        args = (self.f.family, self.q('select id from vehicles')[0][0], self.f.creator[1])
        take = None
        for kind in ('take', 'return'):
            event = self.q("""insert into vehicle_events
                (event_id,family_id,vehicle_id,user_id,source,event_type,occurred_at,received_at,
                 admission_outcome,take_event_id)
                values(gen_random_uuid(),%s,%s,%s,'legacy_shortcut',%s,current_date-1,
                       current_date-1,'accepted',%s) returning event_id""", (*args,kind,take))[0][0]
            if kind == 'take':
                take = event
        self.q("""insert into vehicle_driver_sessions(session_ref,family_id,vehicle_id,user_id,
            started_at,start_event_id,ended_at,end_event_id,end_reason)
            values(gen_random_uuid(),%s,%s,%s,current_date-1,%s,current_date-1+interval '1 hour',%s,'return')""",
            (*args,take,event))
        for _ in range(2):
            self.assertTrue(a.maintain(self))
            m = summary(self,'development')['metrics']
            self.assertEqual((m['take'],m['return'],m['first']),(1,1,0))

    def test_booking_changes_once(self):
        f = self.f
        ref = f.create()['reservation_ref']
        f.END = '2030-01-11T11:30:00'
        self.assertTrue(f.update(ref)['success'])
        self.q("update reservations set start_time=start_time")
        self.assertTrue(f.cancel(ref)['success'])
        self.assertEqual(self.q('select created,changed,cancelled from fca_analytics.product_user_day'),[(1,1,1)])

    def test_year_boundary_rolling_and_calendar_differ(self):
        from datetime import date
        day = date(2026,12,31)
        self.q("update fca_analytics.product_day set day_utc='2026-11-01',cohort='2026-11-01'")
        self.q("""insert into fca_analytics.product_user_day(day_utc,account_id,chats,families)
            select '2026-12-01',min(id),1,array[1] from users""")
        with self.connection() as c:
            a._roll(c,day,date(2026,11,1))
            a._freeze_business(c,day,'development')
        m = dict(self.q("select metric,value from fca_analytics.product_day where metric like 'scope.exact.%'"))
        self.assertEqual((m['scope.exact.usersMonth'],m['scope.exact.users30']),(1,0))
        self.assertEqual((m['scope.exact.familiesMonth'],m['scope.exact.families30']),(1,0))
