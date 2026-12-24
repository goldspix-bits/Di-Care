CREATE TABLE public.count_snapshot (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    event_id uuid NOT NULL,
    cutoff timestamptz NOT NULL,
    business_date date NOT NULL,
    -- SHA-256 of the ordered movement identities that were compared.
    source_version text NOT NULL CHECK (source_version ~ '^[0-9a-f]{64}$'),
    value_threshold_minor bigint CHECK (value_threshold_minor >= 0),
    currency text CHECK (currency ~ '^[A-Z]{3}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, event_id),
    CHECK ((value_threshold_minor IS NULL) = (currency IS NULL)),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);

CREATE TABLE public.snapshot_movement (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    snapshot_id uuid NOT NULL,
    movement_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, snapshot_id, movement_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, snapshot_id) REFERENCES public.count_snapshot,
    FOREIGN KEY (operator_id, site_id, entity_key, movement_id) REFERENCES public.stock_movement
);

CREATE TABLE public.count_line (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    snapshot_id uuid NOT NULL,
    line integer NOT NULL CHECK (line > 0),
    item_id uuid NOT NULL,
    lot_id uuid NOT NULL,
    expected numeric(20, 6) NOT NULL,
    observed numeric(20, 6) NOT NULL CHECK (observed >= 0),
    unit_cost_minor bigint CHECK (unit_cost_minor >= 0),
    currency text CHECK (currency ~ '^[A-Z]{3}$'),
    reported_cause text CHECK (reported_cause ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, snapshot_id, line),
    UNIQUE (operator_id, site_id, entity_key, snapshot_id, lot_id),
    CHECK ((unit_cost_minor IS NULL) = (currency IS NULL)),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, snapshot_id) REFERENCES public.count_snapshot,
    FOREIGN KEY (operator_id, site_id, entity_key, lot_id, item_id)
        REFERENCES public.stock_lot (operator_id, site_id, entity_key, id, item_id)
);

CREATE TABLE public.variance_case (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    line_id uuid NOT NULL,
    item_id uuid NOT NULL,
    business_date date NOT NULL,
    delta numeric(20, 6) NOT NULL CHECK (delta <> 0),
    owner uuid NOT NULL,
    due_at timestamptz NOT NULL,
    state text NOT NULL DEFAULT 'open' CHECK (state = 'open'),
    -- Set only by a later independent decision. Null means not yet confirmed.
    confirmed_cause text CHECK (confirmed_cause ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, line_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, owner) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, line_id) REFERENCES public.count_line,
    FOREIGN KEY (operator_id, site_id, entity_key, item_id) REFERENCES public.stock_item
);
CREATE INDEX variance_history ON public.variance_case
    (operator_id, site_id, entity_key, item_id, business_date);
CREATE INDEX variance_open ON public.variance_case
    (operator_id, site_id, entity_key, state, due_at, id);

CREATE TABLE public.variance_reason (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    case_id uuid NOT NULL,
    code text NOT NULL CHECK (code IN ('quantity', 'value', 'repeat_cause',
        'unexplained_repeat', 'missing_cost', 'missing_threshold')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, case_id, code),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, case_id) REFERENCES public.variance_case
);

CREATE FUNCTION public.check_count_snapshot() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
          AND o.site_id = NEW.site_id AND o.entity_id IS NOT DISTINCT FROM NEW.entity_id
          AND o.occurred_at = NEW.cutoff AND o.business_date = NEW.business_date
    ) THEN
        RAISE EXCEPTION 'Count does not match its event' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER count_source BEFORE INSERT ON public.count_snapshot
    FOR EACH ROW EXECUTE FUNCTION public.check_count_snapshot();

CREATE FUNCTION public.check_snapshot_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE scope_key text := coalesce(NEW.entity_id::text, 'site');
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.stock_movement m
        JOIN public.count_snapshot s USING (operator_id, site_id, entity_key)
        LEFT JOIN public.observation o
          ON (o.operator_id, o.event_id) = (m.operator_id, m.event_id)
        WHERE (m.operator_id, m.site_id, m.entity_key, m.id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.movement_id)
          AND s.id = NEW.snapshot_id
          AND coalesce(o.occurred_at, m.created_at) <= s.cutoff
          -- Membership is frozen once the lot's line exists.
          AND NOT EXISTS (
              SELECT FROM public.count_line l
              WHERE (l.operator_id, l.site_id, l.entity_key, l.snapshot_id, l.lot_id)
                    = (m.operator_id, m.site_id, m.entity_key, s.id, m.lot_id))
    ) THEN
        RAISE EXCEPTION 'Movement is outside this count' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER member_cutoff BEFORE INSERT ON public.snapshot_movement
    FOR EACH ROW EXECUTE FUNCTION public.check_snapshot_movement();

CREATE FUNCTION public.check_count_line() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE total numeric;
BEGIN
    SELECT coalesce(sum(m.qty_signed), 0) INTO total
    FROM public.snapshot_movement s
    JOIN public.stock_movement m
      ON (m.operator_id, m.site_id, m.entity_key, m.id)
         = (s.operator_id, s.site_id, s.entity_key, s.movement_id)
    WHERE (s.operator_id, s.site_id, s.entity_key, s.snapshot_id)
          = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'), NEW.snapshot_id)
      AND m.lot_id = NEW.lot_id;
    IF NEW.expected <> total THEN
        RAISE EXCEPTION 'Expected quantity does not match its movements' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER line_expected BEFORE INSERT ON public.count_line
    FOR EACH ROW EXECUTE FUNCTION public.check_count_line();

CREATE FUNCTION public.check_variance_case() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.confirmed_cause IS NOT NULL OR NOT EXISTS (
        SELECT FROM public.count_line l
        JOIN public.count_snapshot s
          ON (s.operator_id, s.site_id, s.entity_key, s.id)
             = (l.operator_id, l.site_id, l.entity_key, l.snapshot_id)
        WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'), NEW.line_id)
          AND l.item_id = NEW.item_id AND l.observed - l.expected = NEW.delta
          AND s.business_date = NEW.business_date AND NEW.due_at > s.cutoff
    ) THEN
        RAISE EXCEPTION 'Case does not match its count line' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER case_source BEFORE INSERT ON public.variance_case
    FOR EACH ROW EXECUTE FUNCTION public.check_variance_case();
