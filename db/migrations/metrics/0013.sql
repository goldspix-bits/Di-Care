CREATE TABLE public.metric_run (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    week_start date NOT NULL CHECK (isfinite(week_start) AND extract(isodow FROM week_start) = 1),
    definition_version integer NOT NULL CHECK (definition_version > 0),
    -- Every fact in the run was visible at this time. A later run may differ.
    cutoff timestamptz NOT NULL CHECK (isfinite(cutoff)),
    -- When each source last recorded anything in this scope. Null means never.
    source_watermarks jsonb NOT NULL CHECK (jsonb_typeof(source_watermarks) = 'object'),
    -- Running sessions and past bookings without an outcome.
    unresolved integer NOT NULL CHECK (unresolved >= 0),
    event_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, week_start, definition_version, cutoff),
    CHECK (id = event_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE FUNCTION public.check_metric_run() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
          AND o.site_id = NEW.site_id AND o.entity_id IS NOT DISTINCT FROM NEW.entity_id
    ) THEN
        RAISE EXCEPTION 'Run belongs to another scope' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER metric_run_scope BEFORE INSERT ON public.metric_run
    FOR EACH ROW EXECUTE FUNCTION public.check_metric_run();

CREATE TABLE public.metric_member (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    run_id uuid NOT NULL,
    metric_code text NOT NULL CHECK (metric_code ~ '^[a-z][a-z0-9_]{0,63}$'),
    session_id uuid NOT NULL,
    -- Whether the session is in the numerator. Every member is in the denominator.
    counted boolean NOT NULL,
    -- How each serial was captured, as known at the cutoff.
    captures text[] NOT NULL CHECK (captures <@ ARRAY['barcode', 'manual']),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, run_id, metric_code, session_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, run_id) REFERENCES public.metric_run,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session
);

CREATE TABLE public.metric_value (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    run_id uuid NOT NULL,
    metric_code text NOT NULL CHECK (metric_code ~ '^[a-z][a-z0-9_]{0,63}$'),
    numerator integer,
    denominator integer,
    unknown_reason text CHECK (unknown_reason IN ('no_roster', 'no_eligible_sessions')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, run_id, metric_code),
    -- An unknown count is null. It is never stored as zero.
    CHECK ((numerator IS NULL) = (denominator IS NULL)),
    CHECK (coalesce(unknown_reason, '')
           = CASE WHEN denominator IS NULL THEN 'no_roster'
                  WHEN denominator = 0 THEN 'no_eligible_sessions' ELSE '' END),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, run_id) REFERENCES public.metric_run
);

-- Members come first. The value must equal them and closes the list.
CREATE FUNCTION public.check_metric_member() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF EXISTS (
        SELECT FROM public.metric_value v
        WHERE (v.operator_id, v.site_id, v.entity_key, v.run_id, v.metric_code)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.run_id, NEW.metric_code)
    ) THEN
        RAISE EXCEPTION 'The metric is already closed' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.care_session s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'), NEW.session_id)
          AND s.state IN ('completed', 'shortened')
    ) THEN
        RAISE EXCEPTION 'Only a delivered session is eligible' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER metric_member_open BEFORE INSERT ON public.metric_member
    FOR EACH ROW EXECUTE FUNCTION public.check_metric_member();

CREATE FUNCTION public.check_metric_value() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    total integer;
    hits integer;
BEGIN
    SELECT count(*), count(*) FILTER (WHERE m.counted) INTO total, hits
    FROM public.metric_member m
    WHERE (m.operator_id, m.site_id, m.entity_key, m.run_id, m.metric_code)
          = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
             NEW.run_id, NEW.metric_code);
    IF (total, hits) IS DISTINCT FROM (coalesce(NEW.denominator, 0), coalesce(NEW.numerator, 0)) THEN
        RAISE EXCEPTION 'A value must equal its members' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER metric_value_members BEFORE INSERT ON public.metric_value
    FOR EACH ROW EXECUTE FUNCTION public.check_metric_value();
