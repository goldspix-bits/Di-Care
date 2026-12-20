ALTER TABLE public.observation
    ADD COLUMN device_id uuid,
    ADD COLUMN device_sequence bigint,
    ADD CONSTRAINT observation_device_sequence CHECK (
        (device_id IS NULL AND device_sequence IS NULL)
        OR (device_id IS NOT NULL AND device_sequence IS NOT NULL AND device_sequence > 0)
    ),
    ADD CONSTRAINT observation_device_once UNIQUE (operator_id, device_id, device_sequence);

CREATE TABLE public.command_receipt (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    actor_id uuid NOT NULL,
    command_key uuid NOT NULL,
    request_hash bytea NOT NULL CHECK (octet_length(request_hash) = 32),
    event_id uuid NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (operator_id, command_key),
    UNIQUE (operator_id, event_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE public.event_audit (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    actor_id uuid NOT NULL,
    command_key uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('submit', 'read')),
    decision text NOT NULL CHECK (decision IN ('accepted', 'replayed', 'redacted', 'denied')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE TABLE public.event_outbox (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    actor_id uuid NOT NULL,
    event_id uuid NOT NULL,
    destination text NOT NULL CHECK (length(destination) BETWEEN 1 AND 80),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_try timestamptz NOT NULL DEFAULT clock_timestamp(),
    delivered_at timestamptz,
    PRIMARY KEY (operator_id, event_id, destination),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.command_receipt (operator_id, event_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);
CREATE INDEX pending_events ON public.event_outbox (operator_id, site_id, next_try)
    WHERE delivered_at IS NULL;

CREATE FUNCTION public.reject_event_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Event record is append-only' USING ERRCODE = '55000';
END
$$;

CREATE TRIGGER observation_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.observation
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER receipt_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.command_receipt
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER audit_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.event_audit
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
