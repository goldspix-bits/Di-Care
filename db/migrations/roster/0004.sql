CREATE TABLE public.external_booking (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    source text NOT NULL CHECK (source <> ''),
    source_booking_id text NOT NULL CHECK (source_booking_id <> ''),
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    UNIQUE NULLS NOT DISTINCT (operator_id, site_id, entity_id, source, source_booking_id),
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

ALTER TABLE public.external_booking ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.external_booking FORCE ROW LEVEL SECURITY;
CREATE POLICY scoped_read ON public.external_booking FOR SELECT USING (
    (SELECT public.scope_active())
    AND operator_id::text = current_setting('care.operator_id', true)
    AND site_id::text = current_setting('care.site_id', true)
    AND coalesce(entity_id::text, 'site') = current_setting('care.entity_id', true)
);
