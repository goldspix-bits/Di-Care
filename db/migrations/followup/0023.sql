-- Something that disrupted care, and every booking that it affected.
CREATE TABLE public.incident (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    -- The handover task that it came from, if there was one.
    task_id uuid,
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, task_id) REFERENCES public.handover_task
);

-- The original booking of a follow-up. It never changes, whatever replaces it.
CREATE TABLE public.incident_booking (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    incident_id uuid NOT NULL,
    booking_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, incident_id, booking_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, incident_id) REFERENCES public.incident,
    FOREIGN KEY (operator_id, site_id, entity_key, booking_id)
        REFERENCES public.external_booking (operator_id, site_id, entity_key, booking_id)
);
CREATE INDEX incident_booking_original ON public.incident_booking
    (operator_id, site_id, entity_key, booking_id);

-- Every step of a follow-up. The last revision is the present one.
CREATE TABLE public.follow_up (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    link_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    event_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    due_at timestamptz NOT NULL CHECK (isfinite(due_at)),
    action text NOT NULL CHECK (action ~ '^[a-z][a-z0-9_]{0,63}$'),
    state text NOT NULL
        CHECK (state IN ('open', 'proposed', 'rebooked', 'done', 'not_needed')),
    -- Why the care team ended it.
    reason text CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    proposed_on date,
    replacement_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, link_id, revision),
    CHECK ((reason IS NULL) = (state IN ('open', 'proposed'))),
    CHECK ((proposed_on IS NOT NULL) = (state IN ('proposed', 'rebooked'))),
    CHECK (CASE state WHEN 'proposed' THEN true
        WHEN 'rebooked' THEN replacement_id IS NOT NULL ELSE replacement_id IS NULL END),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, owner_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, link_id) REFERENCES public.incident_booking,
    FOREIGN KEY (operator_id, site_id, entity_key, replacement_id)
        REFERENCES public.external_booking (operator_id, site_id, entity_key, booking_id)
);
CREATE UNIQUE INDEX follow_up_replaces_one ON public.follow_up
    (operator_id, site_id, entity_key, replacement_id) WHERE state = 'rebooked';

-- One booking at a time, so that two people cannot take the same step.
CREATE FUNCTION public.lock_booking(operator uuid, site uuid, entity text, booking uuid)
RETURNS void LANGUAGE sql SET search_path = pg_catalog, pg_temp AS $$
    SELECT pg_advisory_xact_lock(
        hashtextextended(concat_ws(':', 'booking', operator, site, entity, booking), 0))
$$;

-- Whether the caller acts under this relation now. The service cannot read assignments.
CREATE FUNCTION public.holds_relation(wanted text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT public.scope_active() AND EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND a.principal_id::text = current_setting('care.principal_id', true)
          AND a.id::text = current_setting('care.assignment_id', true)
          AND a.relation = wanted)
$$;
REVOKE ALL ON FUNCTION public.holds_relation(text) FROM PUBLIC;

CREATE FUNCTION public.check_incident_booking() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE scope_key text := coalesce(NEW.entity_id::text, 'site');
BEGIN
    PERFORM public.lock_booking(NEW.operator_id, NEW.site_id, scope_key, NEW.booking_id);
    IF NOT EXISTS (
        SELECT FROM public.care_session s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.booking_id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.booking_id)
          AND s.state <> 'completed'
    ) THEN
        RAISE EXCEPTION 'This booking was delivered' USING ERRCODE = 'DC064';
    ELSIF EXISTS (
        SELECT FROM public.incident_booking b
        WHERE (b.operator_id, b.site_id, b.entity_key, b.booking_id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.booking_id)
          AND NOT EXISTS (
              SELECT FROM public.follow_up f
              WHERE (f.operator_id, f.site_id, f.entity_key, f.link_id)
                    = (b.operator_id, b.site_id, b.entity_key, b.id)
                AND f.state NOT IN ('open', 'proposed'))
    ) THEN
        RAISE EXCEPTION 'Somebody follows this booking already' USING ERRCODE = 'DC061';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER incident_booking_source BEFORE INSERT ON public.incident_booking
    FOR EACH ROW EXECUTE FUNCTION public.check_incident_booking();

CREATE FUNCTION public.check_follow_up() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    original uuid;
    last public.follow_up;
BEGIN
    SELECT b.booking_id INTO original FROM public.incident_booking b
    WHERE (b.operator_id, b.site_id, b.entity_key, b.id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.link_id);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown follow-up' USING ERRCODE = 'DC060';
    END IF;
    IF NEW.state NOT IN ('open', 'proposed') AND NOT public.holds_relation('capture') THEN
        RAISE EXCEPTION 'Only the care team ends a follow-up' USING ERRCODE = '42501';
    END IF;
    PERFORM public.lock_booking(NEW.operator_id, NEW.site_id, scope_key, original);
    -- A new statement, so it sees everything that this waited for.
    SELECT f.* INTO last FROM public.follow_up f
    WHERE (f.operator_id, f.site_id, f.entity_key, f.link_id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.link_id)
    ORDER BY f.revision DESC LIMIT 1;
    IF last.state NOT IN ('open', 'proposed') THEN
        RAISE EXCEPTION 'Already resolved' USING ERRCODE = 'DC062';
    ELSIF NEW.revision <> coalesce(last.revision, 0) + 1 THEN
        RAISE EXCEPTION 'Somebody changed it' USING ERRCODE = 'DC063';
    END IF;
    IF NEW.replacement_id IS NOT NULL THEN
        PERFORM public.lock_booking(NEW.operator_id, NEW.site_id, scope_key,
            NEW.replacement_id);
        IF NOT EXISTS (
            SELECT FROM public.care_session s
            JOIN public.import_row r
              ON (r.operator_id, r.batch_id, r.line) = (s.operator_id, s.batch_id, s.line)
            JOIN public.care_session o
              ON (o.operator_id, o.site_id, o.entity_key, o.booking_id)
                 = (s.operator_id, s.site_id, s.entity_key, original)
            JOIN public.import_row q
              ON (q.operator_id, q.batch_id, q.line) = (o.operator_id, o.batch_id, o.line)
            WHERE (s.operator_id, s.site_id, s.entity_key, s.booking_id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.replacement_id)
              AND s.booking_id <> original AND s.patient_ref = o.patient_ref
              AND s.state NOT IN ('missed', 'cancelled')
              AND r.payload ->> 'service_date' = NEW.proposed_on::text
              AND r.payload ->> 'service_date' >= q.payload ->> 'service_date'
        ) OR EXISTS (
            SELECT FROM public.follow_up f
            WHERE (f.operator_id, f.site_id, f.entity_key, f.replacement_id, f.state)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.replacement_id, 'rebooked')
        ) THEN
            RAISE EXCEPTION 'This booking replaces nothing' USING ERRCODE = 'DC065';
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER follow_up_step BEFORE INSERT ON public.follow_up
    FOR EACH ROW EXECUTE FUNCTION public.check_follow_up();

-- At commit, every affected booking has an owner, a due time and an action.
CREATE FUNCTION public.check_follow_up_owner() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.follow_up f
        WHERE (f.operator_id, f.site_id, f.entity_key, f.link_id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.id)
    ) THEN
        RAISE EXCEPTION 'An affected booking needs an owner' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER booking_owner AFTER INSERT ON public.incident_booking
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.check_follow_up_owner();
CREATE TRIGGER incident_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.incident
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER incident_booking_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.incident_booking
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER follow_up_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.follow_up
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
