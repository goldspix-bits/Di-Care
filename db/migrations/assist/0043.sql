-- A trial of fixed cameras on meters. These values are compared and never used:
-- nothing here reaches the readings, a hold or a release.
CREATE TABLE public.camera_image (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    camera text NOT NULL CHECK (camera ~ '^[a-z0-9][a-z0-9-]{0,39}$'),
    meter_id uuid NOT NULL,
    taken_at timestamptz NOT NULL CHECK (isfinite(taken_at)),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    outcome text NOT NULL CHECK (outcome IN
        ('read', 'stale', 'ambiguous', 'unreadable', 'unavailable')),
    value numeric(20, 6) CHECK (value >= 0),
    confidence numeric(4, 3) CHECK (confidence BETWEEN 0 AND 1),
    model text NOT NULL CHECK (length(model) BETWEEN 1 AND 80),
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    took_ms integer NOT NULL CHECK (took_ms >= 0),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CHECK ((outcome = 'read') = (value IS NOT NULL)),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, meter_id) REFERENCES public.asset_meter
);
CREATE INDEX camera_image_recent ON public.camera_image
    (operator_id, site_id, entity_key, camera, taken_at DESC);
CREATE TRIGGER camera_image_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.camera_image
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
