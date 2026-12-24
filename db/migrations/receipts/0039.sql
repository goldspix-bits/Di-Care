-- The photo or file of a bill, sealed by the service before it arrives here.
CREATE TABLE public.evidence_file (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    -- Of the original file, keyed like the numbers of patients where keys are set.
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    media_type text NOT NULL
        CHECK (media_type IN ('image/jpeg', 'image/png', 'image/webp', 'application/pdf')),
    size integer NOT NULL CHECK (size BETWEEN 1 AND 5242880),
    body bytea NOT NULL CHECK (length(body) BETWEEN 1 AND 5243904),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);
ALTER TABLE public.evidence_file ALTER COLUMN body SET STORAGE EXTERNAL;
CREATE INDEX evidence_same ON public.evidence_file
    (operator_id, site_id, entity_key, fingerprint);

-- What a person read on the bill.
CREATE TABLE public.expense_detail (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    expense_id uuid NOT NULL,
    supplier text NOT NULL CHECK (supplier = btrim(supplier) AND length(supplier) BETWEEN 1 AND 120),
    billed_on date NOT NULL CHECK (isfinite(billed_on)),
    -- The machine or the work order.
    asset_ref text CHECK (asset_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$'),
    evidence_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, expense_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, expense_id) REFERENCES public.expense,
    FOREIGN KEY (operator_id, site_id, entity_key, evidence_id) REFERENCES public.evidence_file
);
CREATE INDEX expense_detail_supplier ON public.expense_detail
    (operator_id, site_id, entity_key, lower(supplier), billed_on);
CREATE INDEX expense_detail_file ON public.expense_detail
    (operator_id, site_id, entity_key, evidence_id);
CREATE TRIGGER evidence_file_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.evidence_file
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER expense_detail_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.expense_detail
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
