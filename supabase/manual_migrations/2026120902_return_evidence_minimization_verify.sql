-- READ ONLY. Run the same report BEFORE and AFTER; save both JSON results.
-- Compare digests only while application writes/deletions are paused.
SELECT jsonb_build_object(
    'database', current_database(),
    'can_migrate_as_owner', pg_has_role(current_user,
        (SELECT relowner FROM pg_class WHERE oid='public.return_recovery_candidates'::regclass), 'USAGE'),
    'candidates', (SELECT jsonb_build_object(
        'count', count(*),
        'raw_evidence_count', count(*) FILTER (WHERE original_evidence <> '{}'::jsonb),
        'fingerprints_digest', md5(coalesce(string_agg(event_id::text || ':' || payload_fingerprint, '|' ORDER BY event_id), '')),
        'all_other_fields_digest', md5(coalesce(string_agg((to_jsonb(c)-'original_evidence')::text, '|' ORDER BY event_id), ''))
    ) FROM public.return_recovery_candidates c),
    'recovery_attempts', (SELECT jsonb_build_object('count', count(*),
        'digest', md5(coalesce(string_agg(to_jsonb(a)::text, '|' ORDER BY event_id,recovery_id), '')))
        FROM public.return_recovery_attempts a),
    'reconciliation_attempts', (SELECT jsonb_build_object('count', count(*),
        'digest', md5(coalesce(string_agg(to_jsonb(a)::text, '|' ORDER BY to_jsonb(a)::text), '')))
        FROM public.return_reconciliation_attempts a),
    'reconciliations', (SELECT jsonb_build_object('count', count(*),
        'digest', md5(coalesce(string_agg(to_jsonb(a)::text, '|' ORDER BY to_jsonb(a)::text), '')))
        FROM public.vehicle_return_reconciliations a),
    'tables', (SELECT jsonb_agg(jsonb_build_object('name', relname,
        'rls', relrowsecurity, 'force_rls', relforcerowsecurity, 'acl', relacl::text) ORDER BY relname)
        FROM pg_class WHERE oid IN ('public.return_recovery_candidates'::regclass,
            'public.return_recovery_attempts'::regclass, 'public.return_reconciliation_attempts'::regclass,
            'public.vehicle_return_reconciliations'::regclass)),
    'constraints', (SELECT jsonb_agg(jsonb_build_object('name', conname, 'validated', convalidated,
        'definition', pg_get_constraintdef(oid)) ORDER BY conname)
        FROM pg_constraint WHERE conrelid='public.return_recovery_candidates'::regclass),
    'indexes', (SELECT jsonb_agg(jsonb_build_object('name', indexrelid::regclass::text,
        'valid', indisvalid, 'ready', indisready, 'definition', pg_get_indexdef(indexrelid)) ORDER BY indexrelid)
        FROM pg_index WHERE indrelid='public.return_recovery_candidates'::regclass),
    'triggers', (SELECT jsonb_agg(jsonb_build_object('table', tgrelid::regclass::text, 'name', tgname,
        'enabled', tgenabled, 'definition', pg_get_triggerdef(oid)) ORDER BY tgrelid,tgname)
        FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN (
            'public.return_recovery_candidates'::regclass, 'public.return_recovery_attempts'::regclass,
            'public.return_reconciliation_attempts'::regclass, 'public.vehicle_return_reconciliations'::regclass)),
    'migration_helper_absent', to_regprocedure('public.scrub_return_candidate_evidence_once()') IS NULL,
    'insert_guard_present', to_regprocedure('public.minimize_return_candidate_evidence()') IS NOT NULL
) AS evidence_minimization_report;
