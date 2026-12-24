-- Who asked to read what, and whether it was shown. It holds no content.
CREATE TABLE public.read_audit (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    actor_id uuid NOT NULL,
    -- The published name of the route, and the identifiers in its path.
    operation text NOT NULL CHECK (operation ~ '^[A-Za-z][A-Za-z0-9_]{0,79}$'),
    object_ref text NOT NULL CHECK (length(object_ref) <= 200),
    decision text NOT NULL CHECK (decision IN ('allowed', 'denied')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);
CREATE INDEX read_audit_time ON public.read_audit (operator_id, site_id, recorded_at);
CREATE TRIGGER read_audit_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.read_audit
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
