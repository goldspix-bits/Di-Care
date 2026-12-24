-- Care that went on without a connection is written on paper and entered afterwards.
-- This never opens a start: the entry holds the whole treatment, and it has ended.
CREATE TABLE public.downtime_entry (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    session_id uuid NOT NULL,
    event_id uuid NOT NULL,
    -- The number of the sheet. Each sheet is entered once.
    paper_ref text NOT NULL CHECK (paper_ref ~ '^[A-Z0-9][A-Z0-9/_.-]{0,63}$'),
    station_id uuid NOT NULL,
    started_at timestamptz NOT NULL CHECK (isfinite(started_at)),
    ended_at timestamptz NOT NULL CHECK (isfinite(ended_at)),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, session_id),
    UNIQUE (operator_id, site_id, entity_key, paper_ref),
    CHECK (started_at < ended_at),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.care_session,
    FOREIGN KEY (operator_id, site_id, entity_key, station_id) REFERENCES public.centre_station
);
CREATE INDEX downtime_entry_time ON public.downtime_entry
    (operator_id, site_id, entity_key, created_at);

-- Somebody else compares the entry with the sheet and with the water log on paper.
CREATE TABLE public.downtime_review (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    session_id uuid NOT NULL,
    event_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('confirmed', 'disputed')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, session_id),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, session_id) REFERENCES public.downtime_entry
);

CREATE TRIGGER downtime_entry_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.downtime_entry
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER downtime_review_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.downtime_review
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

CREATE FUNCTION public.check_downtime_entry() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    now_at timestamptz := clock_timestamp();
BEGIN
    IF NEW.ended_at > now_at + interval '5 minutes' THEN
        RAISE EXCEPTION 'The treatment has not ended' USING ERRCODE = 'DC134';
    ELSIF NEW.started_at < now_at - interval '7 days' THEN
        RAISE EXCEPTION 'The treatment is too long ago' USING ERRCODE = 'DC135';
    ELSIF NOT EXISTS (
        SELECT FROM public.care_session s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.session_id) AND s.state = 'draft'
    ) THEN
        RAISE EXCEPTION 'The session has begun or ended' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER downtime_entry_rules BEFORE INSERT ON public.downtime_entry
    FOR EACH ROW EXECUTE FUNCTION public.check_downtime_entry();

-- Start and end are saved together with the entry, or not at all. So no session that is
-- still open can rest on one.
CREATE FUNCTION public.check_downtime_ended() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.care_session s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.session_id)
          AND s.state IN ('completed', 'shortened') AND s.station_id = NEW.station_id
    ) THEN
        RAISE EXCEPTION 'A treatment on paper is entered with its end' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER downtime_entry_ended AFTER INSERT ON public.downtime_entry
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.check_downtime_ended();

-- Runs as the owner, still under the policies, so a start needs no right to this table.
CREATE FUNCTION public.from_paper(op uuid, place uuid, ekey text, target uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT FROM public.downtime_entry d
        WHERE (d.operator_id, d.site_id, d.entity_key, d.session_id) = (op, place, ekey, target))
$$;

-- What the loop is like now says nothing about a treatment that is over.
DROP TRIGGER start_blocks ON public.care_session;
CREATE TRIGGER start_blocks AFTER UPDATE ON public.care_session
    FOR EACH ROW WHEN (NEW.state = 'started' AND OLD.state <> 'started'
        AND NOT public.from_paper(NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.id))
    EXECUTE FUNCTION public.check_start_blocks();
DROP TRIGGER start_station_fault ON public.care_session;
CREATE TRIGGER start_station_fault AFTER UPDATE ON public.care_session
    FOR EACH ROW WHEN (NEW.state = 'started' AND OLD.state <> 'started'
        AND NOT public.from_paper(NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.id))
    EXECUTE FUNCTION public.check_station_fault();
DROP TRIGGER start_evidence ON public.care_session;
CREATE TRIGGER start_evidence AFTER UPDATE ON public.care_session
    FOR EACH ROW WHEN (NEW.state = 'started' AND OLD.state <> 'started'
        AND NOT public.from_paper(NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.id))
    EXECUTE FUNCTION public.check_start_evidence();

-- One command enters both the start and the end.
ALTER TABLE public.session_event
    DROP CONSTRAINT session_event_operator_id_event_id_session_id_key,
    ADD CONSTRAINT session_event_command UNIQUE (operator_id, event_id, session_id, kind);

CREATE FUNCTION public.check_downtime_review() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    entered public.downtime_entry;
BEGIN
    PERFORM public.require_manager();
    SELECT * INTO entered FROM public.downtime_entry d
    WHERE (d.operator_id, d.site_id, d.entity_key, d.session_id)
          = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'), NEW.session_id);
    IF public.same_hand(entered.actor_id, entered.created_at) THEN
        RAISE EXCEPTION 'Somebody else has to compare it' USING ERRCODE = 'DC136';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER downtime_review_rules BEFORE INSERT ON public.downtime_review
    FOR EACH ROW EXECUTE FUNCTION public.check_downtime_review();
