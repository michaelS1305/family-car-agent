-- Smart agent structured proposals. Live application requires separate owner approval.
BEGIN;
CREATE TABLE public.chat_action_proposals (
    proposal_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id integer NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    family_id integer NOT NULL REFERENCES public.families(id) ON DELETE CASCADE,
    origin_request_id bigint NOT NULL REFERENCES public.chat_requests(id) ON DELETE CASCADE,
    revision integer NOT NULL CHECK (revision > 0),
    action_type text NOT NULL CHECK (action_type IN ('create_reservation','update_reservation','cancel_reservation',
        'create_maintenance','update_maintenance','complete_maintenance','delete_maintenance')),
    arguments jsonb NOT NULL CHECK (jsonb_typeof(arguments)='object'),
    target_snapshot jsonb NOT NULL CHECK (jsonb_typeof(target_snapshot)='object'),
    presentation jsonb NOT NULL CHECK (jsonb_typeof(presentation)='object'),
    reference_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','completed','cancelled','expired','superseded','failed')),
    terminal_at timestamptz,
    CHECK (expires_at = created_at + interval '10 minutes'),
    CHECK ((status='pending' AND terminal_at IS NULL) OR (status<>'pending' AND terminal_at IS NOT NULL)),
    UNIQUE (origin_request_id)
);
CREATE UNIQUE INDEX chat_one_pending_proposal ON public.chat_action_proposals(user_id,family_id) WHERE status='pending';
CREATE INDEX chat_proposal_expiry ON public.chat_action_proposals(expires_at) WHERE status='pending';
CREATE TABLE public.chat_context (
    user_id integer NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    family_id integer NOT NULL REFERENCES public.families(id) ON DELETE CASCADE,
    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
    context jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(context)='object'),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,family_id)
);
-- Preserve committed evidence against direct proposal or indirect origin deletion.
-- Authoritative account deletion explicitly removes ledgers before requests.
ALTER TABLE public.chat_tool_actions ADD COLUMN proposal_id uuid REFERENCES public.chat_action_proposals(proposal_id) ON DELETE RESTRICT;
CREATE UNIQUE INDEX chat_action_proposal_once ON public.chat_tool_actions(proposal_id) WHERE proposal_id IS NOT NULL;
ALTER TABLE public.chat_tool_actions DROP CONSTRAINT chat_tool_actions_type_check;
ALTER TABLE public.chat_tool_actions ADD CONSTRAINT chat_tool_actions_type_check CHECK (action_type IN
    ('create_reservation','update_reservation','cancel_reservation','create_maintenance','update_maintenance','complete_maintenance','delete_maintenance'));
ALTER TABLE public.chat_action_proposals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.chat_context ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.chat_action_proposals, public.chat_context
FROM PUBLIC, anon, authenticated, service_role;
-- Backend login is postgres (owner-confirmed). Retain explicit service_role CRUD only.
-- No client policies; remove inherited creation-time default ACL privileges above.
GRANT SELECT,INSERT,UPDATE,DELETE ON public.chat_action_proposals, public.chat_context TO service_role;
COMMIT;
