-- Files of a public scheme, as they came. Nothing here is matched to a session.
CREATE TABLE public.scheme_import (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid NOT NULL,
    id uuid NOT NULL,
    source text NOT NULL CHECK (source ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,79}$'),
    -- Null when the file was too large to read.
    checksum text CHECK (checksum ~ '^[0-9a-f]{64}$'),
    outcome text NOT NULL CHECK (outcome IN ('imported', 'duplicate', 'rejected')),
    reason text CHECK (reason ~ '^[a-z_]{1,40}$'),
    -- The line of the file that was wrong.
    line integer CHECK (line >= 1),
    row_count integer CHECK (row_count BETWEEN 1 AND 5000),
    period_from date,
    period_to date,
    -- The first import of the same file.
    dataset_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_id, id),
    CHECK ((outcome = 'rejected') = (reason IS NOT NULL)),
    CHECK ((outcome = 'duplicate') = (dataset_id IS NOT NULL)),
    CHECK ((outcome = 'imported') = (row_count IS NOT NULL)),
    CHECK (outcome = 'rejected' OR checksum IS NOT NULL),
    CHECK ((outcome = 'imported') = (period_from IS NOT NULL AND period_to IS NOT NULL)),
    CHECK (period_from <= period_to),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_id, dataset_id)
        REFERENCES public.scheme_import
);
-- One dataset for each file.
CREATE UNIQUE INDEX scheme_dataset ON public.scheme_import
    (operator_id, site_id, entity_id, source, checksum) WHERE outcome = 'imported';

CREATE TABLE public.scheme_row (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid NOT NULL,
    import_id uuid NOT NULL,
    line integer NOT NULL CHECK (line >= 2),
    claim_ref text NOT NULL,
    service_date date NOT NULL,
    package_code text NOT NULL,
    amount_minor bigint CHECK (amount_minor >= 0),
    -- In the words of the source, with the time that the source gives.
    official_status text NOT NULL,
    status_at timestamptz NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_id, import_id, line),
    UNIQUE (operator_id, site_id, entity_id, import_id, claim_ref),
    FOREIGN KEY (operator_id, site_id, entity_id, import_id)
        REFERENCES public.scheme_import
);
CREATE TRIGGER scheme_import_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.scheme_import
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER scheme_row_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.scheme_row
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
