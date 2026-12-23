-- What a shift had and needed at one moment. Null means that nobody knows.
CREATE TABLE public.shift_check (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    service_date date NOT NULL,
    shift_code text NOT NULL CHECK (shift_code <> ''),
    revision integer NOT NULL CHECK (revision > 0),
    cutoff timestamptz NOT NULL,
    recipe_id uuid,
    bookings integer CHECK (bookings >= 0),
    stations integer NOT NULL CHECK (stations >= 0),
    kits integer CHECK (kits >= 0),
    staff_present integer CHECK (staff_present >= 0),
    staff_needed integer CHECK (staff_needed >= 0),
    -- The version and readiness of each loop that serves a station.
    loops jsonb NOT NULL CHECK (jsonb_typeof(loops) = 'array'),
    gaps text[] NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, service_date, shift_code, revision),
    CHECK ((staff_present IS NULL) = (staff_needed IS NULL)),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, recipe_id) REFERENCES public.kit_recipe
);

-- Unresolved work with its owner. A gap closes only when a later check no longer
-- finds it. Actions and clinical follow-ups stay open until somebody closes them.
CREATE TABLE public.handover_task (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    check_id uuid NOT NULL,
    service_date date NOT NULL,
    shift_code text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('gap', 'action', 'clinical')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    -- What it is about, such as a session. Its scope is not checked here.
    subject_ref uuid,
    owner_id uuid NOT NULL,
    due_at timestamptz NOT NULL CHECK (isfinite(due_at)),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    closed_event_id uuid,
    outcome text CHECK (outcome ~ '^[a-z][a-z0-9_]{0,63}$'),
    state text GENERATED ALWAYS AS
        (CASE WHEN closed_event_id IS NULL THEN 'open' ELSE 'closed' END) STORED,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CHECK ((closed_event_id IS NULL) = (outcome IS NULL)),
    CHECK (kind <> 'gap' OR subject_ref IS NULL),
    FOREIGN KEY (operator_id, site_id, entity_key, check_id) REFERENCES public.shift_check,
    FOREIGN KEY (operator_id, closed_event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, owner_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity
);
CREATE UNIQUE INDEX handover_task_check ON public.handover_task
    (operator_id, site_id, entity_key, check_id, kind, reason, subject_ref) NULLS NOT DISTINCT;
CREATE UNIQUE INDEX handover_task_open ON public.handover_task
    (operator_id, site_id, entity_key, service_date, shift_code, kind, reason, subject_ref)
    NULLS NOT DISTINCT WHERE closed_event_id IS NULL;

CREATE FUNCTION public.check_task_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE closing text[] := '{closed_event_id,outcome,entity_key,state}';
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF EXISTS (
            SELECT FROM public.shift_check c
            WHERE (c.operator_id, c.site_id, c.entity_key, c.id, c.service_date, c.shift_code)
                  = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                     NEW.check_id, NEW.service_date, NEW.shift_code)
              AND (NEW.kind <> 'gap' OR NEW.reason = ANY (c.gaps))
        ) THEN
            RETURN NEW;
        END IF;
    ELSIF TG_OP = 'UPDATE' THEN
        IF OLD.closed_event_id IS NULL AND NEW.closed_event_id IS NOT NULL
            AND to_jsonb(NEW) - closing = to_jsonb(OLD) - closing THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'This change of a handover task is not allowed' USING ERRCODE = '23514';
END
$$;
CREATE TRIGGER task_change BEFORE INSERT OR UPDATE OR DELETE ON public.handover_task
    FOR EACH ROW EXECUTE FUNCTION public.check_task_change();
CREATE TRIGGER task_truncate BEFORE TRUNCATE ON public.handover_task
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER shift_check_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.shift_check
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- At commit, the latest check of a shift has one open task for exactly its gaps.
CREATE FUNCTION public.check_gap_owners() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE wanted text[];
BEGIN
    SELECT c.gaps INTO wanted FROM public.shift_check c
    WHERE (c.operator_id, c.site_id, c.entity_key, c.service_date, c.shift_code)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.service_date, NEW.shift_code)
    ORDER BY c.revision DESC LIMIT 1;
    IF ARRAY(
        SELECT t.reason FROM public.handover_task t
        WHERE (t.operator_id, t.site_id, t.entity_key, t.service_date, t.shift_code, t.kind)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.service_date,
                 NEW.shift_code, 'gap')
          AND t.closed_event_id IS NULL ORDER BY 1
    ) <> ARRAY(SELECT unnest(wanted) ORDER BY 1) THEN
        RAISE EXCEPTION 'Every gap needs an owner and a due time' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER check_owners AFTER INSERT ON public.shift_check
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.check_gap_owners();
CREATE CONSTRAINT TRIGGER task_owners AFTER INSERT OR UPDATE ON public.handover_task
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.kind = 'gap') EXECUTE FUNCTION public.check_gap_owners();
