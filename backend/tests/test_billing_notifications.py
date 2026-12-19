"""Billing plus the real native outbox and leases. No external delivery."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from time import monotonic
from dataclasses import replace
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import billing_notifications as notices
import native_push_worker as worker
from native_push_refresh import RefreshError
from native_push_security import token_context
from native_push_fcm import Result
from identity import AuthenticatedSupabaseUser
from tests.test_native_push import CONFIG
import test_billing_lifecycle as life
from test_billing_schema import ROOT
from test_billing_processing import ProcessingCases
from test_billing_api import ApiCases
from test_billing_recovery import RecoveryCases


class Notices(RecoveryCases, ApiCases, ProcessingCases, life.Lifecycle):
    database = 'fca_notices_synthetic'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c=cls.c
        from test_billing_quota import PlusQuota
        # Replace the empty lifecycle stub with the real budget and consent schema.
        c.execute("DROP TABLE ai_call_permits")
        PlusQuota.setup_budget.__func__(cls)
        c.execute("""
          ALTER TABLE users ADD COLUMN IF NOT EXISTS name text;
          CREATE TABLE vehicles(id integer PRIMARY KEY,family_id integer,display_name text);
          ALTER TABLE vehicle_events ADD COLUMN event_id uuid PRIMARY KEY,ADD COLUMN vehicle_id integer, ADD COLUMN event_type text,
                       ADD UNIQUE(event_id,user_id,vehicle_id,family_id);
          ALTER TABLE reservations ADD COLUMN reservation_ref uuid UNIQUE;
          CREATE TABLE vehicle_maintenance(maintenance_ref uuid UNIQUE);
        """)
        src=(ROOT/'2026101801_native_push_foundation.sql').read_text()
        start='CREATE TABLE public.native_push_installations ('
        c.execute(start+src.split(start,1)[1].split('-- Remove inherited default grants',1)[0])
        c.execute("SET ROLE postgres")
        c.execute((ROOT/'2026101901_native_push_reminders.sql').read_text())
        c.execute("""REVOKE ALL ON native_push_events,native_push_deliveries,native_push_installations
                     FROM PUBLIC,anon,authenticated,service_role;
                     ALTER TABLE native_push_events ENABLE ROW LEVEL SECURITY;
                     ALTER TABLE native_push_deliveries ENABLE ROW LEVEL SECURITY;
                     ALTER TABLE native_push_installations ENABLE ROW LEVEL SECURITY""")
        migration=(ROOT/'2026121803_billing_notifications.sql').read_text()
        # A name collision after the table rewrite must restore the old event constraint.
        before=c.execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conrelid='native_push_events'::regclass AND conname='native_push_events_kind_source_check'""").fetchone()
        c.execute("CREATE INDEX native_push_billing_person ON native_push_events(event_type)")
        with unittest.TestCase().assertRaises(cls.pg.errors.DuplicateTable):
            c.execute(migration)
        c.execute("ROLLBACK")
        after=c.execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conrelid='native_push_events'::regclass AND conname='native_push_events_kind_source_check'""").fetchone()
        if not before or before!=after or c.execute("""SELECT FROM information_schema.columns
            WHERE table_schema='public' AND table_name='billing_plus_limits'
              AND column_name='notifications_enabled'""").fetchone() is not None:
            raise AssertionError('incomplete notification rollback')
        c.execute("DROP INDEX native_push_billing_person")
        c.execute(migration)

        c.execute("RESET ROLE")

    @contextmanager
    def connection(self, **kwargs):
        # Native worker uses the private database connection. FamilyBilling
        # writes still run as service_role through the inherited session().
        with self.pg.connect(self.dsn) as c:
            yield c

    def setUp(self):
        self.c.execute('TRUNCATE native_push_events,native_push_installations,vehicles,vehicle_events,ai_consents,ai_budget_policies CASCADE')
        super().setUp()
        self.enterContext(patch.dict(os.environ,FCA_BILLING_NOTIFICATIONS_ENABLED='1',
                                        NATIVE_PUSH_ENABLED='true',NATIVE_PUSH_ENVIRONMENT='dev'))
        self.c.execute("UPDATE billing_plus_limits SET notifications_enabled=true")

    def install(self,uid,platform='android'):
        ref=uuid4()
        token='synthetic-'+str(ref)
        self.c.execute("""INSERT INTO native_push_installations(installation_ref,user_id,platform,provider,
           provider_project,generation,token_ciphertext,token_fingerprint,encryption_key_id,status,verified_at)
           VALUES(%s,%s,%s,'fcm',%s,1,%s,%s,%s,'active',now())""",
           (ref,uid,platform,CONFIG.project,CONFIG.seal(token,token_context(uid,ref)),CONFIG.fingerprint(token),CONFIG.key_id))
        return ref

    def ask(self, platform='android'):
        self.start()
        self.c.execute("UPDATE families SET created_by_user_id=2 WHERE id=10")
        self.c.execute("UPDATE users SET family_id=NULL WHERE id=1")
        self.ref=self.install(1,platform)
        self.manager=self.install(2)
        return self.request([], 'change',5,actor=2)

    def claim(self):
        claim=worker.claim_delivery(self,CONFIG.project)
        self.assertIsNotNone(claim)
        return claim

    def read(self,uid,ref):
        with self.connection() as c:
            return notices.inbox(c,AuthenticatedSupabaseUser(self.actors[uid][1]),CONFIG,ref,1)['items']

    def test_registration_after_departure(self):
        import native_push_registration as registration
        from native_push_security import nonce_context
        from identity import CurrentUser
        self.c.execute("UPDATE users SET family_id=NULL WHERE id=1")
        owner=CurrentUser(1,'synthetic',None,auth_user_id=str(self.actors[1][1]))
        ref=uuid4()
        with self.connection() as c:
            reply=registration.begin(c,owner,CONFIG,installation_ref=ref,request_id=uuid4(),
                                     platform='android',token='synthetic-'+str(ref))
        challenge=reply['challenge_ref']
        cipher=self.one("SELECT nonce_ciphertext FROM native_push_registration_challenges WHERE challenge_ref=%s",challenge)
        nonce=CONFIG.open(cipher,CONFIG.key_id,nonce_context(1,challenge))
        with self.connection() as c:
            result=registration.confirm(c,owner,CONFIG,installation_ref=ref,challenge_ref=challenge,nonce=nonce)
        self.assertEqual(result['code'],'ACTIVE')

    def test_payer_without_family_and_retry(self):
        op=self.ask()
        claim=self.claim()
        token,data,end,platform=worker.delivery_payload(self,CONFIG,claim)
        self.assertEqual(data,{'kind':'account_refresh','version':'1'})
        self.assertEqual(platform,'android')
        worker.finish_delivery(self,claim,Result('provider_unavailable'))
        self.assertEqual(self.one("SELECT status FROM native_push_deliveries WHERE delivery_ref=%s",claim[0]),'retry_wait')
        self.c.execute("UPDATE native_push_deliveries SET next_attempt_at=now() WHERE delivery_ref=%s",(claim[0],))
        second=self.claim()
        self.assertNotEqual(second[1],claim[1])
        self.assertIsNone(worker.delivery_payload(self,CONFIG,claim))
        self.assertEqual(worker.delivery_payload(self,CONFIG,second)[1],data)
        worker.finish_delivery(self,second,Result('accepted'))
        item,=self.read(1,self.ref)
        self.assertEqual(item['type'],'billing_request')
        self.assertEqual(set(item),{'type','occurred_at','expires_at','event_ref'})
        with self.assertRaises(RefreshError):
            self.read(2,self.ref)
        self.approve(op)
        self.approve(op)
        self.assertEqual(self.read(1,self.ref),[])
        self.assertEqual(self.one("SELECT count(*) FROM native_push_events WHERE event_type='billing_approved'"),1)
        result=self.claim()
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,result))
        self.assertEqual(self.read(2,self.manager)[0]['type'],'billing_approved')

    def test_decline_private(self):
        op=self.ask('ios')
        claim=self.claim()
        data=worker.delivery_payload(self,CONFIG,claim)[1]
        self.assertEqual(data,{'kind':'event','version':'1','installation_ref':str(self.ref),
            'alert':{'title':'FCA Plus','body':'בקשה לשינוי מסלול ממתינה לאישורך'}})
        with self.session() as f:
            f.decline(self.key,self.actors[1],op)
        self.assertIsNone(worker.delivery_payload(self,CONFIG,claim))
        self.assertEqual(self.one("SELECT billing_recipient FROM native_push_events WHERE event_type='billing_declined'"),2)

    def test_manager_changes_during_lease(self):
        self.ask()
        claim=self.claim()
        with ThreadPoolExecutor(1) as jobs:
            with self.c.transaction():
                self.c.execute("UPDATE families SET created_by_user_id=3 WHERE id=10")
                pending=jobs.submit(worker.delivery_payload,self,CONFIG,claim)
                end=monotonic()+0.8
                while not self.one("""SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted
                        AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))"""):
                    self.assertLess(monotonic(),end)
            self.assertIsNone(pending.result(timeout=4))
        worker.finish_delivery(self,claim,Result('provider_unavailable'))
        self.assertEqual(self.one("SELECT status FROM native_push_deliveries WHERE delivery_ref=%s",claim[0]),'cancelled')
        self.assertFalse(self.one("SELECT bool_or(billing_push_allowed(e)) FROM native_push_events e"))

    def test_deleting_and_deleted(self):
        self.ask()
        claim=self.claim()
        life.deletion.confirm(self,self.actors[1][1])
        self.assertIsNone(worker.delivery_payload(self,CONFIG,claim))
        self.assertTrue(life.deletion.cleanup(self,self.actors[1][1]))
        self.assertEqual(self.one("SELECT count(*) FROM native_push_events WHERE billing_recipient=1"),0)
        self.assertIsNone(worker.delivery_payload(self,CONFIG,claim))

    def test_rotation_and_wrong_project(self):
        self.ask()
        claim=self.claim()
        self.assertIsNone(worker.delivery_payload(self,replace(CONFIG,project='other'),claim))
        self.c.execute("UPDATE native_push_installations SET generation=2 WHERE user_id=1")
        self.assertIsNone(worker.delivery_payload(self,CONFIG,claim))
        with self.assertRaises(RefreshError):
            self.read(1,self.ref)

    def test_no_replay_uncertain(self):
        self.ask()
        claim=self.claim()
        worker.finish_delivery(self,claim,Result('transport_uncertain'))
        self.assertIsNone(worker.claim_delivery(self,CONFIG.project))
        self.assertEqual(self.one("SELECT status FROM native_push_deliveries WHERE delivery_ref=%s",claim[0]),'failed')

    def schedule(self, seconds):
        s=self.start(5,seconds)
        self.request([2,3,4,5])
        self.install(5)
        change=replace(s.snapshot,renewal='scheduled_change',scheduled_product=self.products[3],
                       effective_at=s.snapshot.until,verified_at=self.one("SELECT now()"))
        self.change(change)
        return s,change

    def test_reselection_after_schedule(self):
        self.schedule(172800)
        self.request([3,4,5],'next_period')
        self.assertEqual(self.c.execute("""SELECT billing_recipient,status FROM native_push_events
            ORDER BY billing_recipient""").fetchall(),[(1,'pending')]*2+[(2,'pending')]*2+[(5,'cancelled')]*2)

    def test_downgrade_and_cancel(self):
        s,change=self.schedule(172800)
        self.change(change)
        with self.assertRaises(life.Conflict):
            self.change(s.snapshot)
        self.assertEqual(self.c.execute("""SELECT event_type,billing_recipient FROM native_push_events
                     ORDER BY occurred_at,billing_recipient""").fetchall(),[('billing_plan',1),('billing_downgrade',5),('billing_plan_due',1),('billing_reminder',5)])
        self.assertEqual(self.one("SELECT occurred_at FROM native_push_events WHERE event_type='billing_reminder'"),
                         change.until-life.timedelta(hours=24))
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,self.claim()))
        self.change(replace(s.snapshot,verified_at=self.one("SELECT now()")))
        self.assertEqual(self.one("SELECT count(*) FROM native_push_deliveries WHERE status='pending'"),0)
        self.assertEqual(self.one("SELECT count(*) FROM native_push_events WHERE status='cancelled'"),4)

    def test_due_reminder_and_selection(self):
        s=self.start(5,86402)
        self.request([2,3,4,5])
        self.install(2)
        op=self.request([5,4,3],'change',3)
        self.approve(op)
        self.approve(op,dispatch=True)
        self.change(replace(s.snapshot,renewal='scheduled_change',scheduled_product=self.products[3],
                    effective_at=s.snapshot.until,verified_at=self.one("SELECT now()")),operation=op)
        self.assertEqual(self.one("SELECT billing_recipient FROM native_push_events WHERE event_type='billing_reminder'"),2)
        claim=self.claim()
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,claim))
        worker.finish_delivery(self,claim,Result('accepted'))
        self.c.execute("""SELECT pg_sleep(greatest(0,extract(epoch FROM
            (occurred_at-clock_timestamp())))) FROM native_push_events WHERE event_type='billing_reminder'""")
        due=self.claim()
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,due))
        self.assertEqual(self.one("""SELECT event_type FROM native_push_events JOIN native_push_deliveries
            USING(event_ref) WHERE delivery_ref=%s""",due[0]),'billing_reminder')

    def test_late_schedule_once(self):
        self.schedule(3600)
        self.assertEqual(self.one("SELECT count(*) FROM native_push_events"),2)
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,self.claim()))

    def test_expiry_and_private_acl(self):
        self.start(seconds=1.5)
        self.install(1)
        self.request([], 'change',5)
        with self.session() as f:
            self.assertFalse(f.db.execute("""SELECT has_table_privilege(current_user,
                'native_push_events','SELECT,INSERT') OR has_function_privilege(current_user,
                'billing_push_emit(text,integer,uuid,uuid,uuid,timestamptz,timestamptz)','EXECUTE')""").fetchone()[0])
        self.wait_end()
        claim=self.claim()
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,claim))
        self.assertEqual(self.one("""SELECT event_type FROM native_push_events JOIN native_push_deliveries
            USING(event_ref) WHERE delivery_ref=%s""",claim[0]),'billing_expired')

    def test_atomic_abort_and_disabled(self):
        self.start()
        with self.assertRaises(RuntimeError), self.session() as f:
            f.request(self.key,self.state().version,self.actors[1],uuid4(),[],action='change',target=self.products[5])
            raise RuntimeError('abort')
        self.assertEqual(self.one("SELECT count(*) FROM native_push_events"),0)
        self.c.execute("UPDATE billing_plus_limits SET notifications_enabled=false")
        self.request([], 'change',5)
        self.assertEqual(self.one("SELECT count(*) FROM native_push_events"),0)

    def messages(self):
        return self.c.execute("""SELECT billing_recipient,event_type FROM native_push_events
            ORDER BY billing_recipient,event_type""").fetchall()

    def test_mixed_queue(self):
        from native_push_outbox import produce
        self.start()
        self.install(1)
        self.c.execute("INSERT INTO vehicles VALUES(99,10,'synthetic')")
        source=self.one("""INSERT INTO vehicle_events(event_id,user_id,vehicle_id,family_id,event_type,
            admission_outcome,occurred_at) VALUES(gen_random_uuid(),2,99,10,'take','accepted',now())
            RETURNING event_id""")
        with self.c.transaction():
            self.assertTrue(produce(self.c,source,fast=True,transition='opened'))
        self.request([], 'change',5)
        with ThreadPoolExecutor(2) as jobs:
            leases=list(jobs.map(lambda _:self.claim(),range(2)))
        self.assertNotEqual(leases[0][0],leases[1][0])
        self.assertCountEqual([worker.delivery_payload(self,CONFIG,x)[1]['kind'] for x in leases],
                              ['account_refresh','refresh'])
        for lease in leases:
            worker.finish_delivery(self,lease,Result('accepted'))
        self.assertIsNone(worker.claim_delivery(self,CONFIG.project))

    def test_policy_journey(self):
        from test_billing_quota import PlusQuota
        from types import SimpleNamespace
        from psycopg_pool import ConnectionPool
        import ai_consent, ai_capacity, ai_budget, chat_ads
        self.enterContext(patch.dict(os.environ,FCA_BILLING_QUOTAS_ENABLED='1'))
        pool=self.enterContext(ConnectionPool(self.dsn,min_size=1,max_size=2,
            kwargs={'options':'-c role=service_role','prepare_threshold':None}))
        user=SimpleNamespace(user_id=2,family_id=10)
        self.c.execute("INSERT INTO ai_budget_policies VALUES('development',true,10000,1,2,now())")
        self.c.execute("UPDATE billing_plus_limits SET enabled=true,daily_messages=3,monthly_messages=4")
        self.c.execute("INSERT INTO ai_consents SELECT id,'granted',%s,1,now() FROM auth.users",(ai_consent.VERSION,))
        def consume():
            rid,token=PlusQuota.request(self)
            ai_capacity.acquire(pool,rid,token,'development',1)
        def check(plus):
            self.assertEqual(self.grant(2).plus,plus)
            self.assertEqual(chat_ads.policy_status(pool,user)['ads_allowed'],not plus)
        check(False)
        consume()
        state=self.start()
        self.request([2])
        check(True)
        self.install(2)
        consume()
        self.c.execute("UPDATE users SET family_id=20 WHERE id=2")
        check(False)
        self.c.execute("UPDATE users SET family_id=10 WHERE id=2")
        check(True)
        self.change(replace(state.snapshot,access='revoked',verified_at=self.one("SELECT now()")))
        check(False)
        with self.assertRaises(ai_budget.BudgetUnavailable) as err:
            consume()
        self.assertEqual(err.exception.code,'AI_USER_QUOTA_EXCEEDED')
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,self.claim()))
        self.assertEqual(self.one("SELECT count(*) FROM ai_provider_calls"),2)

    def test_issue_recovery_and_expiry(self):
        state=self.start()
        self.request([1,2,3])
        self.install(1)
        snap=state.snapshot
        def move(status):
            return self.change(replace(snap,access=status,verified_at=self.one("SELECT now()"),
                grace_until=snap.until+life.timedelta(hours=1) if status=='grace' else None))
        move('grace')
        self.assertEqual(self.messages(),[(1,'billing_issue')])
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,self.claim()))
        move('active')
        self.assertIn((1,'billing_recovered'),self.messages())
        self.c.execute("UPDATE families SET created_by_user_id=2 WHERE id=10")
        move('expired')
        self.assertEqual(self.messages(),[(1,'billing_ended'),(1,'billing_issue'),(1,'billing_recovered'),
                                           (2,'billing_family_end'),(3,'billing_lost')])

    def test_overlap_revocation(self):
        from test_billing_entitlements import Entitlements
        state=self.start()
        self.request([1,2,3])
        self.now=self.one("SELECT now()")
        Entitlements.source(self,store='play_store')
        self.install(3)
        revoked=replace(state.snapshot,access='revoked',verified_at=self.one("SELECT now()"))
        self.change(revoked)
        self.change(revoked)
        self.assertTrue(self.grant(2).plus)
        self.assertEqual(self.messages(),[(1,'billing_revoked'),(3,'billing_lost')])
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,self.claim()))

    def test_personal_refund_and_reconciliation(self):
        from test_billing_entitlements import Entitlements
        self.now=self.one("SELECT now()")
        sid=Entitlements.source(self)
        self.install(2)
        self.c.execute("""UPDATE billing_transactions SET transaction_status='refunded',
                      revoked_at=now(),verified_at=now() WHERE subscription_id=%s""",(sid,))
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,self.claim()))
        self.c.execute("UPDATE billing_subscriptions SET access_status='revoked' WHERE id=%s",(sid,))
        self.assertEqual(self.messages(),[(2,'billing_revoked')])

    def test_replacement_family_before_dispatch(self):
        from test_billing_entitlements import Entitlements
        state=self.start()
        self.request([2])
        self.install(2)
        self.change(replace(state.snapshot,access='expired',verified_at=self.one("SELECT now()")))
        claim=self.claim()
        self.now=self.one("SELECT now()")
        Entitlements.source(self,family=True,store='play_store')
        self.assertTrue(self.grant(2).plus)
        self.assertIsNone(worker.delivery_payload(self,CONFIG,claim))

    def test_renewal_silent(self):
        self.start(3,1)
        self.request([2])
        self.renew(3)
        self.assertTrue(self.grant(2).plus)
        self.assertEqual(self.messages(),[])

    def test_switches_preserve_paid_access(self):
        self.start()
        self.request([2])
        self.install(1)
        self.request([], 'change',5)
        lease=self.claim()
        self.c.execute('UPDATE billing_products SET enabled=false')
        self.assertTrue(self.grant(2).plus)
        self.assertIsNotNone(worker.delivery_payload(self,CONFIG,lease))
        with patch.dict(os.environ,FCA_BILLING_NOTIFICATIONS_ENABLED='0'):
            self.assertIsNone(worker.delivery_payload(self,CONFIG,lease))
        self.c.execute('UPDATE billing_plus_limits SET notifications_enabled=false')
        self.assertIsNone(worker.delivery_payload(self,CONFIG,lease))
        self.assertTrue(self.grant(2).plus)
