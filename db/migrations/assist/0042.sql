-- A short text about one weekly report. The report itself never changes.
CREATE TABLE public.briefing (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    digest_id uuid NOT NULL,
    model text NOT NULL CHECK (length(model) BETWEEN 1 AND 80),
    -- Refused: the draft did not agree with the report, so nobody sees it.
    outcome text NOT NULL CHECK (outcome IN ('drafted', 'refused', 'unavailable')),
    content jsonb NOT NULL CHECK (jsonb_typeof(content) = 'object' AND length(content::text) < 60000),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, digest_id) REFERENCES public.digest_revision
);
CREATE INDEX briefing_digest ON public.briefing
    (operator_id, site_id, entity_key, digest_id, created_at DESC);
CREATE TABLE public.briefing_decision (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    briefing_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('approve', 'reject')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, briefing_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, briefing_id) REFERENCES public.briefing
);
CREATE TRIGGER briefing_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.briefing
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER briefing_decision_immutable
    BEFORE UPDATE OR DELETE OR TRUNCATE ON public.briefing_decision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
