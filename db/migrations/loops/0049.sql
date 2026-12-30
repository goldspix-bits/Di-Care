-- Close the gaps that a review of holds, contact and releases found.

-- Whose assignment the reporter was covering, as every reading already says.
ALTER TABLE public.loop_hold ADD COLUMN acting_for uuid;
-- Who read the meter, if somebody else was signed in when the device sent it. Only
-- the device says so, and a wrong name must never keep a hold out.
ALTER TABLE public.loop_hold ADD COLUMN recorded_by uuid;
-- Whom the sender and that person covered here, between the reading and its arrival.
-- Everybody else whom a device named as the reader, and whom they covered, is here too.
ALTER TABLE public.loop_hold ADD COLUMN recorded_for uuid[];
-- The device keeps a secret, and the site registers the SHA-256 of it here.
ALTER TABLE public.writer_contact ADD COLUMN proof_hash text
    CHECK (proof_hash ~ '^[0-9a-f]{64}$');
-- The last holds that the device knew when a reading was entered. The clock of a device
-- can be wrong. But nobody can name a hold before there is one.
ALTER TABLE public.asset_reading ADD COLUMN known_holds uuid[];

-- Whom a person covered at a place at any time since a moment. A device named that
-- moment, and its clock can be ahead by any time. So the clock of the server counts, less
-- a month in which the device can have been without a connection.
CREATE FUNCTION public.covered_since(
    op uuid, place uuid, entity uuid, person uuid, since timestamptz
) RETURNS uuid[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT ARRAY(
        SELECT DISTINCT original.principal_id
        FROM public.assignment a
        JOIN public.assignment original
          ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
        WHERE a.operator_id = op AND a.principal_id = person
          AND a.site_id = place AND a.entity_id IS NOT DISTINCT FROM entity
          AND a.starts_at <= clock_timestamp()
          AND least(a.expires_at, a.revoked_at)
              >= least(clock_timestamp(), since) - interval '30 days')
$$;
REVOKE ALL ON FUNCTION public.covered_since(uuid, uuid, uuid, uuid, timestamptz) FROM PUBLIC;

CREATE FUNCTION public.name_hold_cover() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    also uuid := nullif(current_setting('care.hold_also', true), '')::uuid;
    since timestamptz;
BEGIN
    SELECT o.occurred_at INTO since FROM public.observation o
    WHERE (o.operator_id, o.event_id) = (NEW.operator_id, NEW.id);
    NEW.acting_for := public.acting_for();
    NEW.recorded_by := nullif(current_setting('care.hold_recorder', true), '')::uuid;
    NEW.recorded_for := public.covered_since(
            NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.recorded_by, since)
        || public.covered_since(
            NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.actor_id, since);
    IF also IS NOT NULL THEN
        NEW.recorded_for := NEW.recorded_for || also || public.covered_since(
            NEW.operator_id, NEW.site_id, NEW.entity_id, also, since);
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER hold_cover BEFORE INSERT ON public.loop_hold
    FOR EACH ROW EXECUTE FUNCTION public.name_hold_cover();

-- When a device sends a hold again, it can name a reader whom the hold does not know:
-- the first one, or another one. Every name keeps a person from the release, and none
-- is ever taken away.
CREATE FUNCTION public.name_hold_reader(hold uuid, person uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    found public.loop_hold;
    names uuid[];
BEGIN
    SELECT h.* INTO found FROM public.loop_hold h
    WHERE h.operator_id::text = current_setting('care.operator_id', true)
      AND h.site_id::text = current_setting('care.site_id', true)
      AND h.entity_key = current_setting('care.entity_id', true) AND h.id = hold;
    IF found.id IS NULL OR person IS NULL OR NOT public.scope_active() THEN
        RETURN;
    END IF;
    -- A release of this loop waits, and then sees the name.
    PERFORM 1 FROM public.centre_loop l
    WHERE (l.operator_id, l.site_id, l.entity_key, l.loop_id)
          = (found.operator_id, found.site_id, found.entity_key, found.loop_id)
    FOR UPDATE;
    names := person || public.covered_since(
        found.operator_id, found.site_id, found.entity_id, person,
        (SELECT o.occurred_at FROM public.observation o
         WHERE (o.operator_id, o.event_id) = (found.operator_id, hold)));
    -- Whoever is known already can still bring somebody whom they covered.
    UPDATE public.loop_hold h SET recorded_by = coalesce(h.recorded_by, person),
        recorded_for = coalesce(h.recorded_for, '{}') || ARRAY(
            SELECT DISTINCT n FROM unnest(names) n
            WHERE n <> ALL (coalesce(h.recorded_for, '{}')))
    WHERE (h.operator_id, h.id) = (found.operator_id, hold)
      AND NOT (coalesce(h.recorded_for, '{}') || coalesce(h.recorded_by, person)
               @> names AND h.recorded_by IS NOT NULL);
    -- One of them had closed this hold, before anybody knew that name. Unless somebody
    -- independent has released the loop since, the hold is open again.
    SELECT h.* INTO found FROM public.loop_hold h
    WHERE (h.operator_id, h.id) = (found.operator_id, hold);
    names := found.recorded_for || found.recorded_by || found.actor_id || found.acting_for;
    IF found.release_event_id IS NULL OR EXISTS (
        SELECT FROM public.release_evidence e
        WHERE (e.operator_id, e.site_id, e.entity_key, e.loop_id)
              = (found.operator_id, found.site_id, found.entity_key, found.loop_id)
          AND e.decided_at > found.opened_at
          AND (e.actor_id = ANY (names) OR e.acting_for = ANY (names)) IS NOT TRUE
    ) THEN
        RETURN;
    END IF;
    UPDATE public.loop_hold h SET release_event_id = NULL
    WHERE (h.operator_id, h.id) = (found.operator_id, hold);
    UPDATE public.centre_loop l SET version = l.version + 1,
        release_until = least(l.release_until, clock_timestamp()),
        confirmed_until = least(l.confirmed_until, clock_timestamp())
    WHERE (l.operator_id, l.site_id, l.entity_key, l.loop_id)
          = (found.operator_id, found.site_id, found.entity_key, found.loop_id);
END
$$;
REVOKE ALL ON FUNCTION public.name_hold_reader(uuid, uuid) FROM PUBLIC;

-- A hold ends with a release of the same loop, and with nothing else. It opens again only
-- if whoever released it turns out to be one of its readers.
CREATE OR REPLACE FUNCTION public.check_hold_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.recorded_by = coalesce(OLD.recorded_by, NEW.recorded_by)
            AND NEW.recorded_for @> coalesce(OLD.recorded_for, '{}')
            -- The key of the entity follows its id, and is not known yet here.
            AND to_jsonb(NEW) - '{recorded_by,recorded_for,entity_key}'::text[]
              = to_jsonb(OLD) - '{recorded_by,recorded_for,entity_key}'::text[] THEN
            RETURN NEW;
        END IF;
        IF NEW.release_event_id IS NULL
            AND to_jsonb(NEW) - '{release_event_id,entity_key}'::text[]
              = to_jsonb(OLD) - '{release_event_id,entity_key}'::text[]
            AND EXISTS (
                SELECT FROM public.release_evidence e
                WHERE (e.operator_id, e.id) = (OLD.operator_id, OLD.release_event_id)
                  AND ARRAY[e.actor_id, e.acting_for]
                      && (OLD.recorded_for || OLD.recorded_by)) THEN
            RETURN NEW;
        END IF;
        IF OLD.release_event_id IS NULL AND NEW.release_event_id IS NOT NULL
            AND (OLD.operator_id, OLD.site_id, OLD.id, OLD.loop_id, OLD.policy_version,
                 OLD.opened_at, OLD.actor_id)
              = (NEW.operator_id, NEW.site_id, NEW.id, NEW.loop_id, NEW.policy_version,
                 NEW.opened_at, NEW.actor_id)
            AND OLD.entity_id IS NOT DISTINCT FROM NEW.entity_id
            AND OLD.acting_for IS NOT DISTINCT FROM NEW.acting_for
            AND OLD.recorded_by IS NOT DISTINCT FROM NEW.recorded_by
            AND OLD.recorded_for IS NOT DISTINCT FROM NEW.recorded_for
            AND EXISTS (
                SELECT FROM public.release_evidence e
                WHERE (e.operator_id, e.site_id, e.entity_key, e.loop_id, e.id)
                      = (OLD.operator_id, OLD.site_id, OLD.entity_key, OLD.loop_id,
                         NEW.release_event_id)
                  AND e.decided_at > OLD.opened_at
            ) THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'A hold can only be closed once, by a release of its loop' USING ERRCODE = '23514';
END
$$;

-- A report proves its age by naming the contact before it.
CREATE OR REPLACE FUNCTION public.set_writer_lease() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    seen timestamptz := clock_timestamp();
    -- The time of the last contact, as the server told it to the device.
    echo timestamptz := nullif(current_setting('care.writer_echo', true), '')::timestamptz;
BEGIN
    IF TG_OP = 'INSERT' OR NEW.device_id IS DISTINCT FROM OLD.device_id
        OR NEW.proof_hash IS DISTINCT FROM OLD.proof_hash THEN
        NEW.sequence := 0;
        NEW.pending := 0;
        NEW.last_seen_at := NULL;
        NEW.lease_until := NULL;
        RETURN NEW;
    END IF;
    -- The lease of a stopped device ends with it. The application cannot write this.
    -- The key of the entity follows its id, and is not known yet here.
    IF OLD.lease_until IS NOT NULL AND NEW.lease_until IS NULL
        AND to_jsonb(NEW) - '{lease_until,entity_key}'::text[]
        = to_jsonb(OLD) - '{lease_until,entity_key}'::text[] THEN
        RETURN NEW;
    END IF;
    IF NEW.sequence <= OLD.sequence THEN
        RAISE EXCEPTION 'Writer contact must advance' USING ERRCODE = '23514';
    END IF;
    -- Anybody can name a device. Only the device itself knows its secret.
    IF (encode(sha256(convert_to(current_setting('care.writer_proof', true), 'UTF8')), 'hex')
        = OLD.proof_hash) IS NOT TRUE THEN
        RAISE EXCEPTION 'The report does not come from the writer' USING ERRCODE = 'DC094';
    END IF;
    IF EXISTS (
        SELECT FROM public.sync_device d
        WHERE (d.operator_id, d.device_id) = (OLD.operator_id, OLD.device_id)
          AND d.revoked_at IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'The writer was revoked' USING ERRCODE = 'DC095';
    END IF;
    NEW.last_seen_at := seen;
    -- Only the contact before proves when this was written, however late it arrives.
    -- Without it the lease stays as it was.
    NEW.lease_until := CASE
        WHEN NEW.pending > 0 THEN seen
        WHEN echo = OLD.last_seen_at THEN echo + interval '30 seconds'
        ELSE coalesce(OLD.lease_until, seen) END;
    RETURN NEW;
END
$$;

-- A report that is on its way waits for this, and then sees that the device stopped.
CREATE FUNCTION public.end_writer_lease() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    -- Also one without a lease, because its first report can be on its way.
    PERFORM 1 FROM public.writer_contact w
    WHERE (w.operator_id, w.device_id) = (NEW.operator_id, NEW.device_id)
    FOR UPDATE;
    UPDATE public.writer_contact w SET lease_until = NULL
    WHERE (w.operator_id, w.device_id) = (NEW.operator_id, NEW.device_id)
      AND w.lease_until IS NOT NULL;
    RETURN NULL;
END
$$;
REVOKE ALL ON FUNCTION public.end_writer_lease() FROM PUBLIC;
CREATE TRIGGER end_lease AFTER UPDATE OF revoked_at ON public.sync_device
    FOR EACH ROW WHEN (NEW.revoked_at IS NOT NULL)
    EXECUTE FUNCTION public.end_writer_lease();

CREATE OR REPLACE FUNCTION public.judge_reading() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    meter public.asset_meter;
    earlier numeric;
    later numeric;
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
    -- A meter without a loop has only itself to take turns on.
    PERFORM pg_advisory_xact_lock(hashtextextended(concat_ws(':', 'meter',
        NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'), NEW.meter_id), 0));
    NEW.received_at := clock_timestamp();
    NEW.acting_for := public.acting_for();
    NEW.known_holds := string_to_array(
        nullif(current_setting('care.known_holds', true), ''), ',')::uuid[];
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
        -- They can arrive in the other order. The one that comes last then shows it.
        SELECT r.value INTO later FROM public.asset_reading r
        WHERE (r.operator_id, r.site_id, r.meter_id)
              = (NEW.operator_id, NEW.site_id, NEW.meter_id)
          AND r.entity_id IS NOT DISTINCT FROM NEW.entity_id
          AND r.review IS NULL AND r.captured_at > NEW.captured_at
        ORDER BY r.captured_at, r.received_at LIMIT 1;
        IF NEW.value < earlier OR NEW.value > later THEN
            NEW.review := 'counter_reset';
        END IF;
    END IF;
    RETURN NEW;
END
$$;

-- The same function as before, with four more conditions.
CREATE OR REPLACE FUNCTION public.release_loop(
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
    last_hold uuid;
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
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, proof)
          AND p.expires_at > moment
    ) THEN
        RAISE EXCEPTION 'The second factor is too old' USING ERRCODE = 'DC016';
    END IF;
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
    -- Closed ones too: a reading from before a hold never speaks for the water after it.
    SELECT h.opened_at, h.id INTO held_since, last_hold FROM public.loop_hold h
    WHERE (h.operator_id, h.site_id, h.entity_key, h.loop_id) = (op, place, ekey, target)
    ORDER BY h.opened_at DESC, h.id DESC LIMIT 1;
    IF EXISTS (
        SELECT FROM public.asset_reading r
        WHERE (r.operator_id, r.site_id, r.entity_key) = (op, place, ekey)
          AND r.id = ANY (evidence)
          AND (r.actor_id IN (me, behind) OR r.acting_for IN (me, behind)
               -- A reading can arrive after the cover under which it was taken.
               OR EXISTS (
                   SELECT FROM public.assignment a
                   JOIN public.assignment original
                     ON (original.operator_id, original.id)
                        = (a.operator_id, a.delegated_from)
                   WHERE a.operator_id = op AND a.principal_id = r.actor_id
                     AND a.site_id = place
                     AND a.entity_id IS NOT DISTINCT FROM r.entity_id
                     -- The clock of a device can be wrong, see `covered_since`.
                     AND a.starts_at <= r.received_at
                     AND least(a.expires_at, a.revoked_at)
                         > least(r.captured_at, r.received_at) - interval '30 days'
                     AND original.principal_id IN (me, behind)))
    ) OR EXISTS (
        SELECT FROM public.loop_hold h
        WHERE (h.operator_id, h.site_id, h.entity_key, h.loop_id) = (op, place, ekey, target)
          AND h.release_event_id IS NULL
          AND (h.actor_id IN (me, behind) OR h.acting_for IN (me, behind)
               OR h.recorded_by IN (me, behind)
               OR h.recorded_for && ARRAY[me, behind])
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
      -- A device can send it long after, and its clock can be ahead. So it only counts
      -- if the device knew of the last hold when it was entered.
      AND (held_since IS NULL OR r.received_at > held_since
           AND r.captured_at > held_since
           AND last_hold = ANY (r.known_holds))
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
