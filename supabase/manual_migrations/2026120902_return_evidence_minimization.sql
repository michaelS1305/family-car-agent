-- Manual, transactional migration. No fingerprints are recalculated.
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE public.return_recovery_candidates IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
        WHERE tgrelid = 'public.return_recovery_candidates'::regclass
          AND tgname = 'return_recovery_candidate_immutable'
          AND tgfoid = 'public.guard_return_recovery_evidence()'::regprocedure
          AND tgenabled = 'O' AND NOT tgisinternal
    ) THEN
        RAISE EXCEPTION 'Expected candidate immutable trigger missing or changed';
    END IF;
END;
$$;

-- Compatibility guard: old Backend versions may still submit the raw object.
-- Its fingerprint was already computed by the caller and is never changed here.
CREATE FUNCTION public.minimize_return_candidate_evidence() RETURNS trigger
LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    NEW.original_evidence := '{}'::jsonb;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION public.minimize_return_candidate_evidence() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.minimize_return_candidate_evidence() TO service_role;
CREATE TRIGGER return_recovery_candidate_minimize BEFORE INSERT ON public.return_recovery_candidates
    FOR EACH ROW EXECUTE FUNCTION public.minimize_return_candidate_evidence();

-- A migration-only replacement for THIS table's trigger. The shared immutable
-- function and the attempt/reconciliation triggers are never modified.
CREATE FUNCTION public.scrub_return_candidate_evidence_once() RETURNS trigger
LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
    IF OLD.original_evidence <> '{}'::jsonb AND NEW.original_evidence = '{}'::jsonb
       AND (to_jsonb(NEW) - 'original_evidence') = (to_jsonb(OLD) - 'original_evidence') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'Return recovery evidence is immutable';
END;
$$;
REVOKE ALL ON FUNCTION public.scrub_return_candidate_evidence_once() FROM PUBLIC, anon, authenticated, service_role;
DROP TRIGGER return_recovery_candidate_immutable ON public.return_recovery_candidates;
CREATE TRIGGER return_recovery_candidate_immutable BEFORE UPDATE ON public.return_recovery_candidates
    FOR EACH ROW EXECUTE FUNCTION public.scrub_return_candidate_evidence_once();

UPDATE public.return_recovery_candidates SET original_evidence = '{}'::jsonb
WHERE original_evidence <> '{}'::jsonb;

DROP TRIGGER return_recovery_candidate_immutable ON public.return_recovery_candidates;
CREATE TRIGGER return_recovery_candidate_immutable BEFORE UPDATE ON public.return_recovery_candidates
    FOR EACH ROW EXECUTE FUNCTION public.guard_return_recovery_evidence();
DROP FUNCTION public.scrub_return_candidate_evidence_once();
ALTER TABLE public.return_recovery_candidates
    ADD CONSTRAINT return_recovery_candidates_evidence_minimized CHECK (original_evidence = '{}'::jsonb);
COMMIT;
