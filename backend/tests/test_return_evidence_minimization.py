"""Exact migration plus existing recovery/reconciliation regression in local PG only."""
from pathlib import Path
from uuid import uuid4
from psycopg.types.json import Jsonb
from tests import test_return_reconciliation as baseline
import return_recovery


class MinimizedEvidencePostgresTests(baseline.ResolutionPostgresTests):
    def setUp(self):
        super().setUp()
        # Simulate the old Backend's existing raw record before applying DDL.
        raw = self.query('SELECT to_jsonb(c) FROM return_recovery_candidates c')[0][0]
        raw['original_evidence'] = return_recovery.original(self.original, self.evidence)
        self.query('DELETE FROM return_recovery_candidates')
        self.query('INSERT INTO return_recovery_candidates SELECT * FROM '
                   'jsonb_populate_record(NULL::return_recovery_candidates,%s)', (Jsonb(raw),))
        self.before = raw
        migration = (Path(__file__).resolve().parents[2] /
            'supabase/manual_migrations/2026120902_return_evidence_minimization.sql').read_text()
        self.migration = migration.replace('public.', self.schema + '.').replace('BEGIN;', '').replace('COMMIT;', '')
        self.report_sql = (Path(__file__).resolve().parents[2] /
            'supabase/manual_migrations/2026120902_return_evidence_minimization_verify.sql').read_text().replace('public.', self.schema + '.')
        self.report_before = self.query(self.report_sql)[0][0]
        if self._testMethodName in ('test_failed_migration_rolls_back_redaction_and_guards',
                                   'test_completed_attempts_survive_migration'):
            return
        self.query(self.migration)
        after = self.query('SELECT to_jsonb(c) FROM return_recovery_candidates c')[0][0]
        self.assertEqual(after, dict(raw, original_evidence={}))
        report_after = self.query(self.report_sql)[0][0]
        self.assertEqual(report_after['candidates']['raw_evidence_count'], 0)
        for key in ('fingerprints_digest', 'all_other_fields_digest', 'count'):
            self.assertEqual(self.report_before['candidates'][key], report_after['candidates'][key])
        for key in ('tables', 'indexes', 'recovery_attempts', 'reconciliation_attempts', 'reconciliations'):
            self.assertEqual(self.report_before[key], report_after[key])
        self.assertTrue(report_after['migration_helper_absent'])
        self.assertTrue(report_after['insert_guard_present'])

    def test_old_backend_insert_is_minimized_and_replay_does_not_rewrite(self):
        self.query('DELETE FROM return_recovery_candidates')
        self.query('INSERT INTO return_recovery_candidates SELECT * FROM '
                   'jsonb_populate_record(NULL::return_recovery_candidates,%s)', (Jsonb(self.before),))
        changed = dict(self.before, payload_fingerprint='f'*64)
        self.query('INSERT INTO return_recovery_candidates SELECT * FROM '
                   'jsonb_populate_record(NULL::return_recovery_candidates,%s) ON CONFLICT DO NOTHING', (Jsonb(changed),))
        after = self.query('SELECT to_jsonb(c) FROM return_recovery_candidates c')[0][0]
        self.assertEqual(after, dict(self.before, original_evidence={}))

    def test_recovery_replay_and_changed_original_remain_safe(self):
        key = uuid4()
        def recover():
            with self.connection() as c:
                return return_recovery.recover(c, self.users[1], self.original, self.evidence, key, self.verification)
        first = recover()
        self.assertEqual(first['recovery_outcome'], 'recovered')
        self.assertEqual(recover(), first)
        self.evidence.latitude += 1
        self.assertEqual(recover().code, 'RETURN_RECOVERY_EVIDENCE_MISMATCH')
        self.assertEqual(self.query('SELECT count(*) FROM return_recovery_attempts')[0][0], 1)

    def test_all_candidate_updates_still_forbidden(self):
        for assignment in ("original_evidence='{}'::jsonb", "original_evidence='{\"latitude\":1}'::jsonb",
                           "payload_fingerprint=repeat('f',64)", "device_sequence=device_sequence+1",
                           "rejection_code='RETURN_HOME_UNAVAILABLE'"):
            with self.assertRaisesRegex(Exception, 'immutable'):
                self.query('UPDATE return_recovery_candidates SET ' + assignment)
        self.assertIsNone(self.query("SELECT to_regprocedure(%s)",
            (self.schema + '.scrub_return_candidate_evidence_once()',))[0][0])

    def test_failed_migration_rolls_back_redaction_and_guards(self):
        failing = self.migration.replace('ALTER TABLE ' + self.schema + '.return_recovery_candidates',
            "DO $$ BEGIN RAISE EXCEPTION 'synthetic rollback'; END; $$; ALTER TABLE " + self.schema + '.return_recovery_candidates')
        with self.assertRaisesRegex(Exception, 'synthetic rollback'):
            self.query(failing)
        self.assertEqual(self.query('SELECT to_jsonb(c) FROM return_recovery_candidates c')[0][0], self.before)
        with self.assertRaisesRegex(Exception, 'immutable'):
            self.query("UPDATE return_recovery_candidates SET original_evidence='{}'")
        self.assertIsNone(self.query("SELECT to_regprocedure(%s)",
            (self.schema + '.minimize_return_candidate_evidence()',))[0][0])
        self.query(self.migration)
        self.assertEqual(self.query('SELECT original_evidence FROM return_recovery_candidates')[0][0], {})

    def test_completed_attempts_survive_migration(self):
        self.finalize()
        key = uuid4()
        result = self.resolve(key)
        before = self.query(self.report_sql)[0][0]
        self.query(self.migration)
        after = self.query(self.report_sql)[0][0]
        for table in ('recovery_attempts', 'reconciliation_attempts', 'reconciliations'):
            self.assertEqual(before[table], after[table])
        self.assertEqual(self.resolve(key), result)
        self.assertEqual(self.resolve(), result)
