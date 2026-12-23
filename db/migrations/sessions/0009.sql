-- A stored generated value backfills every existing booking and gives the same
-- identity after a restore or a repeated upgrade.
ALTER TABLE public.external_booking
    ADD COLUMN entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    ADD COLUMN booking_id uuid GENERATED ALWAYS AS (
        md5(operator_id::text || site_id::text || coalesce(entity_id::text, 'site')
            || length(source)::text || ':' || source || source_booking_id)::uuid
    ) STORED,
    ADD CONSTRAINT booking_identity UNIQUE (operator_id, site_id, entity_key, booking_id);

CREATE INDEX import_row_service_date ON public.import_row
    (operator_id, (payload->>'service_date'), (payload->>'shift_code'));

CREATE TABLE public.care_session (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    booking_id uuid NOT NULL,
    patient_ref uuid NOT NULL,
    -- The imported row that supplied the schedule details.
    batch_id uuid NOT NULL,
    line integer NOT NULL,
    station_id uuid,
    loop_version bigint CHECK (loop_version > 0),
    state text NOT NULL DEFAULT 'draft'
        CHECK (state IN ('draft', 'started', 'completed', 'shortened', 'cancelled', 'missed')),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, booking_id),
    CHECK (CASE WHEN state IN ('started', 'completed', 'shortened')
        THEN station_id IS NOT NULL AND loop_version IS NOT NULL
        ELSE station_id IS NULL AND loop_version IS NULL END),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, booking_id)
        REFERENCES public.external_booking (operator_id, site_id, entity_key, booking_id),
    FOREIGN KEY (operator_id, batch_id, line) REFERENCES public.import_row,
    FOREIGN KEY (operator_id, site_id, entity_key, station_id) REFERENCES public.centre_station
);
CREATE INDEX care_session_import ON public.care_session (operator_id, batch_id, line);
CREATE INDEX care_session_open ON public.care_session (operator_id, site_id, entity_key, state)
    WHERE state IN ('draft', 'started');

CREATE FUNCTION public.check_session_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.state <> 'draft' OR NEW.version <> 1 THEN
            RAISE EXCEPTION 'A session begins as a draft' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (OLD.operator_id, OLD.site_id, OLD.entity_id, OLD.id, OLD.booking_id, OLD.patient_ref,
        OLD.batch_id, OLD.line, OLD.created_at, OLD.actor_id)
       IS DISTINCT FROM
       (NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.id, NEW.booking_id, NEW.patient_ref,
        NEW.batch_id, NEW.line, NEW.created_at, NEW.actor_id)
       OR NEW.version <> OLD.version + 1
       OR (OLD.state, NEW.state) NOT IN (
           ('draft', 'started'), ('draft', 'cancelled'), ('draft', 'missed'),
           ('started', 'completed'), ('started', 'shortened'))
       OR (OLD.state = 'started' AND (OLD.station_id, OLD.loop_version)
           IS DISTINCT FROM (NEW.station_id, NEW.loop_version))
    THEN
        RAISE EXCEPTION 'Session change is not allowed' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER session_change BEFORE INSERT OR UPDATE ON public.care_session
    FOR EACH ROW EXECUTE FUNCTION public.check_session_change();

CREATE TABLE public.session_event (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    session_id uuid NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal > 0),
    kind text NOT NULL
        CHECK (kind IN ('drafted', 'started', 'completed', 'shortened', 'cancelled', 'missed')),
    event_id uuid NOT NULL,
    observed_at timestamptz NOT NULL CHECK (isfinite(observed_at)),
    reason text CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, session_id, ordinal),
    UNIQUE (operator_id, event_id, session_id),
    CHECK (kind NOT IN ('shortened', 'cancelled', 'missed') OR reason IS NOT NULL),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session
);
CREATE UNIQUE INDEX session_event_once ON public.session_event
    (operator_id, site_id, entity_key, session_id, kind);
CREATE UNIQUE INDEX session_event_terminal ON public.session_event
    (operator_id, site_id, entity_key, session_id)
    WHERE kind IN ('completed', 'shortened', 'cancelled', 'missed');

-- The observation key is operator-wide, so confirm that its scope matches too.
CREATE FUNCTION public.check_session_event() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
          AND o.site_id = NEW.site_id AND o.entity_id IS NOT DISTINCT FROM NEW.entity_id
    ) THEN
        RAISE EXCEPTION 'Event belongs to another scope' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER session_event_scope BEFORE INSERT ON public.session_event
    FOR EACH ROW EXECUTE FUNCTION public.check_session_event();
CREATE TRIGGER session_event_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.session_event
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

CREATE TABLE public.service_disposition (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    session_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    rate_revision uuid,
    ownership text CHECK (ownership IN ('FIRST', 'REPEAT', 'BYO')),
    status text NOT NULL CHECK (status IN ('review', 'confirmed')),
    review_reasons text[] NOT NULL DEFAULT '{}'
        CHECK (review_reasons <@ ARRAY['missing_scan', 'missing_rate']),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, session_id, revision),
    CHECK ((ownership IS NULL) = ('missing_scan' = ANY (review_reasons))),
    CHECK ((rate_revision IS NULL) = ('missing_rate' = ANY (review_reasons))),
    CHECK ((status = 'review') = (cardinality(review_reasons) > 0)),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, rate_revision) REFERENCES public.service_rate,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session
);

CREATE FUNCTION public.check_service_disposition() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.care_session s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'), NEW.session_id)
          AND s.state IN ('completed', 'shortened')
    ) THEN
        RAISE EXCEPTION 'Only a delivered session has a disposition' USING ERRCODE = '23514';
    END IF;
    IF NEW.rate_revision IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.service_rate r
        WHERE r.operator_id = NEW.operator_id AND r.rate_revision = NEW.rate_revision
          AND r.site_id = NEW.site_id AND r.entity_id = NEW.entity_id
          AND (NEW.ownership IS NULL OR r.disposition = NEW.ownership)
    ) THEN
        RAISE EXCEPTION 'Rate does not apply to this service' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER disposition_scope BEFORE INSERT ON public.service_disposition
    FOR EACH ROW EXECUTE FUNCTION public.check_service_disposition();
CREATE TRIGGER disposition_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.service_disposition
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
