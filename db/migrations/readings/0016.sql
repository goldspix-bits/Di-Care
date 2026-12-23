-- What the site approved: which meters exist, and what a release needs. The
-- owner adds revisions. No limit ships with the product.
CREATE TABLE public.asset_meter (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    asset_id uuid NOT NULL,
    asset_kind text NOT NULL CHECK (asset_kind IN ('loop', 'meter', 'machine')),
    -- The loop that its readings can hold, if any.
    loop_id uuid,
    kind text NOT NULL CHECK (kind ~ '^[a-z][a-z0-9_]{0,63}$'),
    unit text NOT NULL CHECK (unit ~ '^[A-Za-z0-9%/._-]{1,16}$'),
    revision integer NOT NULL CHECK (revision > 0),
    -- A counter that only rises, such as machine hours or electricity.
    cumulative boolean NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, asset_id, kind, revision),
    CHECK (asset_kind <> 'loop' OR loop_id = asset_id),
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, loop_id) REFERENCES public.centre_loop
);

CREATE TABLE public.loop_policy (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL CHECK (id <> '00000000-0000-0000-0000-000000000000'),
    loop_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    release_minutes integer NOT NULL CHECK (release_minutes BETWEEN 1 AND 1440),
    PRIMARY KEY (operator_id, site_id, entity_key, loop_id, revision),
    UNIQUE (operator_id, id),
    FOREIGN KEY (operator_id, site_id, entity_key, loop_id) REFERENCES public.centre_loop
);

CREATE TABLE public.loop_check (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    loop_id uuid NOT NULL,
    revision integer NOT NULL,
    kind text NOT NULL,
    unit text NOT NULL,
    maximum numeric(20, 6) NOT NULL CHECK (maximum >= 0),
    max_age_minutes integer NOT NULL CHECK (max_age_minutes BETWEEN 1 AND 1440),
    PRIMARY KEY (operator_id, site_id, entity_key, loop_id, revision, kind),
    FOREIGN KEY (operator_id, site_id, entity_key, loop_id, revision)
        REFERENCES public.loop_policy
);

CREATE TABLE public.asset_reading (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    -- The accepted event that reported it.
    id uuid NOT NULL,
    meter_id uuid NOT NULL,
    -- Kept as sent, also when it needs a review.
    value numeric(20, 6) NOT NULL CHECK (value >= 0),
    unit text NOT NULL,
    captured_at timestamptz NOT NULL CHECK (isfinite(captured_at)),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    review text CHECK (review IN ('wrong_unit', 'counter_reset', 'future')),
    actor_id uuid NOT NULL,
    -- The person whose assignment the actor was covering.
    acting_for uuid,
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, meter_id) REFERENCES public.asset_meter
);
CREATE INDEX asset_reading_latest ON public.asset_reading
    (operator_id, site_id, entity_key, meter_id, received_at DESC);
CREATE INDEX asset_reading_review ON public.asset_reading
    (operator_id, site_id, entity_key, received_at) WHERE review IS NOT NULL;

CREATE TABLE public.release_evidence (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    -- The accepted event that decided it.
    id uuid NOT NULL,
    loop_id uuid NOT NULL,
    -- The loop version that this decision created.
    version bigint NOT NULL CHECK (version > 1),
    policy_revision integer NOT NULL,
    proof_id uuid NOT NULL,
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    decided_at timestamptz NOT NULL,
    valid_until timestamptz NOT NULL CHECK (valid_until > decided_at),
    actor_id uuid NOT NULL,
    acting_for uuid,
    PRIMARY KEY (operator_id, id),
    UNIQUE (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, loop_id, version),
    UNIQUE (operator_id, proof_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, proof_id) REFERENCES public.step_up_proof,
    FOREIGN KEY (operator_id, site_id, entity_key, loop_id, policy_revision)
        REFERENCES public.loop_policy
);

CREATE TABLE public.release_check (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    release_id uuid NOT NULL,
    kind text NOT NULL,
    reading_id uuid NOT NULL,
    PRIMARY KEY (operator_id, release_id, kind),
    FOREIGN KEY (operator_id, site_id, entity_key, release_id)
        REFERENCES public.release_evidence (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, site_id, entity_key, reading_id)
        REFERENCES public.asset_reading (operator_id, site_id, entity_key, id)
);

-- A machine, station or meter that is out of service. It says nothing about
-- the water, and its return releases nothing.
CREATE TABLE public.asset_fault (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    asset_id uuid NOT NULL,
    station_id uuid,
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    owner_id uuid NOT NULL,
    due_at timestamptz NOT NULL CHECK (isfinite(due_at)),
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    return_event_id uuid CHECK (return_event_id <> id),
    PRIMARY KEY (operator_id, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, return_event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, owner_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, station_id) REFERENCES public.centre_station
);
CREATE UNIQUE INDEX asset_fault_open ON public.asset_fault
    (operator_id, site_id, entity_key, asset_id) WHERE return_event_id IS NULL;

CREATE FUNCTION public.check_fault_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.return_event_id IS NULL AND NEW.return_event_id IS NOT NULL
            AND to_jsonb(NEW) - '{return_event_id,entity_key}'::text[]
              = to_jsonb(OLD) - '{return_event_id,entity_key}'::text[] THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'A fault can only be closed once' USING ERRCODE = '23514';
END
$$;
CREATE TRIGGER fault_change BEFORE UPDATE OR DELETE ON public.asset_fault
    FOR EACH ROW EXECUTE FUNCTION public.check_fault_change();
CREATE TRIGGER fault_truncate BEFORE TRUNCATE ON public.asset_fault
    FOR EACH STATEMENT EXECUTE FUNCTION public.check_fault_change();

-- After the check for holds and contact, which already locked the station.
CREATE FUNCTION public.check_station_fault() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF EXISTS (
        SELECT FROM public.asset_fault f
        WHERE (f.operator_id, f.site_id, f.entity_key, f.station_id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.station_id)
          AND f.return_event_id IS NULL
    ) THEN
        RAISE EXCEPTION 'The station is out of service' USING ERRCODE = 'DC003';
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER start_station_fault AFTER UPDATE ON public.care_session
    FOR EACH ROW WHEN (NEW.state = 'started' AND OLD.state <> 'started')
    EXECUTE FUNCTION public.check_station_fault();

-- The person behind the current assignment, if it only covers for somebody.
CREATE FUNCTION public.acting_for() RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT original.principal_id
    FROM public.assignment a
    JOIN public.assignment original
      ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
    WHERE a.operator_id::text = current_setting('care.operator_id', true)
      AND a.id::text = current_setting('care.assignment_id', true)
      AND a.principal_id::text = current_setting('care.principal_id', true)
$$;
REVOKE ALL ON FUNCTION public.acting_for() FROM PUBLIC;

-- Whether a person has an assignment here now, so that work can be given to them.
-- It answers only for the caller's own active scope.
CREATE FUNCTION public.works_here(person uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT public.scope_active() AND EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND a.site_id::text = current_setting('care.site_id', true)
          AND coalesce(a.entity_id::text, 'site') = current_setting('care.entity_id', true)
          AND a.principal_id = person
          AND a.revoked_at IS NULL
          AND a.starts_at <= statement_timestamp() AND statement_timestamp() < a.expires_at
    )
$$;
REVOKE ALL ON FUNCTION public.works_here(uuid) FROM PUBLIC;

-- Runs as the owner, so that nobody has to be able to read assignments.
CREATE FUNCTION public.judge_reading() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    meter public.asset_meter;
    earlier numeric;
BEGIN
    SELECT m.* INTO meter FROM public.asset_meter m
    WHERE (m.operator_id, m.site_id, m.id) = (NEW.operator_id, NEW.site_id, NEW.meter_id)
      AND m.entity_id IS NOT DISTINCT FROM NEW.entity_id;
    -- A start or release on this loop waits, and then sees this reading.
    PERFORM 1 FROM public.centre_loop l
    WHERE (l.operator_id, l.site_id, l.loop_id)
          = (NEW.operator_id, NEW.site_id, meter.loop_id)
      AND l.entity_id IS NOT DISTINCT FROM NEW.entity_id
    FOR UPDATE;
    NEW.received_at := clock_timestamp();
    NEW.acting_for := public.acting_for();
    NEW.review := NULL;
    IF NEW.captured_at > NEW.received_at + interval '2 minutes' THEN
        NEW.review := 'future';
    ELSIF NEW.unit <> meter.unit THEN
        NEW.review := 'wrong_unit';
    ELSIF meter.cumulative THEN
        SELECT r.value INTO earlier FROM public.asset_reading r
        WHERE (r.operator_id, r.site_id, r.meter_id)
              = (NEW.operator_id, NEW.site_id, NEW.meter_id)
          AND r.entity_id IS NOT DISTINCT FROM NEW.entity_id
          AND r.review IS NULL AND r.captured_at <= NEW.captured_at
        ORDER BY r.captured_at DESC, r.received_at DESC LIMIT 1;
        IF NEW.value < earlier THEN
            NEW.review := 'counter_reset';
        END IF;
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER reading_review BEFORE INSERT ON public.asset_reading
    FOR EACH ROW EXECUTE FUNCTION public.judge_reading();

-- Over the limit of the current policy, a reading is also a hold.
CREATE FUNCTION public.hold_on_reading() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO public.loop_hold
        (operator_id, site_id, entity_id, id, loop_id, policy_version, actor_id)
    SELECT NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.id, m.loop_id,
           'site-' || c.revision, NEW.actor_id
    FROM public.asset_meter m
    JOIN public.loop_check c USING (operator_id, site_id, entity_key, loop_id, kind, unit)
    WHERE (m.operator_id, m.site_id, m.entity_key, m.id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.meter_id)
      AND c.revision = (
          SELECT max(p.revision) FROM public.loop_policy p
          WHERE (p.operator_id, p.site_id, p.entity_key, p.loop_id)
                = (m.operator_id, m.site_id, m.entity_key, m.loop_id))
      AND NEW.value > c.maximum;
    RETURN NULL;
END
$$;
CREATE TRIGGER reading_hold AFTER INSERT ON public.asset_reading
    FOR EACH ROW WHEN (NEW.review IS NULL) EXECUTE FUNCTION public.hold_on_reading();

-- The only way to release a loop. The application login can call this, but it
-- cannot change a loop, a hold or a release by itself.
CREATE FUNCTION public.release_loop(
    command uuid, target uuid, expected bigint, revision integer,
    evidence uuid[], proof uuid, why text
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    ekey text := current_setting('care.entity_id', true);
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    behind uuid := public.acting_for();
    loop_now bigint;
    policy public.loop_policy;
    needed bigint;
    held_since timestamptz;
    moment timestamptz;
BEGIN
    IF NOT public.scope_active() OR NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id = op AND a.principal_id = me AND a.relation = 'release'
          AND a.id::text = current_setting('care.assignment_id', true)
    ) THEN
        RAISE EXCEPTION 'Not allowed to release' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, proof)
          AND p.actor_id = me AND p.consumed_event = command
          AND p.assignment_id::text = current_setting('care.assignment_id', true)
          AND p.action = 'loop.release' AND p.object_ref = 'loop/' || target
    ) THEN
        RAISE EXCEPTION 'A fresh second factor is required' USING ERRCODE = 'DC016';
    END IF;
    SELECT l.version INTO loop_now FROM public.centre_loop l
    WHERE (l.operator_id, l.site_id, l.entity_key, l.loop_id) = (op, place, ekey, target)
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown loop' USING ERRCODE = 'DC010';
    ELSIF loop_now <> expected THEN
        RAISE EXCEPTION 'The loop has changed' USING ERRCODE = 'DC011';
    END IF;
    -- After the lock, so that every reading that this waited for counts.
    moment := clock_timestamp();
    SELECT p.* INTO policy FROM public.loop_policy p
    WHERE (p.operator_id, p.site_id, p.entity_key, p.loop_id) = (op, place, ekey, target)
    ORDER BY p.revision DESC LIMIT 1;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'The site approved no policy' USING ERRCODE = 'DC012';
    ELSIF policy.revision IS DISTINCT FROM release_loop.revision THEN
        RAISE EXCEPTION 'The policy has changed' USING ERRCODE = 'DC013';
    END IF;
    IF EXISTS (
        SELECT FROM public.writer_contact w
        WHERE (w.operator_id, w.site_id, w.entity_key, w.loop_id) = (op, place, ekey, target)
          AND (w.lease_until > moment) IS NOT TRUE
    ) THEN
        RAISE EXCEPTION 'The loop writer is out of contact' USING ERRCODE = 'DC002';
    END IF;
    SELECT max(h.opened_at) INTO held_since FROM public.loop_hold h
    WHERE (h.operator_id, h.site_id, h.entity_key, h.loop_id) = (op, place, ekey, target)
      AND h.release_event_id IS NULL;
    IF EXISTS (
        SELECT FROM public.asset_reading r
        WHERE r.operator_id = op AND r.id = ANY (evidence)
          AND (r.actor_id IN (me, behind) OR r.acting_for IN (me, behind))
    ) OR EXISTS (
        SELECT FROM public.loop_hold h
        WHERE (h.operator_id, h.site_id, h.entity_key, h.loop_id) = (op, place, ekey, target)
          AND h.release_event_id IS NULL AND h.actor_id IN (me, behind)
    ) THEN
        RAISE EXCEPTION 'Somebody else has to decide' USING ERRCODE = 'DC014';
    END IF;
    SELECT count(*) INTO needed FROM public.loop_check c
    WHERE (c.operator_id, c.site_id, c.entity_key, c.loop_id, c.revision)
          = (op, place, ekey, target, policy.revision);
    INSERT INTO public.release_evidence
        (operator_id, site_id, entity_id, id, loop_id, version, policy_revision, proof_id,
         reason, decided_at, valid_until, actor_id, acting_for)
    VALUES (op, place, nullif(ekey, 'site')::uuid, command, target, expected + 1,
            policy.revision, proof, why, moment,
            moment + policy.release_minutes * interval '1 minute', me, behind);
    INSERT INTO public.release_check
        (operator_id, site_id, entity_id, release_id, kind, reading_id)
    SELECT op, place, nullif(ekey, 'site')::uuid, command, c.kind, r.id
    FROM public.loop_check c
    JOIN public.asset_meter m USING (operator_id, site_id, entity_key, loop_id, kind, unit)
    JOIN public.asset_reading r
      ON (r.operator_id, r.site_id, r.entity_key, r.meter_id)
         = (m.operator_id, m.site_id, m.entity_key, m.id)
    WHERE (c.operator_id, c.site_id, c.entity_key, c.loop_id, c.revision)
          = (op, place, ekey, target, policy.revision)
      AND r.id = ANY (evidence) AND r.review IS NULL AND r.value <= c.maximum
      AND r.captured_at <= moment
      AND r.captured_at > moment - c.max_age_minutes * interval '1 minute'
      -- Received too, because the clock of a device can run ahead.
      AND (held_since IS NULL OR least(r.captured_at, r.received_at) > held_since)
      -- Only the last reading of its kind on this loop speaks for it.
      AND NOT EXISTS (
          SELECT FROM public.asset_reading later
          JOIN public.asset_meter n
            ON (n.operator_id, n.site_id, n.entity_key, n.id)
               = (later.operator_id, later.site_id, later.entity_key, later.meter_id)
          WHERE (n.operator_id, n.site_id, n.entity_key, n.loop_id, n.kind)
                = (op, place, ekey, target, c.kind)
            AND later.received_at > r.received_at)
    ON CONFLICT DO NOTHING;
    IF needed = 0 OR cardinality(evidence) <> needed OR needed <> (
        SELECT count(*) FROM public.release_check k
        WHERE (k.operator_id, k.release_id) = (op, command)
    ) THEN
        RAISE EXCEPTION 'The evidence does not cover every check' USING ERRCODE = 'DC015';
    END IF;
    UPDATE public.loop_hold h SET release_event_id = command
    WHERE (h.operator_id, h.site_id, h.entity_key, h.loop_id) = (op, place, ekey, target)
      AND h.release_event_id IS NULL;
    UPDATE public.centre_loop l
    SET version = expected + 1, status = 'released', policy_id = policy.id,
        released_at = moment, confirmed_at = moment, confirmed_version = expected + 1,
        release_until = moment + policy.release_minutes * interval '1 minute',
        confirmed_until = moment + policy.release_minutes * interval '1 minute'
    WHERE (l.operator_id, l.site_id, l.entity_key, l.loop_id) = (op, place, ekey, target);
    RETURN expected + 1;
END
$$;
REVOKE ALL ON FUNCTION public.release_loop(uuid, uuid, bigint, integer, uuid[], uuid, text)
    FROM PUBLIC;
