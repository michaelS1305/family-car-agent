-- One-time follow-up to billing storage, before any sales. No provider I/O.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $$
BEGIN
 IF NOT EXISTS (SELECT FROM public.billing_plus_limits
                WHERE environment=current_setting('fca.billing_environment',true))
    OR to_regprocedure('public.billing_ad_boundary()') IS NULL THEN
    RAISE EXCEPTION 'Verify billing environment and storage first';
 END IF;
END $$;

-- Same transaction lock as onboarding, cleanup and FamilyBilling._lock.
-- Acquire before the statement takes any member or family row locks.
CREATE FUNCTION public.billing_lifecycle_lock() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(1178686273);
 RETURN NULL;
END $$;

CREATE FUNCTION public.billing_lifecycle_change() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE
 departing integer;
 arriving integer;
 member integer;
 retired integer;
 former_manager integer;
 account uuid;
BEGIN
 IF TG_TABLE_NAME='users' THEN
   member:=OLD.id;
   departing:=OLD.family_id;
   IF TG_OP='UPDATE' THEN
     arriving:=NEW.family_id;
   ELSE
     -- Fence ingestion before source updates. The FK performs the irreversible
     -- detach, including seats in other families and historical selections.
     SELECT id INTO account FROM billing_accounts WHERE user_id=member FOR UPDATE;
   END IF;
 ELSE
   departing:=OLD.id;
   former_manager:=OLD.created_by_user_id;
   IF TG_OP='DELETE' THEN retired:=OLD.id; END IF;
 END IF;

 -- Keep store_pending/verifying and completed evidence, even on deletion.
 UPDATE billing_operations SET status='cancelled',updated_at=clock_timestamp(),version=version+1
 WHERE status IN ('created','awaiting_payer','authorized') AND (
    family_id=retired OR billing_account_id=account
    OR (family_id=departing AND initiator_user_id=coalesce(former_manager,member))
    OR (TG_OP='DELETE' AND initiator_user_id=member));

 IF retired IS NOT NULL THEN
   PERFORM id FROM billing_subscriptions WHERE family_id=retired ORDER BY id FOR UPDATE;
   UPDATE billing_periods p SET status='closed',version=p.version+1
     FROM billing_subscriptions s WHERE p.subscription_id=s.id AND s.family_id=retired AND p.status='open';
   -- ON DELETE SET NULL and billing_binding_guard permanently orphan the source.
   UPDATE billing_subscriptions SET version=version+1,updated_at=clock_timestamp()
     WHERE family_id=retired;
 ELSIF member IS NULL THEN
   UPDATE billing_subscriptions SET version=version+1,updated_at=clock_timestamp()
     WHERE family_id=departing AND ownership_status='bound';
 ELSIF TG_OP='DELETE' THEN
   UPDATE billing_subscriptions s SET version=s.version+1,updated_at=clock_timestamp()
    WHERE s.billing_account_id=account OR EXISTS (
       SELECT FROM billing_periods p JOIN billing_seats x ON x.period_id=p.id
       WHERE p.subscription_id=s.id AND p.status='open' AND x.user_id=member);
 ELSE
   -- Reconcile only an existing paid seat. Never allocate on join, move
   -- ownership or change the original allocation order.
   PERFORM id FROM billing_subscriptions WHERE family_id IN (departing,arriving)
     AND ownership_status='bound' ORDER BY id FOR UPDATE;
   WITH changed AS (
     UPDATE billing_seats x SET
       status=CASE WHEN s.family_id=arriving THEN 'assigned' ELSE 'member_left' END,
       detached_at=CASE WHEN s.family_id=arriving THEN NULL ELSE clock_timestamp() END
     FROM billing_periods p JOIN billing_subscriptions s ON s.id=p.subscription_id
     WHERE x.period_id=p.id AND x.user_id=member AND p.status='open'
       AND s.ownership_status='bound' AND (
        (s.family_id=departing AND x.status='assigned') OR
        (s.family_id=arriving AND x.status='member_left' AND s.access_status IN ('active','grace')
         AND p.starts_at<=clock_timestamp() AND p.ends_at>clock_timestamp()
         AND CASE WHEN s.access_status='grace' THEN s.grace_until ELSE s.access_until END>clock_timestamp()))
     RETURNING p.subscription_id
   )
   UPDATE billing_subscriptions SET version=version+1,updated_at=clock_timestamp()
     WHERE id IN (SELECT subscription_id FROM changed);
 END IF;
 RETURN OLD;
END $$;

REVOKE ALL ON FUNCTION public.billing_lifecycle_lock(),public.billing_lifecycle_change()
 FROM PUBLIC,anon,authenticated,service_role;
CREATE TRIGGER billing_member_lock BEFORE UPDATE OF family_id OR DELETE ON public.users
 FOR EACH STATEMENT EXECUTE FUNCTION public.billing_lifecycle_lock();
CREATE TRIGGER billing_family_lock BEFORE UPDATE OF created_by_user_id OR DELETE ON public.families
 FOR EACH STATEMENT EXECUTE FUNCTION public.billing_lifecycle_lock();
CREATE TRIGGER billing_member_change AFTER UPDATE OF family_id ON public.users
 FOR EACH ROW WHEN (OLD.family_id IS DISTINCT FROM NEW.family_id)
 EXECUTE FUNCTION public.billing_lifecycle_change();
CREATE TRIGGER billing_manager_change AFTER UPDATE OF created_by_user_id ON public.families
 FOR EACH ROW WHEN (OLD.created_by_user_id IS DISTINCT FROM NEW.created_by_user_id)
 EXECUTE FUNCTION public.billing_lifecycle_change();
CREATE TRIGGER billing_member_delete BEFORE DELETE ON public.users
 FOR EACH ROW EXECUTE FUNCTION public.billing_lifecycle_change();
CREATE TRIGGER billing_family_delete BEFORE DELETE ON public.families
 FOR EACH ROW EXECUTE FUNCTION public.billing_lifecycle_change();
DO $$
BEGIN
 IF (SELECT count(*) FROM pg_trigger WHERE tgrelid IN ('public.users'::regclass,'public.families'::regclass)
     AND tgfoid IN ('public.billing_lifecycle_lock()'::regprocedure,
                    'public.billing_lifecycle_change()'::regprocedure)
     AND NOT tgisinternal AND tgenabled='O') <> 6 THEN
    RAISE EXCEPTION 'Incomplete billing lifecycle guards';
 END IF;
END $$;
COMMIT;
