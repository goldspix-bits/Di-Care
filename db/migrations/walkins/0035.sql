-- A patient who comes without a booking gets a session at once. If the booking arrives
-- later, it waits for the manager, so that one treatment never becomes two sessions.
CREATE FUNCTION public.require_manager() RETURNS void
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT public.scope_active() OR NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.id::text = current_setting('care.assignment_id', true)
          AND a.principal_id::text = current_setting('care.principal_id', true)
          AND a.relation = 'manager'
    ) THEN
        RAISE EXCEPTION 'Manager assignment required' USING ERRCODE = '42501';
    END IF;
END
$$;

CREATE TABLE public.walk_in (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    session_id uuid NOT NULL,
    event_id uuid NOT NULL,
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, session_id),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session
);

-- A booking for the same patient and day as a walk-in. It has no session of its own.
CREATE TABLE public.booking_match (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    booking_id uuid NOT NULL,
    session_id uuid NOT NULL,
    event_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, booking_id),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, booking_id)
        REFERENCES public.external_booking (operator_id, site_id, entity_key, booking_id),
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.walk_in
);
CREATE INDEX booking_match_session ON public.booking_match
    (operator_id, site_id, entity_key, session_id);

CREATE TABLE public.match_decision (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    booking_id uuid NOT NULL,
    event_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('same', 'other')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, booking_id),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, booking_id) REFERENCES public.booking_match
);

CREATE TRIGGER walk_in_kept BEFORE UPDATE OR DELETE OR TRUNCATE ON public.walk_in
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER booking_match_kept BEFORE UPDATE OR DELETE OR TRUNCATE ON public.booking_match
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER match_decision_kept BEFORE UPDATE OR DELETE OR TRUNCATE ON public.match_decision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

CREATE FUNCTION public.check_walk_in() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.require_manager();
    IF NOT EXISTS (
        SELECT FROM public.care_session s
        JOIN public.external_booking b ON (b.operator_id, b.site_id, b.entity_key, b.booking_id)
            = (s.operator_id, s.site_id, s.entity_key, s.booking_id)
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.session_id)
          AND b.source = 'walk_in'
    ) THEN
        RAISE EXCEPTION 'This session came from a booking' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER walk_in_rules BEFORE INSERT ON public.walk_in
    FOR EACH ROW EXECUTE FUNCTION public.check_walk_in();

-- One walk-in waits for one booking at a time, and is the same as one at most.
CREATE FUNCTION public.check_booking_match() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
BEGIN
    PERFORM FROM public.care_session s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.session_id) FOR UPDATE;
    IF EXISTS (
        SELECT FROM public.booking_match m
        LEFT JOIN public.match_decision d ON (d.operator_id, d.site_id, d.entity_key, d.booking_id)
            = (m.operator_id, m.site_id, m.entity_key, m.booking_id)
        WHERE (m.operator_id, m.site_id, m.entity_key, m.session_id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.session_id)
          AND d.verdict IS DISTINCT FROM 'other'
    ) OR EXISTS (
        SELECT FROM public.care_session s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.booking_id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.booking_id)
    ) THEN
        RAISE EXCEPTION 'This booking cannot wait for the walk-in' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER booking_match_rules BEFORE INSERT ON public.booking_match
    FOR EACH ROW EXECUTE FUNCTION public.check_booking_match();

CREATE FUNCTION public.check_match_decision() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.require_manager();
    IF NEW.verdict = 'same' AND NOT EXISTS (
        SELECT FROM public.booking_match m
        JOIN public.care_session s ON (s.operator_id, s.site_id, s.entity_key, s.id)
            = (m.operator_id, m.site_id, m.entity_key, m.session_id)
        WHERE (m.operator_id, m.site_id, m.entity_key, m.booking_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.booking_id)
          AND s.state NOT IN ('cancelled', 'missed')
        FOR UPDATE OF s
    ) THEN
        RAISE EXCEPTION 'The walk-in did not take place' USING ERRCODE = 'DC133';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER match_decision_rules BEFORE INSERT ON public.match_decision
    FOR EACH ROW EXECUTE FUNCTION public.check_match_decision();

-- Whatever adds sessions, a booking that waits or is the walk-in gets none.
CREATE FUNCTION public.check_matched_session() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF EXISTS (
        SELECT FROM public.booking_match m
        LEFT JOIN public.match_decision d ON (d.operator_id, d.site_id, d.entity_key, d.booking_id)
            = (m.operator_id, m.site_id, m.entity_key, m.booking_id)
        WHERE (m.operator_id, m.site_id, m.entity_key, m.booking_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.booking_id)
          AND d.verdict IS DISTINCT FROM 'other'
    ) THEN
        RAISE EXCEPTION 'This booking may already have its session' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER matched_session BEFORE INSERT ON public.care_session
    FOR EACH ROW EXECUTE FUNCTION public.check_matched_session();

-- Holds each new booking whose patient has a walk-in on that day. Returns every booking
-- of the list that has a match, new or earlier.
CREATE FUNCTION public.match_walk_ins(
    bookings text[], patients uuid[], days text[], event uuid
) RETURNS SETOF text
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    wanted record;
    waiting uuid;
BEGIN
    FOR wanted IN
        SELECT b.*, w.patient, w.day
        FROM unnest(bookings, patients, days) AS w(name, patient, day)
        JOIN public.external_booking b ON b.source_booking_id = w.name
        WHERE b.source = 'register' AND NOT EXISTS (
            SELECT FROM public.care_session s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.booking_id)
                  = (b.operator_id, b.site_id, b.entity_key, b.booking_id))
          AND NOT EXISTS (
            SELECT FROM public.booking_match m
            WHERE (m.operator_id, m.site_id, m.entity_key, m.booking_id)
                  = (b.operator_id, b.site_id, b.entity_key, b.booking_id))
        ORDER BY w.name
    LOOP
        SELECT s.id INTO waiting FROM public.walk_in v
        JOIN public.care_session s ON (s.operator_id, s.site_id, s.entity_key, s.id)
            = (v.operator_id, v.site_id, v.entity_key, v.session_id)
        JOIN public.import_row r ON (r.operator_id, r.batch_id, r.line)
            = (s.operator_id, s.batch_id, s.line)
        WHERE (v.operator_id, v.site_id, v.entity_key)
              = (wanted.operator_id, wanted.site_id, wanted.entity_key)
          AND s.patient_ref = wanted.patient AND r.payload->>'service_date' = wanted.day
          AND s.state NOT IN ('cancelled', 'missed')
          AND NOT EXISTS (
              SELECT FROM public.booking_match m
              LEFT JOIN public.match_decision d
                ON (d.operator_id, d.site_id, d.entity_key, d.booking_id)
                   = (m.operator_id, m.site_id, m.entity_key, m.booking_id)
              WHERE (m.operator_id, m.site_id, m.entity_key, m.session_id)
                    = (s.operator_id, s.site_id, s.entity_key, s.id)
                AND d.verdict IS DISTINCT FROM 'other')
        ORDER BY v.created_at LIMIT 1;
        IF waiting IS NOT NULL THEN
            INSERT INTO public.booking_match
                (operator_id, site_id, entity_id, booking_id, session_id, event_id, actor_id)
            VALUES (wanted.operator_id, wanted.site_id, wanted.entity_id, wanted.booking_id,
                waiting, event, current_setting('care.principal_id')::uuid);
        END IF;
    END LOOP;
    RETURN QUERY SELECT b.source_booking_id FROM public.booking_match m
        JOIN public.external_booking b ON (b.operator_id, b.site_id, b.entity_key, b.booking_id)
            = (m.operator_id, m.site_id, m.entity_key, m.booking_id)
        WHERE b.source = 'register' AND b.source_booking_id = ANY(bookings);
END
$$;

-- An invoice names the booking. The care is on the session of the walk-in.
CREATE FUNCTION public.walk_in_sessions(bookings text[])
RETURNS TABLE (source_booking_id text, id uuid)
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT b.source_booking_id, m.session_id FROM public.booking_match m
    JOIN public.match_decision d ON (d.operator_id, d.site_id, d.entity_key, d.booking_id)
        = (m.operator_id, m.site_id, m.entity_key, m.booking_id) AND d.verdict = 'same'
    JOIN public.external_booking b ON (b.operator_id, b.site_id, b.entity_key, b.booking_id)
        = (m.operator_id, m.site_id, m.entity_key, m.booking_id)
    WHERE b.source = 'register' AND b.source_booking_id = ANY(bookings)
$$;
