-- One database, one explicit deployment. No default to a live environment.
-- Same session: SET fca.billing_environment = 'development' (or separately approved production).
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL search_path = pg_catalog, public;

DO $$
BEGIN
 IF coalesce(current_setting('fca.billing_environment',true),'') NOT IN ('development','production') THEN
   RAISE EXCEPTION 'Explicit billing deployment required';
 END IF;
 PERFORM u.id,u.family_id,u.auth_user_id,u.member_public_id,f.created_by_user_id
   FROM public.users u JOIN public.families f ON f.id=u.family_id LIMIT 0;
 PERFORM a.policy_version,c.ad_counted,c.ad_environment
   FROM public.ad_user_state a, public.chat_requests c LIMIT 0;
 IF NOT (SELECT rolbypassrls FROM pg_roles WHERE rolname='service_role') THEN
   RAISE EXCEPTION 'Check backend role';
 END IF;
END $$;

CREATE TABLE public.billing_plus_limits (
 environment text PRIMARY KEY,
 store_environment text NOT NULL,
 daily_messages integer CHECK(daily_messages>0),
 monthly_messages integer CHECK(monthly_messages>0),
 enabled boolean NOT NULL DEFAULT false,
 version bigint NOT NULL DEFAULT 1 CHECK(version>0),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(environment,store_environment),
 CHECK ((environment,store_environment) IN (('development','sandbox'),('production','production'))),
 CHECK (NOT enabled OR (daily_messages IS NOT NULL AND monthly_messages IS NOT NULL))
);
CREATE UNIQUE INDEX billing_single_deployment ON public.billing_plus_limits ((true));
INSERT INTO public.billing_plus_limits(environment,store_environment)
 SELECT env,CASE env WHEN 'development' THEN 'sandbox' ELSE 'production' END
 FROM (SELECT current_setting('fca.billing_environment') env) s;

CREATE TABLE public.billing_accounts (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 environment text NOT NULL REFERENCES public.billing_plus_limits(environment),
 user_id integer REFERENCES public.users ON DELETE SET NULL,
 provider text NOT NULL DEFAULT 'revenuecat' CHECK(btrim(provider)<>''),
 provider_user_id uuid NOT NULL DEFAULT gen_random_uuid(),
 status text NOT NULL DEFAULT 'active' CHECK(status IN ('active','review','detached')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 detached_at timestamptz,
 version bigint NOT NULL DEFAULT 1 CHECK(version>0),
 UNIQUE(environment,provider,provider_user_id),
 UNIQUE(environment,user_id),
 UNIQUE(environment,id),
 CHECK((status='detached')=(user_id IS NULL) AND (status='detached')=(detached_at IS NOT NULL))
);

CREATE TABLE public.billing_products (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 environment text NOT NULL,
 store_environment text NOT NULL,
 store text NOT NULL CHECK(store IN ('app_store','play_store')),
 store_product_id text NOT NULL CHECK(btrim(store_product_id)<>''),
 base_plan_id text,
 plan_code text NOT NULL,
 capacity smallint NOT NULL,
 billing_period text NOT NULL DEFAULT 'monthly' CHECK(billing_period='monthly'),
 enabled boolean NOT NULL DEFAULT false,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(environment,store_environment) REFERENCES public.billing_plus_limits(environment,store_environment),
 CHECK((store='app_store' AND base_plan_id IS NULL) OR
       (store='play_store' AND base_plan_id IS NOT NULL AND btrim(base_plan_id)<>'')),
 CHECK((plan_code,capacity) IN (('personal',1),('family_s',3),('family_m',5),('family_l',8))),
 UNIQUE NULLS NOT DISTINCT(environment,store_environment,store,store_product_id,base_plan_id),
 UNIQUE(environment,store_environment,store,id)
);

CREATE TABLE public.billing_subscriptions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 environment text NOT NULL,
 store_environment text NOT NULL,
 billing_account_id uuid NOT NULL,
 store text NOT NULL,
 provider_subscription_id text CHECK(btrim(provider_subscription_id)<>''),
 chain_reference text NOT NULL CHECK(btrim(chain_reference)<>''),
 product_id uuid NOT NULL,
 family_id integer REFERENCES public.families ON DELETE SET NULL,
 ownership_status text NOT NULL DEFAULT 'unassigned'
   CHECK(ownership_status IN ('unassigned','bound','review','orphaned','duplicate')),
 access_status text NOT NULL DEFAULT 'pending'
   CHECK(access_status IN ('pending','active','grace','suspended','expired','revoked')),
 renewal_status text NOT NULL DEFAULT 'unknown'
   CHECK(renewal_status IN ('renewing','cancelled','scheduled_change','unknown')),
 access_until timestamptz CHECK(isfinite(access_until)),
 grace_until timestamptz CHECK(isfinite(grace_until)),
 scheduled_product_id uuid,
 scheduled_effective_at timestamptz CHECK(isfinite(scheduled_effective_at)),
 last_verified_at timestamptz CHECK(isfinite(last_verified_at)),
 next_reconcile_at timestamptz,
 lease_token uuid,
 lease_until timestamptz,
 version bigint NOT NULL DEFAULT 1 CHECK(version>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(environment,billing_account_id) REFERENCES public.billing_accounts(environment,id),
 FOREIGN KEY(environment,store_environment,store,product_id)
   REFERENCES public.billing_products(environment,store_environment,store,id),
 FOREIGN KEY(environment,store_environment,store,scheduled_product_id)
   REFERENCES public.billing_products(environment,store_environment,store,id),
 UNIQUE(environment,store_environment,store,chain_reference),
 UNIQUE(environment,store_environment,store,provider_subscription_id),
 UNIQUE(environment,store_environment,store,id),
 UNIQUE(environment,store_environment,id,billing_account_id),
 CHECK((scheduled_product_id IS NULL)=(scheduled_effective_at IS NULL)),
 CHECK((renewal_status='scheduled_change')=(scheduled_product_id IS NOT NULL)),
 CHECK((lease_token IS NULL)=(lease_until IS NULL) AND isfinite(lease_until) IS NOT FALSE),
 CHECK(access_status NOT IN ('active','grace') OR (access_until IS NOT NULL AND last_verified_at IS NOT NULL)),
 CHECK(access_status<>'grace' OR (grace_until IS NOT NULL AND grace_until>=access_until)),
 CHECK(ownership_status<>'orphaned' OR family_id IS NULL)
);
CREATE UNIQUE INDEX billing_one_family_source ON public.billing_subscriptions(environment,family_id)
 WHERE family_id IS NOT NULL AND ownership_status='bound' AND access_status IN ('active','grace');
CREATE INDEX billing_by_payer ON public.billing_subscriptions(billing_account_id,access_status);
CREATE INDEX billing_current_personal ON public.billing_subscriptions(billing_account_id)
 WHERE family_id IS NULL AND access_status IN ('active','grace','pending');
CREATE INDEX billing_by_family ON public.billing_subscriptions(family_id) WHERE family_id IS NOT NULL;
CREATE INDEX billing_reconcile_due ON public.billing_subscriptions(next_reconcile_at) WHERE next_reconcile_at IS NOT NULL;

CREATE TABLE public.billing_operations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 environment text NOT NULL,
 store_environment text NOT NULL,
 store text NOT NULL CHECK(store IN ('app_store','play_store')),
 operation_type text NOT NULL CHECK(operation_type IN ('purchase','change','restore','allocate','next_period')),
 initiator_user_id integer REFERENCES public.users ON DELETE SET NULL,
 billing_account_id uuid NOT NULL,
 family_id integer REFERENCES public.families ON DELETE SET NULL,
 subscription_id uuid,
 target_product_id uuid,
 idempotency_key uuid NOT NULL,
 request_fingerprint bytea NOT NULL CHECK(octet_length(request_fingerprint)=32),
 source_version bigint CHECK(source_version>0),
 status text NOT NULL DEFAULT 'created' CHECK(status IN ('created','awaiting_payer','authorized',
   'store_pending','verifying','completed','cancelled','expired','review_required')),
 approved_at timestamptz,
 expires_at timestamptz CHECK(isfinite(expires_at)),
 effective_at timestamptz CHECK(isfinite(effective_at)),
 provider_reference text,
 review_reason text,
 version bigint NOT NULL DEFAULT 1 CHECK(version>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(environment,billing_account_id,idempotency_key),
 FOREIGN KEY(environment,store_environment) REFERENCES public.billing_plus_limits(environment,store_environment),
 FOREIGN KEY(environment,billing_account_id) REFERENCES public.billing_accounts(environment,id),
 FOREIGN KEY(environment,store_environment,subscription_id,billing_account_id)
   REFERENCES public.billing_subscriptions(environment,store_environment,id,billing_account_id),
 FOREIGN KEY(environment,store_environment,store,subscription_id)
   REFERENCES public.billing_subscriptions(environment,store_environment,store,id),
 FOREIGN KEY(environment,store_environment,store,target_product_id)
   REFERENCES public.billing_products(environment,store_environment,store,id),
 CHECK(operation_type='restore' OR target_product_id IS NOT NULL),
 CHECK(operation_type<>'change' OR status NOT IN ('authorized','store_pending','completed') OR approved_at IS NOT NULL),
 CHECK(operation_type NOT IN ('change','allocate','next_period') OR subscription_id IS NOT NULL),
 CHECK(status<>'awaiting_payer' OR (operation_type='change' AND expires_at IS NOT NULL AND approved_at IS NULL)),
 CHECK(operation_type<>'change' OR (expires_at IS NOT NULL AND expires_at>created_at
   AND expires_at=least(created_at+interval '24 hours',effective_at))),
 CHECK(approved_at IS NULL OR (isfinite(approved_at) AND approved_at>=created_at
    AND expires_at IS NOT NULL AND approved_at<expires_at))
);
CREATE UNIQUE INDEX billing_open_payer ON public.billing_operations(billing_account_id)
 WHERE operation_type IN ('purchase','change') AND status IN ('created','awaiting_payer','authorized','store_pending','verifying');
CREATE UNIQUE INDEX billing_open_family ON public.billing_operations(family_id)
 WHERE operation_type IN ('purchase','change') AND status IN ('created','awaiting_payer','authorized','store_pending','verifying');
CREATE INDEX billing_operation_expiry ON public.billing_operations(expires_at) WHERE status IN ('created','awaiting_payer','authorized');

CREATE TABLE public.billing_selections (
 operation_id uuid NOT NULL REFERENCES public.billing_operations ON DELETE CASCADE,
 position smallint NOT NULL CHECK(position BETWEEN 1 AND 8),
 user_id integer REFERENCES public.users ON DELETE SET NULL,
 selected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(operation_id,position),
 UNIQUE(operation_id,user_id)
);
CREATE INDEX billing_selection_user ON public.billing_selections(user_id);
CREATE INDEX billing_operation_initiator ON public.billing_operations(initiator_user_id);
CREATE INDEX billing_operation_family ON public.billing_operations(family_id);
CREATE INDEX billing_operation_source ON public.billing_operations(subscription_id);

-- Check the initiator at creation. Provider events without an authorized
-- operation must be reconciled separately. Recheck authorization on fulfillment.
CREATE FUNCTION public.billing_operation_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE cap smallint; source_family integer; manager integer;
BEGIN
 IF NEW.operation_type IN ('purchase','restore')
    OR (NEW.operation_type='change' AND NEW.family_id IS NULL) THEN
   PERFORM 1 FROM public.billing_accounts WHERE id=NEW.billing_account_id
     AND user_id=NEW.initiator_user_id AND status='active' FOR SHARE;
   IF NOT FOUND THEN
     RAISE EXCEPTION 'Invalid payer initiator' USING ERRCODE='23514';
   END IF;
 END IF;
 IF NEW.operation_type='restore' THEN RETURN NEW; END IF;
 IF NEW.family_id IS NOT NULL THEN
   SELECT f.created_by_user_id INTO manager FROM public.families f
     JOIN public.users u ON u.id=f.created_by_user_id AND u.family_id=f.id
     WHERE f.id=NEW.family_id FOR SHARE OF f,u;
   IF manager IS NULL OR manager IS DISTINCT FROM NEW.initiator_user_id THEN
     RAISE EXCEPTION 'Family manager required' USING ERRCODE='23514';
   END IF;
 END IF;
 IF NEW.subscription_id IS NOT NULL THEN
   SELECT family_id INTO source_family FROM public.billing_subscriptions
    WHERE id=NEW.subscription_id FOR SHARE;
 END IF;
 SELECT capacity INTO cap FROM public.billing_products WHERE id=NEW.target_product_id;
 IF (source_family IS NOT NULL AND source_family IS DISTINCT FROM NEW.family_id)
    OR ((cap>1 OR source_family IS NOT NULL) IS DISTINCT FROM (NEW.family_id IS NOT NULL))
    OR (NEW.operation_type IN ('allocate','next_period') AND (source_family IS NULL OR cap=1)) THEN
   RAISE EXCEPTION 'Invalid family scope' USING ERRCODE='23514';
 END IF;

 RETURN NEW;
END $$;
CREATE TRIGGER billing_operation_scope BEFORE INSERT ON public.billing_operations
 FOR EACH ROW EXECUTE FUNCTION public.billing_operation_guard();

CREATE TABLE public.billing_events (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 provider_event_id text NOT NULL CHECK(btrim(provider_event_id)<>''),
 environment text NOT NULL,
 store_environment text NOT NULL,
 provider_app_ref text NOT NULL CHECK(btrim(provider_app_ref)<>''),
 store text NOT NULL CHECK(store IN ('app_store','play_store')),
 event_type text NOT NULL CHECK(btrim(event_type)<>''),
 billing_account_id uuid,
 subscription_id uuid,
 event_at timestamptz,
 received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 facts jsonb NOT NULL CHECK(jsonb_typeof(facts)='object' AND
   (facts - ARRAY['plan','next_plan','transaction_ref','original_ref','period_start','period_end',
                   'grace_until','reason','renewal_number','effective_at','identity_ref'])='{}'::jsonb
   AND NOT jsonb_path_exists(facts,'$.* ? (@.type() == "object" || @.type() == "array")')),
 facts_fingerprint bytea NOT NULL CHECK(octet_length(facts_fingerprint)=32),
 processing_status text NOT NULL DEFAULT 'pending'
   CHECK(processing_status IN ('pending','leased','retry','processed','review')),
 attempt_count integer NOT NULL DEFAULT 0 CHECK(attempt_count>=0),
 next_attempt_at timestamptz DEFAULT clock_timestamp(),
 lease_token uuid,
 lease_until timestamptz,
 processed_at timestamptz,
 error_code text,
 UNIQUE(environment,provider_event_id),
 UNIQUE(subscription_id,id),
 UNIQUE(environment,store_environment,store,id),
 FOREIGN KEY(environment,store_environment) REFERENCES public.billing_plus_limits(environment,store_environment),
 FOREIGN KEY(environment,billing_account_id) REFERENCES public.billing_accounts(environment,id),
 FOREIGN KEY(environment,store_environment,store,subscription_id)
   REFERENCES public.billing_subscriptions(environment,store_environment,store,id),
 FOREIGN KEY(environment,store_environment,subscription_id,billing_account_id)
   REFERENCES public.billing_subscriptions(environment,store_environment,id,billing_account_id),
 CHECK(subscription_id IS NULL OR billing_account_id IS NOT NULL),
 CHECK((processing_status='leased')=(lease_token IS NOT NULL)
   AND (lease_token IS NULL)=(lease_until IS NULL) AND isfinite(lease_until) IS NOT FALSE),
 CHECK(processing_status NOT IN ('pending','retry') OR next_attempt_at IS NOT NULL),
 CHECK((processing_status='processed')=(processed_at IS NOT NULL))
);
CREATE INDEX billing_events_due ON public.billing_events(next_attempt_at,id)
 WHERE processing_status IN ('pending','retry');
CREATE INDEX billing_events_abandoned ON public.billing_events(lease_until) WHERE processing_status='leased';
CREATE INDEX billing_events_by_subscription ON public.billing_events(subscription_id,event_at);
CREATE TABLE public.billing_deliveries (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 event_id uuid NOT NULL REFERENCES public.billing_events ON DELETE CASCADE,
 received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 signed_at timestamptz NOT NULL,
 envelope_fingerprint bytea NOT NULL CHECK(octet_length(envelope_fingerprint)=32),
 delivery_kind text NOT NULL CHECK(delivery_kind IN ('first','retry','conflict')),
 delivery_count bigint NOT NULL DEFAULT 1 CHECK(delivery_count>0),
 last_received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(isfinite(received_at) AND isfinite(signed_at) AND isfinite(last_received_at) AND last_received_at>=received_at),
 UNIQUE(event_id,envelope_fingerprint)
);
CREATE UNIQUE INDEX billing_first_delivery ON public.billing_deliveries(event_id) WHERE delivery_kind='first';

CREATE TABLE public.billing_transactions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 subscription_id uuid NOT NULL,
 environment text NOT NULL,
 store_environment text NOT NULL,
 store text NOT NULL,
 store_transaction_id text NOT NULL CHECK(btrim(store_transaction_id)<>''),
 original_transaction_id text,
 provider_transaction_id text,
 previous_transaction_id uuid,
 product_id uuid NOT NULL,
 purchased_at timestamptz NOT NULL CHECK(isfinite(purchased_at)),
 expires_at timestamptz CHECK(isfinite(expires_at) AND expires_at>purchased_at),
 revoked_at timestamptz CHECK(isfinite(revoked_at) AND revoked_at>=purchased_at),
 transaction_status text NOT NULL CHECK(transaction_status IN ('verified','refunded','revoked','replaced')),
 source_event_id uuid,
 FOREIGN KEY(subscription_id,source_event_id) REFERENCES public.billing_events(subscription_id,id) ON DELETE SET NULL (source_event_id),
 verified_at timestamptz NOT NULL CHECK(isfinite(verified_at)),
 UNIQUE(environment,store_environment,store,store_transaction_id),
 UNIQUE(subscription_id,id),
 FOREIGN KEY(environment,store_environment,store,subscription_id)
   REFERENCES public.billing_subscriptions(environment,store_environment,store,id),
 FOREIGN KEY(environment,store_environment,store,product_id)
   REFERENCES public.billing_products(environment,store_environment,store,id),
 FOREIGN KEY(subscription_id,previous_transaction_id) REFERENCES public.billing_transactions(subscription_id,id),
 CHECK(previous_transaction_id IS DISTINCT FROM id),
 CONSTRAINT billing_verified_order CHECK(verified_at>=purchased_at),
 CONSTRAINT billing_revocation_order CHECK(revoked_at IS NULL OR (transaction_status<>'verified' AND revoked_at<=verified_at)),
 CHECK(transaction_status<>'revoked' OR revoked_at IS NOT NULL)
);
CREATE INDEX billing_history ON public.billing_transactions(subscription_id,purchased_at);
CREATE INDEX billing_verified_period ON public.billing_transactions(subscription_id,product_id,expires_at)
 WHERE transaction_status='verified' AND revoked_at IS NULL;
CREATE UNIQUE INDEX billing_provider_tx ON public.billing_transactions(environment,store_environment,store,provider_transaction_id)
 WHERE provider_transaction_id IS NOT NULL;
CREATE INDEX billing_source_event ON public.billing_transactions(source_event_id);

CREATE TABLE public.billing_periods (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 subscription_id uuid NOT NULL REFERENCES public.billing_subscriptions,
 period_number integer NOT NULL CHECK(period_number>0),
 starts_at timestamptz NOT NULL CHECK(isfinite(starts_at)),
 ends_at timestamptz NOT NULL CHECK(isfinite(ends_at) AND ends_at>starts_at),
 capacity smallint NOT NULL CHECK(capacity IN (3,5,8)),
 status text NOT NULL CHECK(status IN ('open','closed')),
 opening_transaction_id uuid NOT NULL,
 version bigint NOT NULL DEFAULT 1 CHECK(version>0),
 UNIQUE(subscription_id,period_number),
 UNIQUE(opening_transaction_id),
 FOREIGN KEY(subscription_id,opening_transaction_id) REFERENCES public.billing_transactions(subscription_id,id)
);
CREATE UNIQUE INDEX billing_current_period ON public.billing_periods(subscription_id) WHERE status='open';
CREATE INDEX billing_period_window ON public.billing_periods(subscription_id,starts_at,ends_at);

CREATE TABLE public.billing_seats (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 period_id uuid NOT NULL REFERENCES public.billing_periods,
 seat_number smallint NOT NULL CHECK(seat_number BETWEEN 1 AND 8),
 user_id integer REFERENCES public.users ON DELETE SET NULL,
 allocation_order bigint NOT NULL CHECK(allocation_order>0),
 allocated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 allocated_by_user_id integer REFERENCES public.users ON DELETE SET NULL,
 status text NOT NULL DEFAULT 'assigned' CHECK(status IN ('assigned','member_left','member_deleted')),
 detached_at timestamptz,
 UNIQUE(period_id,seat_number),
 UNIQUE(period_id,user_id),
 UNIQUE(period_id,allocation_order),
 CHECK((user_id IS NULL)=(status='member_deleted') AND (status='assigned')=(detached_at IS NULL))
);
CREATE INDEX billing_seats_member ON public.billing_seats(user_id,period_id);
CREATE INDEX billing_seats_allocator ON public.billing_seats(allocated_by_user_id);

-- FK-driven removal is a one-way detach. An existing user cannot be swapped.
CREATE FUNCTION public.billing_detach_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF NEW.user_id IS DISTINCT FROM OLD.user_id THEN
   IF NEW.user_id IS NOT NULL OR EXISTS(SELECT FROM public.users WHERE id=OLD.user_id) THEN
     RAISE EXCEPTION 'Billing identity cannot be reassigned' USING ERRCODE='23514';
   END IF;
   IF TG_TABLE_NAME='billing_accounts' THEN
     NEW.status:='detached';
     NEW.detached_at:=clock_timestamp();
   ELSIF TG_TABLE_NAME='billing_seats' THEN
     NEW.status:='member_deleted';
     NEW.detached_at:=clock_timestamp();
   END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER billing_account_detach BEFORE UPDATE OF user_id ON public.billing_accounts
 FOR EACH ROW EXECUTE FUNCTION public.billing_detach_guard();
CREATE TRIGGER billing_seat_detach BEFORE UPDATE OF user_id ON public.billing_seats
 FOR EACH ROW EXECUTE FUNCTION public.billing_detach_guard();
CREATE TRIGGER billing_selection_detach BEFORE UPDATE OF user_id ON public.billing_selections
 FOR EACH ROW EXECUTE FUNCTION public.billing_detach_guard();

CREATE FUNCTION public.billing_binding_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE cap smallint;
BEGIN
 IF TG_OP='UPDATE' THEN
   IF OLD.ownership_status='orphaned' AND NEW.ownership_status<>'orphaned' THEN
     RAISE EXCEPTION 'Deleted family cannot be rebound' USING ERRCODE='23514';
   END IF;
   IF OLD.family_id IS NOT NULL AND OLD.family_id IS DISTINCT FROM NEW.family_id THEN
     IF NEW.family_id IS NOT NULL THEN
       RAISE EXCEPTION 'Family transfer forbidden' USING ERRCODE='23514';
     END IF;
     IF NOT EXISTS(SELECT FROM public.families WHERE id=OLD.family_id) THEN
       NEW.ownership_status:='orphaned';
     ELSIF (NEW.ownership_status='bound' AND OLD.access_until<=clock_timestamp()
         AND ((OLD.scheduled_product_id=NEW.product_id
               AND OLD.scheduled_effective_at<=clock_timestamp()
               AND OLD.access_until<=OLD.scheduled_effective_at
               AND (OLD.access_status<>'grace' OR OLD.grace_until<=clock_timestamp())
               AND NEW.last_verified_at>=OLD.scheduled_effective_at)
              OR (NEW.access_status='active' AND NEW.last_verified_at<=clock_timestamp()
                  AND EXISTS(SELECT FROM public.billing_transactions h
                    WHERE h.subscription_id=OLD.id AND h.product_id=NEW.product_id
                      AND h.transaction_status='verified' AND h.purchased_at>=OLD.access_until
                      AND h.verified_at<=NEW.last_verified_at AND h.expires_at=NEW.access_until)))
         AND NEW.product_id IS DISTINCT FROM OLD.product_id
         AND EXISTS(SELECT FROM public.billing_products WHERE id=NEW.product_id AND capacity=1)) IS NOT TRUE THEN
       RAISE EXCEPTION 'Family cannot be detached before verified transition' USING ERRCODE='23514';
     END IF;
   END IF;
 END IF;
 SELECT capacity INTO cap FROM public.billing_products WHERE id=NEW.product_id;
 IF NEW.ownership_status='bound' AND ((cap>1)<>(NEW.family_id IS NOT NULL)) THEN
   RAISE EXCEPTION 'Product scope mismatch' USING ERRCODE='23514';
 END IF;
 IF EXISTS(SELECT FROM public.billing_periods WHERE subscription_id=NEW.id AND status='open' AND capacity>cap) THEN
   RAISE EXCEPTION 'Close allocation period before downgrade' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER billing_binding BEFORE INSERT OR UPDATE OF family_id,ownership_status,product_id
 ON public.billing_subscriptions FOR EACH ROW EXECUTE FUNCTION public.billing_binding_guard();

-- A parent write serializes overlapping periods even under repeatable read.
CREATE FUNCTION public.billing_period_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE product uuid; family integer; ownership text; cap smallint;
BEGIN
 IF TG_OP='UPDATE' AND (OLD.status='closed' OR NEW.capacity<OLD.capacity) THEN
   RAISE EXCEPTION 'Frozen allocation period' USING ERRCODE='23514';
 END IF;
 UPDATE public.billing_subscriptions SET version=version+1
   WHERE id=NEW.subscription_id RETURNING product_id,family_id,ownership_status INTO product,family,ownership;
 SELECT capacity INTO cap FROM public.billing_products WHERE id=product;
 IF family IS NULL OR ownership<>'bound' OR NEW.capacity>cap OR
    EXISTS(SELECT FROM public.billing_periods p WHERE p.subscription_id=NEW.subscription_id AND p.id<>NEW.id
           AND p.starts_at<NEW.ends_at AND NEW.starts_at<p.ends_at) THEN
   RAISE EXCEPTION 'Invalid family period or overlap' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER billing_period BEFORE INSERT OR UPDATE ON public.billing_periods
 FOR EACH ROW EXECUTE FUNCTION public.billing_period_guard();

CREATE FUNCTION public.billing_member_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE family integer; cap smallint; member_family integer; slot smallint;
BEGIN
 IF NEW.user_id IS NULL THEN
   RAISE EXCEPTION 'Member required' USING ERRCODE='23514';
 END IF;
 SELECT family_id INTO member_family FROM public.users WHERE id=NEW.user_id FOR SHARE;
 IF TG_TABLE_NAME='billing_seats' THEN
   IF NEW.status='member_left' THEN
     IF TG_OP='INSERT' THEN RAISE EXCEPTION 'Cannot reserve departed member' USING ERRCODE='23514'; END IF;
     RETURN NEW;
   END IF;
   SELECT s.family_id,p.capacity INTO family,cap
    FROM public.billing_periods p JOIN public.billing_subscriptions s ON s.id=p.subscription_id
    WHERE p.id=NEW.period_id AND p.status='open' AND s.ownership_status='bound'
      AND s.access_status IN ('active','grace') AND p.starts_at<=clock_timestamp() AND p.ends_at>clock_timestamp()
      AND (CASE WHEN s.access_status='grace' THEN s.grace_until ELSE s.access_until END)>clock_timestamp()
    FOR SHARE OF s,p;
   slot:=NEW.seat_number;
 ELSE
   SELECT o.family_id,p.capacity INTO family,cap FROM public.billing_operations o
    JOIN public.billing_products p ON p.id=o.target_product_id
    WHERE o.id=NEW.operation_id AND o.status IN ('created','awaiting_payer','authorized')
    FOR SHARE OF o;
   slot:=NEW.position;
 END IF;
 IF family IS NULL OR member_family IS DISTINCT FROM family OR cap=1 OR slot>cap THEN
   RAISE EXCEPTION 'Invalid family membership or capacity' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER billing_seat_member BEFORE INSERT OR UPDATE OF status ON public.billing_seats
 FOR EACH ROW EXECUTE FUNCTION public.billing_member_guard();
CREATE TRIGGER billing_selection_member BEFORE INSERT ON public.billing_selections
 FOR EACH ROW EXECUTE FUNCTION public.billing_member_guard();

ALTER TABLE public.ad_user_state
 ADD COLUMN ad_epoch bigint NOT NULL DEFAULT 0 CHECK(ad_epoch>=0),
 ADD COLUMN ad_cycle_epoch bigint NOT NULL DEFAULT 0 CHECK(ad_cycle_epoch BETWEEN 0 AND ad_epoch),
 ADD COLUMN ad_epoch_at timestamptz CHECK(isfinite(ad_epoch_at)),
 ADD COLUMN ad_hold_until timestamptz CHECK(isfinite(ad_hold_until));

-- Invalidate in the writer's transaction, even across a completely idle chat.
-- This fence never grants access. No locks on chat requests from billing.
CREATE FUNCTION public.billing_ad_boundary() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,public AS $$
DECLARE
 sid uuid;
 member_id integer;
 pid uuid;
BEGIN
 IF TG_TABLE_NAME='billing_seats' THEN
   IF NEW.user_id IS NULL THEN RETURN NEW; END IF;
   IF TG_OP='UPDATE' AND OLD.status=NEW.status THEN RETURN NEW; END IF;
   member_id:=NEW.user_id;
   SELECT subscription_id INTO sid FROM billing_periods WHERE id=NEW.period_id AND status='open';
 ELSIF TG_TABLE_NAME='billing_subscriptions' THEN
   IF NEW.access_status NOT IN ('active','grace') AND
      (TG_OP='INSERT' OR OLD.access_status NOT IN ('active','grace')) THEN RETURN NEW; END IF;
   IF TG_OP='UPDATE' AND (OLD.access_status,OLD.access_until,OLD.grace_until,OLD.ownership_status,
       OLD.family_id,OLD.product_id) IS NOT DISTINCT FROM
       (NEW.access_status,NEW.access_until,NEW.grace_until,NEW.ownership_status,NEW.family_id,NEW.product_id)
       THEN RETURN NEW; END IF;
   sid:=NEW.id;
 ELSIF TG_TABLE_NAME='billing_periods' THEN
   IF OLD.status=NEW.status AND OLD.ends_at=NEW.ends_at THEN RETURN NEW; END IF;
   sid:=NEW.subscription_id;
   pid:=NEW.id;
 ELSE
   SELECT id INTO sid FROM billing_subscriptions WHERE id=NEW.subscription_id
      AND product_id=NEW.product_id AND access_until=NEW.expires_at AND access_status IN ('active','grace');
 END IF;
 INSERT INTO ad_user_state(environment,user_id,policy_version,ad_epoch,ad_epoch_at)
 SELECT s.environment,u.id,p.version,1,clock_timestamp()
 FROM billing_subscriptions s JOIN ad_policies p ON p.environment=s.environment
 JOIN billing_accounts a ON a.id=s.billing_account_id
 CROSS JOIN LATERAL (
   SELECT a.user_id AS uid WHERE s.family_id IS NULL AND pid IS NULL AND member_id IS NULL
   UNION ALL
   SELECT x.user_id FROM billing_periods r JOIN billing_seats x ON x.period_id=r.id
    WHERE r.subscription_id=s.id AND (r.id=pid OR (pid IS NULL AND r.status='open'))
    AND (x.user_id=member_id OR (member_id IS NULL AND x.status='assigned'))) recipients
 JOIN users u ON u.id=recipients.uid
 WHERE s.id=sid AND p.mode<>'off' ORDER BY u.id
 ON CONFLICT(environment,user_id) DO UPDATE SET ad_epoch=ad_user_state.ad_epoch+1,
    ad_epoch_at=clock_timestamp();
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.billing_ad_boundary() FROM PUBLIC,anon,authenticated,service_role;
CREATE TRIGGER billing_ad_source AFTER INSERT OR UPDATE OF access_status,access_until,grace_until,
 ownership_status,family_id,product_id ON public.billing_subscriptions
 FOR EACH ROW EXECUTE FUNCTION public.billing_ad_boundary();
CREATE TRIGGER billing_ad_seat AFTER INSERT OR UPDATE OF status ON public.billing_seats
 FOR EACH ROW EXECUTE FUNCTION public.billing_ad_boundary();
CREATE TRIGGER billing_ad_period AFTER UPDATE OF status,ends_at ON public.billing_periods
 FOR EACH ROW EXECUTE FUNCTION public.billing_ad_boundary();
CREATE TRIGGER billing_ad_receipt AFTER INSERT OR UPDATE OF transaction_status ON public.billing_transactions
 FOR EACH ROW EXECUTE FUNCTION public.billing_ad_boundary();
ALTER TABLE public.chat_requests ADD COLUMN ad_epoch bigint NOT NULL DEFAULT 0 CHECK(ad_epoch>=0);

-- Clear default grants including dashboard defaults. No runtime table-owner privileges.
DO $$
DECLARE t text;
BEGIN
 FOREACH t IN ARRAY ARRAY['billing_plus_limits','billing_accounts','billing_products','billing_subscriptions',
 'billing_operations','billing_selections','billing_events','billing_deliveries','billing_transactions',
 'billing_periods','billing_seats'] LOOP
   EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
   EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC,anon,authenticated,service_role',t);
   EXECUTE format('GRANT SELECT ON public.%I TO service_role',t);
   IF t NOT IN ('billing_products','billing_plus_limits') THEN
     EXECUTE format('GRANT INSERT ON public.%I TO service_role',t);
   END IF;
 END LOOP;
END $$;
REVOKE ALL ON FUNCTION public.billing_operation_guard(),public.billing_detach_guard(),public.billing_binding_guard(),
 public.billing_period_guard(),public.billing_member_guard() FROM PUBLIC,anon,authenticated,service_role;
GRANT UPDATE(status,version) ON public.billing_accounts TO service_role;
GRANT UPDATE(product_id,family_id,ownership_status,access_status,renewal_status,access_until,grace_until,
 scheduled_product_id,scheduled_effective_at,last_verified_at,next_reconcile_at,lease_token,lease_until,
 version,updated_at,provider_subscription_id) ON public.billing_subscriptions TO service_role;
GRANT UPDATE(status,approved_at,provider_reference,review_reason,version,updated_at) ON public.billing_operations TO service_role;
GRANT UPDATE(subscription_id,billing_account_id,processing_status,attempt_count,next_attempt_at,
 lease_token,lease_until,processed_at,error_code) ON public.billing_events TO service_role;
GRANT UPDATE(delivery_count,last_received_at) ON public.billing_deliveries TO service_role;
GRANT UPDATE(expires_at,revoked_at,transaction_status,verified_at) ON public.billing_transactions TO service_role;
GRANT UPDATE(ends_at,capacity,status,version) ON public.billing_periods TO service_role;
GRANT UPDATE(status,detached_at) ON public.billing_seats TO service_role;
COMMIT;
