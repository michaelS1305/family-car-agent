-- Coordinated Backend/DB rollout. No data cleanup and no historical digest changes.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
-- Prevent a write between preflight and constraint/index creation.
LOCK TABLE public.vehicles IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.vehicles
               WHERE license_plate IS NULL OR license_plate !~ '^[0-9]{7,8}$') THEN
        RAISE EXCEPTION 'Vehicle plate preflight failed: incompatible data';
    END IF;
    IF EXISTS (SELECT 1 FROM public.vehicles WHERE retired_at IS NULL
               GROUP BY license_plate HAVING count(*) > 1) THEN
        RAISE EXCEPTION 'Vehicle plate preflight failed: active duplicates';
    END IF;
END $$;
ALTER TABLE public.vehicles
    ALTER COLUMN license_plate SET NOT NULL,
    ADD CONSTRAINT vehicles_license_plate_format_check
        CHECK (license_plate ~ '^[0-9]{7,8}$');
CREATE UNIQUE INDEX vehicles_active_license_plate_key
    ON public.vehicles (license_plate) WHERE retired_at IS NULL;
-- Existing RLS, ACLs, FKs, retirement and historical fingerprints are unchanged.
COMMIT;
