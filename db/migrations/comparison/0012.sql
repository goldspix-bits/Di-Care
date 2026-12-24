CREATE TABLE public.invoice_fact (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    -- Money always belongs to a billing entity.
    entity_id uuid NOT NULL,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    source text NOT NULL CHECK (source ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$'),
    line_ref text NOT NULL CHECK (line_ref ~ '^[A-Za-z0-9][A-Za-z0-9_./-]{0,79}$'),
    revision integer NOT NULL CHECK (revision > 0),
    session_id uuid NOT NULL,
    service_date date NOT NULL CHECK (isfinite(service_date)),
    code text NOT NULL CHECK (code ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$'),
    amount_minor bigint CHECK (amount_minor >= 0),
    currency text CHECK (currency ~ '^[A-Z]{3}$'),
    ownership text CHECK (ownership IN ('FIRST', 'REPEAT', 'BYO')),
    event_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, source, line_ref, revision),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session
);
CREATE INDEX invoice_session ON public.invoice_fact
    (operator_id, site_id, entity_key, session_id);

CREATE FUNCTION public.check_invoice_fact() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
          AND o.site_id = NEW.site_id AND o.entity_id = NEW.entity_id
    ) THEN
        RAISE EXCEPTION 'Invoice belongs to another scope' USING ERRCODE = '23503';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(
        concat_ws(':', 'invoice', NEW.operator_id, NEW.site_id, NEW.entity_id,
                  NEW.source, NEW.line_ref), 0));
    IF EXISTS (
        SELECT FROM public.invoice_fact f
        WHERE (f.operator_id, f.site_id, f.entity_key, f.source, f.line_ref)
              = (NEW.operator_id, NEW.site_id, NEW.entity_id::text, NEW.source, NEW.line_ref)
          AND f.session_id <> NEW.session_id
    ) THEN
        RAISE EXCEPTION 'A revision cannot move to another session' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER invoice_line BEFORE INSERT ON public.invoice_fact
    FOR EACH ROW EXECUTE FUNCTION public.check_invoice_fact();

CREATE TABLE public.comparison_case (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid NOT NULL,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    session_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    supersedes uuid,
    invoice_fact uuid,
    delivered_on date,
    ownership text CHECK (ownership IN ('FIRST', 'REPEAT', 'BYO')),
    expected_code text,
    rate_revision uuid,
    due_on date,
    -- Overdue is derived from due_on, so it needs no write at midnight.
    state text NOT NULL CHECK (state IN ('pending', 'matched', 'mismatch', 'unavailable')),
    reasons text[] NOT NULL,
    notes text[] NOT NULL,
    event_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, session_id, revision),
    UNIQUE (operator_id, site_id, entity_key, supersedes),
    CHECK ((revision = 1) = (supersedes IS NULL)),
    CHECK (state <> 'matched' OR (reasons = '{}' AND invoice_fact IS NOT NULL
        AND rate_revision IS NOT NULL AND ownership IS NOT NULL)),
    CHECK (state <> 'pending' OR (invoice_fact IS NULL AND due_on IS NOT NULL)),
    CHECK (state IN ('matched', 'pending') OR reasons <> '{}'),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, rate_revision) REFERENCES public.service_rate,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session,
    FOREIGN KEY (operator_id, site_id, entity_key, supersedes) REFERENCES public.comparison_case,
    FOREIGN KEY (operator_id, site_id, entity_key, invoice_fact) REFERENCES public.invoice_fact
);

CREATE FUNCTION public.check_comparison_case() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    latest public.comparison_case;
BEGIN
    SELECT * INTO latest FROM public.comparison_case c
    WHERE (c.operator_id, c.site_id, c.entity_key, c.session_id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_id::text, NEW.session_id)
    ORDER BY c.revision DESC LIMIT 1;
    IF NEW.revision <> coalesce(latest.revision, 0) + 1
       OR NEW.supersedes IS DISTINCT FROM latest.id THEN
        RAISE EXCEPTION 'A comparison must supersede the current one' USING ERRCODE = '23514';
    END IF;
    IF NEW.invoice_fact IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.invoice_fact f
        WHERE (f.operator_id, f.site_id, f.entity_key, f.id, f.session_id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_id::text, NEW.invoice_fact, NEW.session_id)
          -- A corrected line is never compared by an earlier revision.
          AND NOT EXISTS (
              SELECT FROM public.invoice_fact later
              WHERE (later.operator_id, later.site_id, later.entity_key, later.source, later.line_ref)
                    = (f.operator_id, f.site_id, f.entity_key, f.source, f.line_ref)
                AND later.revision > f.revision)
    ) THEN
        RAISE EXCEPTION 'Invoice is not the current one for this session' USING ERRCODE = '23514';
    END IF;
    IF NEW.rate_revision IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.service_rate r
        WHERE r.operator_id = NEW.operator_id AND r.rate_revision = NEW.rate_revision
          AND r.site_id = NEW.site_id AND r.entity_id = NEW.entity_id
          AND r.disposition = NEW.ownership AND r.service_code = NEW.expected_code
          AND r.effective_dates @> NEW.delivered_on
    ) THEN
        RAISE EXCEPTION 'Rate does not apply to this service' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER comparison_source BEFORE INSERT ON public.comparison_case
    FOR EACH ROW EXECUTE FUNCTION public.check_comparison_case();
