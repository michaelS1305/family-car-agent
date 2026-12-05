"""Synthetic PostgreSQL only. Exact migration and real lifecycle transactions."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import threading
import unittest
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from psycopg import sql
from tests import test_vehicle_lifecycle as fixtures
import vehicle_lifecycle as lifecycle
from vehicle_identity import VehicleIdentityError

MIGRATION = (Path(__file__).resolve().parents[2] /
             'supabase/manual_migrations/2026120401_vehicle_license_plates.sql').read_text()


@unittest.skipUnless(os.environ.get('PLATE_MIGRATION_TEST_URL'), 'Dedicated local migration database not configured')
class ActualMigrationTests(unittest.TestCase):
    def setUp(self):
        self.url = os.environ['PLATE_MIGRATION_TEST_URL']
        url = urlsplit(self.url)
        if url.hostname not in ('localhost', '127.0.0.1') or url.path != '/plate_migration_test':
            raise RuntimeError('Only disposable local plate_migration_test permitted')
        self.conn = psycopg.connect(self.url, autocommit=True)
        self.addCleanup(self.conn.close)
        self.assertEqual(self.conn.info.server_version // 10000, 17)
        self.conn.execute('''CREATE TABLE public.vehicles (
            id int PRIMARY KEY, family_id int NOT NULL, license_plate text,
            retired_at timestamptz, creation_fingerprint bytea,
            CONSTRAINT vehicles_license_plate_check CHECK(license_plate !~ '^[[:space:]]*$'));
            ALTER TABLE public.vehicles ENABLE ROW LEVEL SECURITY;
            CREATE POLICY fixture_read ON public.vehicles FOR SELECT USING (false);
            REVOKE ALL ON public.vehicles FROM PUBLIC;''')
        self.addCleanup(lambda: self.conn.execute('DROP TABLE public.vehicles'))

    def test_exact_migration_preserves_data_acl_rls_and_digest(self):
        self.conn.execute("INSERT INTO public.vehicles VALUES(1,1,'0012345',NULL,'\\x0102'),(2,2,'0012345',now(),'\\x0304')")
        before = self.conn.execute('SELECT * FROM public.vehicles ORDER BY id').fetchall()
        security = self.conn.execute("SELECT relacl,relrowsecurity,relowner FROM pg_class WHERE oid='public.vehicles'::regclass").fetchone()
        self.conn.execute(MIGRATION)
        self.assertEqual(before, self.conn.execute('SELECT * FROM public.vehicles ORDER BY id').fetchall())
        self.assertEqual(security, self.conn.execute("SELECT relacl,relrowsecurity,relowner FROM pg_class WHERE oid='public.vehicles'::regclass").fetchone())
        self.assertEqual(self.conn.execute("SELECT count(*) FROM pg_policies WHERE tablename='vehicles'").fetchone()[0], 1)
        for plate in (None, '123', '123456789', '１２３４５６７', '12-345-67', '1234567\n'):
            with self.subTest(plate=plate), self.assertRaises(psycopg.IntegrityError):
                self.conn.execute('INSERT INTO public.vehicles(id,family_id,license_plate) VALUES(3,3,%s)',(plate,))
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.conn.execute("UPDATE public.vehicles SET retired_at=NULL WHERE id=2")

    def test_preflight_invalid_or_duplicate_is_atomic(self):
        for rows in ["(1,1,NULL,NULL)", "(1,1,'12-345-67',NULL)",
                     "(1,1,'1234567',NULL),(2,2,'1234567',NULL)"]:
            self.conn.execute('TRUNCATE public.vehicles')
            self.conn.execute('INSERT INTO public.vehicles(id,family_id,license_plate,retired_at) VALUES '+rows)
            with self.assertRaises(psycopg.errors.RaiseException):
                self.conn.execute(MIGRATION)
            self.conn.execute('ROLLBACK')
            self.assertIsNone(self.conn.execute("SELECT to_regclass('public.vehicles_active_license_plate_key')").fetchone()[0])
            self.assertFalse(self.conn.execute("SELECT attnotnull FROM pg_attribute WHERE attrelid='public.vehicles'::regclass AND attname='license_plate'").fetchone()[0])

    def test_rollback_before_commit(self):
        self.conn.execute(MIGRATION.removesuffix('COMMIT;\n') + 'ROLLBACK;')
        self.assertIsNone(self.conn.execute("SELECT to_regclass('public.vehicles_active_license_plate_key')").fetchone()[0])


@unittest.skipUnless(os.environ.get('AI_TEST_DATABASE_URL'), 'Local PostgreSQL not configured')
class PlateBusinessTests(unittest.TestCase):
    connection = fixtures.LifecyclePostgresTests.connection
    drop_schema = fixtures.LifecyclePostgresTests.drop_schema
    query = fixtures.LifecyclePostgresTests.query
    person = fixtures.LifecyclePostgresTests.person
    delete = fixtures.LifecyclePostgresTests.delete
    call = fixtures.LifecyclePostgresTests.call
    payload = fixtures.LifecyclePostgresTests.payload
    event = fixtures.LifecyclePostgresTests.event
    device = fixtures.LifecyclePostgresTests.device

    def setUp(self):
        fixtures.LifecyclePostgresTests.setUp(self)
        # Lifecycle fixture is a unique synthetic schema. Exact public-file execution is tested above.
        self.query(MIGRATION.replace('public.', self.schema + '.').replace('BEGIN;', '').replace('COMMIT;', ''))
        self.base = self.payload()

    def create(self, plate='0012345', user=None, key=None):
        with self.connection() as conn:
            return lifecycle.create_vehicle(conn, user or self.current, {**self.base,'license_plate':plate},request_id=key or uuid4())

    def race(self, jobs):
        barrier = threading.Barrier(len(jobs))
        def run(job):
            barrier.wait()
            try: return job()
            except VehicleIdentityError as error: return error.code
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            return list(pool.map(run,jobs))

    def test_concurrent_create_cross_family_and_same_request(self):
        result = self.race([lambda:self.create(),lambda:self.create(user=self.outsider)])
        self.assertEqual(result.count('VEHICLE_LICENSE_PLATE_IN_USE'),1)
        self.assertEqual(self.query('SELECT count(*) FROM vehicles')[0][0],1)
        key=uuid4()
        result=self.race([lambda:self.create('7654321',key=key),lambda:self.create('76-543-21',key=key)])
        self.assertEqual(result[0].vehicle_ref,result[1].vehicle_ref)

    def test_same_family_duplicate_and_unrelated_unique_error(self):
        self.create()
        with self.assertRaises(VehicleIdentityError) as caught:self.create()
        self.assertEqual(caught.exception.code,'VEHICLE_LICENSE_PLATE_IN_USE')
        with self.connection() as conn, self.assertRaises(psycopg.errors.UniqueViolation):
            with lifecycle._creation_scope(conn,self.current) as bounded:
                bounded.execute('INSERT INTO vehicles SELECT * FROM vehicles')

    def test_concurrent_edits_and_unchanged_plate(self):
        a=self.create(); b=self.create('7654321',user=self.outsider)
        def update(v,u):return self.call(lifecycle.update_vehicle,v.vehicle_ref,{**self.base,'license_plate':'8888888'},user=u)
        result=self.race([lambda:update(a,self.current),lambda:update(b,self.outsider)])
        self.assertEqual(result.count('VEHICLE_LICENSE_PLATE_IN_USE'),1)
        self.assertEqual(len(self.query('SELECT DISTINCT license_plate FROM vehicles')),2)
        current=self.call(lifecycle.get_vehicle,a.vehicle_ref)
        self.call(lifecycle.update_vehicle,a.vehicle_ref,{**self.base,'license_plate':current.license_plate})

    def test_edit_races_create_and_ordinary_member_cannot_change(self):
        a=self.create()
        result=self.race([
            lambda:self.call(lifecycle.update_vehicle,a.vehicle_ref,{**self.base,'license_plate':'7777777'}),
            lambda:self.create('7777777',user=self.outsider)])
        self.assertEqual(result.count('VEHICLE_LICENSE_PLATE_IN_USE'),1)
        with self.assertRaises(VehicleIdentityError) as caught:
            self.call(lifecycle.update_vehicle,a.vehicle_ref,{**self.base,'license_plate':'9999999'},user=self.peer)
        self.assertEqual(caught.exception.status_code,403)

    def test_failed_unique_write_rolls_back_savepoint_and_keeps_outer_transaction_usable(self):
        a=self.create()
        with self.connection() as conn, conn.transaction():
            with self.assertRaises(VehicleIdentityError) as caught:
                lifecycle.create_vehicle(conn,self.outsider,self.base | {'license_plate':a.license_plate},request_id=uuid4())
            self.assertEqual(caught.exception.code,'VEHICLE_LICENSE_PLATE_IN_USE')
            self.assertNotIn(str(self.family),caught.exception.message)
            self.assertEqual(conn.execute('SELECT count(*) FROM vehicles').fetchone()[0],1)

    def test_deleting_ordinary_member_does_not_release_plate(self):
        self.create()
        self.delete(self.member)
        with self.assertRaises(VehicleIdentityError) as caught:self.create(user=self.outsider)
        self.assertEqual(caught.exception.code,'VEHICLE_LICENSE_PLATE_IN_USE')

    def test_retirement_reuse_keeps_identity_history_and_old_retry(self):
        key=uuid4(); old=self.create(key=key)
        self.query("INSERT INTO reservations(user_id,status,end_time,vehicle_id) SELECT %s,'active','2099-01-01',id FROM vehicles WHERE vehicle_ref=%s",(self.current.user_id,old.vehicle_ref))
        retired=self.call(lifecycle.retire_vehicle,old.vehicle_ref)
        new=self.create(user=self.outsider)
        self.assertNotEqual(old.vehicle_ref,new.vehicle_ref)
        self.assertEqual(self.create(key=key),retired)
        self.assertEqual(self.query('SELECT status FROM reservations'),[('cancelled',)])
        with self.assertRaises(VehicleIdentityError) as caught:
            self.call(lifecycle.get_vehicle,old.vehicle_ref,user=self.outsider)
        self.assertEqual(caught.exception.status_code,404)
        with self.connection() as conn, self.assertRaises(psycopg.errors.UniqueViolation):
            conn.execute('UPDATE vehicles SET retired_at=NULL WHERE vehicle_ref=%s',(old.vehicle_ref,))

    def test_transaction_rollback_does_not_release_plate(self):
        old=self.create()
        with self.assertRaises(RuntimeError), self.connection() as conn:
            with conn.transaction():
                lifecycle.retire_vehicle(conn,self.current,old.vehicle_ref)
                raise RuntimeError('synthetic rollback')
        with self.assertRaises(VehicleIdentityError) as caught:self.create(user=self.outsider)
        self.assertEqual(caught.exception.code,'VEHICLE_LICENSE_PLATE_IN_USE')

    def test_deletion_transfers_management_without_releasing_then_deletes_family(self):
        self.create()
        self.delete(self.creator)
        self.assertEqual(self.query('SELECT count(*) FROM vehicles')[0][0],1)
        self.assertEqual(self.query('SELECT created_by_user_id FROM families WHERE id=%s',(self.family,))[0][0],self.member[1])
        with self.assertRaises(VehicleIdentityError) as caught:self.create(user=self.outsider)
        self.assertEqual(caught.exception.code,'VEHICLE_LICENSE_PLATE_IN_USE')
        self.delete(self.member)
        self.create(user=self.outsider)
        self.assertEqual(self.query('SELECT count(*) FROM vehicles')[0][0],1)
