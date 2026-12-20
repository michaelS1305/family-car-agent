-- Install after billing lifecycle and native push reminders. Delivery stays off.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $$ BEGIN
 IF current_user<>'postgres' OR NOT EXISTS (SELECT FROM public.billing_plus_limits
   WHERE environment=current_setting('fca.billing_environment',true))
   OR to_regprocedure('public.billing_lifecycle_change()') IS NULL THEN
   RAISE EXCEPTION 'Verify billing lifecycle and environment first';
 END IF;
END $$;
ALTER TABLE public.billing_plus_limits ADD COLUMN notifications_enabled boolean NOT NULL DEFAULT false;

-- Personal scope never pretends to be a vehicle notification. Keep the installed
-- vehicle/reminder constraint intact for every non-billing event.
ALTER TABLE public.native_push_events
 ALTER COLUMN family_id DROP NOT NULL, ALTER COLUMN vehicle_id DROP NOT NULL,
 ADD COLUMN billing_recipient integer REFERENCES public.users ON DELETE CASCADE,
 ADD COLUMN billing_operation uuid REFERENCES public.billing_operations,
 ADD COLUMN billing_source uuid REFERENCES public.billing_subscriptions,
 ADD COLUMN billing_target uuid REFERENCES public.billing_products;
DO $$
DECLARE prior text;
BEGIN
 SELECT pg_get_expr(conbin,conrelid) INTO STRICT prior FROM pg_constraint
 WHERE conrelid='public.native_push_events'::regclass AND conname='native_push_events_kind_source_check'
   AND convalidated;
 ALTER TABLE public.native_push_events DROP CONSTRAINT native_push_events_kind_source_check;
 EXECUTE format($check$ALTER TABLE public.native_push_events ADD CONSTRAINT native_push_events_kind_source_check CHECK (
   (billing_recipient IS NULL AND billing_operation IS NULL AND billing_source IS NULL AND billing_target IS NULL
    AND family_id IS NOT NULL AND vehicle_id IS NOT NULL AND (%s))
   OR (billing_recipient IS NOT NULL AND actor_user_id=billing_recipient AND billing_source IS NOT NULL
    AND family_id IS NULL AND vehicle_id IS NULL AND source_event_id IS NULL
    AND reservation_ref IS NULL AND maintenance_ref IS NULL AND scheduled_for IS NULL
    AND expires_at>occurred_at AND expires_at<=occurred_at+interval '5 minutes'
    AND ((billing_operation IS NOT NULL AND billing_target IS NULL AND event_type IN
     ('billing_request','billing_approved','billing_declined','billing_cancelled','billing_expired'))
     OR (billing_operation IS NULL AND billing_target IS NOT NULL AND event_type IN
     ('billing_downgrade','billing_reminder','billing_plan','billing_plan_due'))
     OR (billing_operation IS NULL AND billing_target IS NULL AND event_type IN
       ('billing_issue','billing_recovered','billing_ended','billing_revoked','billing_family_end','billing_lost')))))$check$,prior);
END $$;
REVOKE ALL (billing_recipient,billing_operation,billing_source,billing_target)
 ON public.native_push_events FROM PUBLIC,anon,authenticated;
CREATE UNIQUE INDEX native_push_billing_op ON public.native_push_events(billing_operation,event_type)
 WHERE billing_operation IS NOT NULL;
CREATE UNIQUE INDEX native_push_billing_schedule ON public.native_push_events
 (billing_source,billing_recipient,event_type) WHERE billing_target IS NOT NULL AND status<>'cancelled';
CREATE INDEX native_push_billing_person ON public.native_push_events(billing_recipient,expires_at)
 WHERE billing_recipient IS NOT NULL;

-- Check independent personal grants and a replacement family source.
-- Re-evaluate after enqueue because a new source can bind before dispatch.
CREATE FUNCTION public.billing_other_grant(member_id integer,src uuid,boundary timestamptz)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT EXISTS(SELECT FROM billing_accounts a JOIN billing_subscriptions s ON s.billing_account_id=a.id
   JOIN billing_products b ON b.id=s.product_id
   JOIN billing_transactions r ON r.subscription_id=s.id AND r.product_id=s.product_id
   WHERE s.id<>src AND a.status IN ('active','detached')
     AND ((b.capacity=1 AND a.user_id=member_id AND s.family_id IS NULL)
       OR (b.capacity>1 AND EXISTS(
         SELECT FROM users u JOIN billing_periods p ON p.subscription_id=s.id AND p.status='open'
         JOIN billing_seats x ON x.period_id=p.id AND x.user_id=u.id AND x.status='assigned'
         WHERE u.id=member_id AND u.family_id=s.family_id AND p.starts_at<=statement_timestamp()
           AND p.ends_at>boundary AND x.allocated_at<=statement_timestamp()
           AND x.seat_number<=least(b.capacity,p.capacity))))
     AND s.environment=(SELECT environment FROM billing_subscriptions WHERE id=src)
     AND s.ownership_status='bound' AND s.access_status IN ('active','grace')
     AND s.last_verified_at<=statement_timestamp()
     AND (CASE WHEN s.access_status='grace' THEN s.grace_until ELSE s.access_until END)>boundary
     AND r.transaction_status='verified' AND r.revoked_at IS NULL AND r.expires_at=s.access_until
     AND r.purchased_at<=statement_timestamp() AND r.verified_at<=statement_timestamp())
$$;

-- Match the next-period selection in FamilyBilling.transition. If there is no
-- explicit selection, retain current members in allocation order. Personal
-- has no family seats. No inference about other subscriptions or family data.
CREATE FUNCTION public.billing_displaced(src uuid) RETURNS TABLE(uid integer)
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 WITH scope AS (
   SELECT s.id,s.family_id,s.scheduled_product_id,s.scheduled_effective_at,s.access_until,
          p.id period,p.starts_at,CASE WHEN b.capacity=1 THEN 0 ELSE b.capacity END cap
   FROM billing_subscriptions s JOIN billing_periods p ON p.subscription_id=s.id AND p.status='open'
   JOIN billing_products b ON b.id=s.scheduled_product_id AND b.capacity<p.capacity
   WHERE s.id=src AND s.ownership_status='bound' AND s.access_status IN ('active','grace')
     AND s.renewal_status='scheduled_change' AND s.scheduled_effective_at>statement_timestamp()
 ), choice AS (
   SELECT o.id FROM scope s JOIN billing_operations o ON o.subscription_id=s.id
   WHERE o.operation_type IN ('next_period','change') AND o.status='completed'
     AND o.target_product_id=s.scheduled_product_id AND o.review_reason IS NULL
     AND o.created_at>=s.starts_at AND o.effective_at BETWEEN s.access_until AND s.scheduled_effective_at
     AND EXISTS(SELECT FROM billing_selections x WHERE x.operation_id=o.id)
   ORDER BY o.source_version DESC NULLS LAST LIMIT 1
 ), members AS (
   SELECT x.user_id,row_number() OVER (ORDER BY x.allocation_order) pos,s.cap
   FROM scope s JOIN billing_seats x ON x.period_id=s.period AND x.status='assigned'
   JOIN users u ON u.id=x.user_id AND u.family_id=s.family_id
 )
 SELECT f.created_by_user_id FROM scope s JOIN families f ON f.id=s.family_id
 UNION
 SELECT user_id FROM members m WHERE NOT billing_other_grant(m.user_id,src,
   (SELECT scheduled_effective_at FROM scope)) AND (cap=0 OR
 CASE WHEN EXISTS(TABLE choice) THEN NOT EXISTS(
     SELECT FROM choice c JOIN billing_selections x ON x.operation_id=c.id WHERE x.user_id=m.user_id)
 ELSE pos>cap END)
$$;

CREATE FUNCTION public.billing_push_allowed(e public.native_push_events) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT EXISTS (
   SELECT FROM billing_subscriptions s
   JOIN billing_plus_limits l ON l.environment=s.environment AND l.notifications_enabled
   JOIN users u ON u.id=e.billing_recipient JOIN auth.users a ON a.id=u.auth_user_id
   LEFT JOIN billing_operations o ON o.id=e.billing_operation AND o.subscription_id=s.id
   LEFT JOIN families f ON f.id=s.family_id
   WHERE s.id=e.billing_source AND s.ownership_status='bound'
     AND e.status IN ('pending','complete') AND e.occurred_at<=clock_timestamp() AND e.expires_at>clock_timestamp()
     AND NOT EXISTS(SELECT FROM account_deletion_jobs j WHERE j.auth_user_id=u.auth_user_id)
     AND CASE
       WHEN e.event_type='billing_request' THEN o.status='awaiting_payer' AND o.expires_at>clock_timestamp()
         AND o.source_version=s.version AND o.initiator_user_id=f.created_by_user_id
         AND s.access_status IN ('active','grace')
         AND EXISTS(SELECT FROM users m JOIN auth.users ma ON ma.id=m.auth_user_id
           WHERE m.id=f.created_by_user_id AND m.family_id=f.id
           AND NOT EXISTS(SELECT FROM account_deletion_jobs j WHERE j.auth_user_id=m.auth_user_id))
         AND EXISTS(SELECT FROM billing_accounts b WHERE b.id=s.billing_account_id AND b.user_id=u.id AND b.status='active')
       WHEN e.event_type IN ('billing_issue','billing_recovered','billing_ended','billing_revoked') THEN
         EXISTS(SELECT FROM billing_accounts b WHERE b.id=s.billing_account_id AND b.user_id=u.id AND b.status='active')
         AND CASE e.event_type WHEN 'billing_issue' THEN s.access_status IN ('grace','suspended')
              WHEN 'billing_recovered' THEN s.access_status='active' AND s.access_until>clock_timestamp()
              WHEN 'billing_ended' THEN s.access_status='expired'
              ELSE s.access_status='revoked' OR EXISTS(SELECT FROM billing_transactions r
                WHERE r.subscription_id=s.id AND r.product_id=s.product_id AND r.expires_at=s.access_until
                  AND r.transaction_status IN ('refunded','revoked')) END
       WHEN e.event_type='billing_family_end' THEN s.access_status='expired' AND u.id=f.created_by_user_id AND u.family_id=f.id
       WHEN e.event_type='billing_lost' THEN u.family_id=s.family_id
         AND NOT billing_other_grant(u.id,s.id,clock_timestamp())
         AND (s.access_status IN ('expired','revoked') OR EXISTS(SELECT FROM billing_transactions r
              WHERE r.subscription_id=s.id AND r.product_id=s.product_id AND r.expires_at=s.access_until
                AND r.transaction_status IN ('refunded','revoked')))
       WHEN e.billing_target IS NOT NULL THEN (e.event_type IN ('billing_plan','billing_plan_due'))=(u.id=f.created_by_user_id)
         AND e.billing_target=s.scheduled_product_id
         AND EXISTS(SELECT FROM billing_displaced(s.id) x WHERE x.uid=u.id)
       ELSE u.id=o.initiator_user_id AND f.created_by_user_id=u.id AND u.family_id=f.id AND
         CASE e.event_type
           WHEN 'billing_approved' THEN o.status IN ('authorized','store_pending','verifying','completed')
             AND (o.status<>'authorized' OR o.expires_at>clock_timestamp())
           WHEN 'billing_expired' THEN o.status IN ('awaiting_payer','authorized','expired') AND o.expires_at<=clock_timestamp()
           WHEN 'billing_cancelled' THEN o.status='cancelled' AND o.review_reason IS DISTINCT FROM 'payer_declined'
           WHEN 'billing_declined' THEN o.status='cancelled' AND o.review_reason='payer_declined'
           ELSE false END
       END)
$$;

CREATE FUNCTION public.billing_push_emit(kind text, recipient integer, src uuid, op uuid, target uuid,
                                         due timestamptz, until_at timestamptz)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE ref uuid;
BEGIN
 IF recipient IS NULL OR due IS NULL OR due>=until_at THEN RETURN; END IF;
 INSERT INTO native_push_events(event_ref,actor_user_id,event_type,occurred_at,expires_at,status,
                                billing_recipient,billing_operation,billing_source,billing_target)
 SELECT gen_random_uuid(),recipient,kind,due,least(due+interval '5 minutes',until_at),'pending',
        recipient,op,src,target
 FROM users u JOIN auth.users a ON a.id=u.auth_user_id WHERE u.id=recipient
   AND NOT EXISTS(SELECT FROM account_deletion_jobs j WHERE j.auth_user_id=a.id)
 ON CONFLICT DO NOTHING RETURNING event_ref INTO ref;
 IF ref IS NULL THEN RETURN; END IF;
 INSERT INTO native_push_deliveries(delivery_ref,event_ref,installation_ref,recipient_user_id,
                     installation_generation,status,created_at,updated_at,next_attempt_at)
 SELECT gen_random_uuid(),ref,i.installation_ref,recipient,i.generation,'pending',
        statement_timestamp(),statement_timestamp(),greatest(due,statement_timestamp())
 FROM native_push_installations i WHERE i.user_id=recipient AND i.status='active';
END $$;

-- Only this trigger can cross into the private native queue. No public RPC.
CREATE FUNCTION public.billing_push_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE
 t timestamptz:=clock_timestamp();
 who integer;
 kind text;
 stop_at timestamptz;
 src uuid;
 target uuid;
BEGIN
 IF NOT EXISTS(SELECT FROM billing_plus_limits WHERE environment=NEW.environment AND notifications_enabled)
 THEN RETURN NEW; END IF;
 IF TG_TABLE_NAME='billing_operations' THEN
  IF NEW.status='completed' THEN
   src:=NEW.subscription_id;
   SELECT scheduled_product_id,scheduled_effective_at INTO target,stop_at
   FROM billing_subscriptions WHERE id=src AND scheduled_product_id=NEW.target_product_id;
   IF target IS NULL THEN RETURN NEW; END IF;
  ELSE
   IF NEW.operation_type<>'change' OR (TG_OP='UPDATE' AND NEW.status=OLD.status) THEN RETURN NEW; END IF;
   IF NEW.status='awaiting_payer' THEN
     SELECT user_id INTO who FROM billing_accounts WHERE id=NEW.billing_account_id AND status='active';
     PERFORM billing_push_emit('billing_request',who,NEW.subscription_id,NEW.id,NULL,t,NEW.expires_at);
     PERFORM billing_push_emit('billing_expired',NEW.initiator_user_id,NEW.subscription_id,NEW.id,NULL,
                             NEW.expires_at,NEW.expires_at+interval '5 minutes');
   ELSE
     kind:=CASE WHEN NEW.status='authorized' THEN 'billing_approved'
                WHEN NEW.status='cancelled' AND NEW.review_reason='payer_declined' THEN 'billing_declined'
                WHEN NEW.status='cancelled' THEN 'billing_cancelled' END;
     IF kind IS NOT NULL THEN
       PERFORM billing_push_emit(kind,NEW.initiator_user_id,NEW.subscription_id,NEW.id,NULL,t,t+interval '5 minutes');
     END IF;
   END IF;
   RETURN NEW;
  END IF;
 ELSE
   src:=NEW.id;
   target:=NEW.scheduled_product_id;
   stop_at:=NEW.scheduled_effective_at;
 IF (NEW.scheduled_product_id,NEW.scheduled_effective_at,NEW.renewal_status,NEW.ownership_status)
   IS NOT DISTINCT FROM (OLD.scheduled_product_id,OLD.scheduled_effective_at,OLD.renewal_status,OLD.ownership_status)
 THEN RETURN NEW; END IF;
 END IF;
 WITH obsolete AS (
   UPDATE native_push_events SET status='cancelled'
   WHERE billing_source=src AND billing_target IS NOT NULL AND status<>'cancelled'
     AND (TG_TABLE_NAME='billing_subscriptions' OR billing_recipient NOT IN (SELECT uid FROM billing_displaced(src)))
   RETURNING event_ref)
 UPDATE native_push_deliveries SET status='cancelled',next_attempt_at=NULL,updated_at=t
 WHERE event_ref IN (SELECT event_ref FROM obsolete) AND status IN ('pending','retry_wait');
 FOR who IN SELECT uid FROM billing_displaced(src) LOOP
   SELECT CASE WHEN f.created_by_user_id=who THEN 'billing_plan' ELSE 'billing_downgrade' END INTO kind
   FROM billing_subscriptions s JOIN families f ON f.id=s.family_id WHERE s.id=src;
   PERFORM billing_push_emit(kind,who,src,NULL,target,t,stop_at);
   IF stop_at-interval '24 hours'>t THEN
     PERFORM billing_push_emit(CASE WHEN kind='billing_plan' THEN 'billing_plan_due' ELSE 'billing_reminder' END,who,src,NULL,target,
                              stop_at-interval '24 hours',stop_at);
   END IF;
 END LOOP;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.billing_push_change(),public.billing_displaced(uuid),
 public.billing_push_allowed(public.native_push_events),
 public.billing_push_emit(text,integer,uuid,uuid,uuid,timestamptz,timestamptz)
 FROM PUBLIC,anon,authenticated,service_role;
CREATE TRIGGER billing_push_operation AFTER INSERT OR UPDATE OF status ON public.billing_operations
 FOR EACH ROW WHEN (NEW.operation_type IN ('change','next_period')) EXECUTE FUNCTION public.billing_push_change();
CREATE TRIGGER billing_push_schedule AFTER UPDATE OF scheduled_product_id,scheduled_effective_at,
 renewal_status,ownership_status ON public.billing_subscriptions
 FOR EACH ROW EXECUTE FUNCTION public.billing_push_change();
-- The adapter commits normalized ledger changes. Only verified current-period
-- terminations count. A later reconciliation of the same loss is silent.
CREATE FUNCTION public.billing_push_lifecycle() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE
 s billing_subscriptions%ROWTYPE;
 kind text;
 payer integer;
 manager integer;
 member integer;
 t timestamptz:=clock_timestamp();
BEGIN
 IF NOT EXISTS(SELECT FROM billing_plus_limits WHERE environment=NEW.environment AND notifications_enabled)
 THEN RETURN NEW; END IF;
 IF TG_TABLE_NAME='billing_transactions' THEN
   SELECT * INTO s FROM billing_subscriptions WHERE id=NEW.subscription_id
     AND product_id=NEW.product_id AND access_until=NEW.expires_at AND access_status IN ('active','grace');
   IF NOT FOUND OR EXISTS(SELECT FROM billing_transactions WHERE subscription_id=s.id
      AND product_id=s.product_id AND expires_at=s.access_until AND transaction_status='verified')
   THEN RETURN NEW; END IF;
   kind:='billing_revoked';
 ELSE
   s:=NEW;
   IF OLD.access_status IN ('active','grace','suspended') AND NEW.access_status IN ('expired','revoked') THEN
     IF EXISTS(SELECT FROM billing_transactions WHERE subscription_id=s.id AND product_id=OLD.product_id
       AND expires_at=OLD.access_until AND transaction_status IN ('refunded','revoked')) THEN RETURN NEW; END IF;
     kind:=CASE WHEN NEW.access_status='expired' THEN 'billing_ended' ELSE 'billing_revoked' END;
   ELSIF OLD.access_status='active' AND NEW.access_status IN ('grace','suspended') THEN kind:='billing_issue';
   ELSIF OLD.access_status IN ('grace','suspended') AND NEW.access_status='active' THEN kind:='billing_recovered';
   ELSE RETURN NEW;
   END IF;
 END IF;
 IF s.ownership_status<>'bound' THEN RETURN NEW; END IF;
 SELECT user_id INTO payer FROM billing_accounts WHERE id=s.billing_account_id AND status='active';
 PERFORM billing_push_emit(kind,payer,s.id,NULL,NULL,t,t+interval '5 minutes');
 IF s.family_id IS NULL OR kind IN ('billing_issue','billing_recovered') THEN RETURN NEW; END IF;
 IF kind='billing_ended' THEN
   SELECT created_by_user_id INTO manager FROM families WHERE id=s.family_id;
   IF manager IS DISTINCT FROM payer THEN
     PERFORM billing_push_emit('billing_family_end',manager,s.id,NULL,NULL,t,t+interval '5 minutes');
   END IF;
 END IF;
 FOR member IN SELECT x.user_id FROM billing_periods p JOIN billing_seats x ON x.period_id=p.id
     JOIN users u ON u.id=x.user_id AND u.family_id=s.family_id
     WHERE p.subscription_id=s.id AND p.status='open' AND x.status='assigned'
       AND x.user_id IS DISTINCT FROM payer AND x.user_id IS DISTINCT FROM manager
       AND NOT billing_other_grant(x.user_id,s.id,t)
 LOOP
   PERFORM billing_push_emit('billing_lost',member,s.id,NULL,NULL,t,t+interval '5 minutes');
 END LOOP;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.billing_push_lifecycle(),public.billing_other_grant(integer,uuid,timestamptz)
 FROM PUBLIC,anon,authenticated,service_role;
CREATE TRIGGER billing_push_access AFTER UPDATE OF access_status ON public.billing_subscriptions
 FOR EACH ROW WHEN (OLD.access_status IS DISTINCT FROM NEW.access_status)
 EXECUTE FUNCTION public.billing_push_lifecycle();
CREATE TRIGGER billing_push_terminal AFTER UPDATE OF transaction_status ON public.billing_transactions
 FOR EACH ROW WHEN (OLD.transaction_status='verified' AND NEW.transaction_status IN ('refunded','revoked'))
 EXECUTE FUNCTION public.billing_push_lifecycle();
COMMIT;
