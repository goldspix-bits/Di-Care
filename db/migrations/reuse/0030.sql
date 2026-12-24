-- A dialyzer is used once, unless the medical director approved reuse for its item and
-- its last cleaning passed the test. Anybody in the care team can discard one.

-- UNTESTED: used, and not yet released for the next use.
ALTER TABLE public.serial_unit DROP CONSTRAINT serial_state,
    ADD CONSTRAINT serial_state CHECK (state IN
        ('AVAILABLE', 'EXHAUSTED', 'DISCARDED', 'HELD', 'UNTESTED'));
CREATE TABLE public.reuse_policy (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    -- Null for the dialyzers that patients own.
    item_id uuid,
    max_uses integer NOT NULL CHECK (max_uses BETWEEN 2 AND 50),
    -- The least fibre volume, in percent of the first one, that may be used again.
    min_volume_pct integer NOT NULL CHECK (min_volume_pct BETWEEN 80 AND 100),
    -- Where the manufacturer's and the contract's permission are filed.
    evidence_ref text NOT NULL CHECK (evidence_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$'),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, item_id) REFERENCES public.stock_item
);

CREATE TABLE public.reuse_decision (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    policy_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('approve', 'reject', 'end')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    -- Ending reuse is always safe, so it needs no second factor.
    proof_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    CHECK ((verdict = 'end') = (proof_id IS NULL)),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, policy_id) REFERENCES public.reuse_policy
);
CREATE UNIQUE INDEX reuse_decided_once ON public.reuse_decision
    (operator_id, site_id, entity_key, policy_id, (verdict = 'end'));

-- The test after each cleaning. One for each use, and a failed one discards the unit.
CREATE TABLE public.reuse_release (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    serial_id uuid NOT NULL,
    after_use integer NOT NULL CHECK (after_use > 0),
    volume_pct integer NOT NULL CHECK (volume_pct BETWEEN 0 AND 100),
    leak_passed boolean NOT NULL,
    disinfectant_clear boolean NOT NULL,
    label_readable boolean NOT NULL,
    passed boolean NOT NULL,
    evidence_ref text NOT NULL CHECK (evidence_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, serial_id, after_use),
    CHECK (NOT passed OR (leak_passed AND disinfectant_clear AND label_readable)),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, serial_id) REFERENCES public.serial_unit
);

CREATE TABLE public.serial_discard (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    serial_id uuid NOT NULL,
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, serial_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, serial_id) REFERENCES public.serial_unit
);

CREATE TRIGGER reuse_policy_kept BEFORE UPDATE OR DELETE OR TRUNCATE ON public.reuse_policy
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER reuse_decision_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.reuse_decision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER reuse_release_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.reuse_release
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER serial_discard_kept BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.serial_discard
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- The policy for an item at a moment: the last one approved, unless it has ended.
-- An ended policy never brings an older one back.
CREATE FUNCTION public.reuse_policy_at(item uuid, moment timestamptz)
RETURNS TABLE (policy_id uuid, max_uses integer, min_volume_pct integer)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT f.id, f.max_uses, f.min_volume_pct FROM (
        SELECT p.id, p.max_uses, p.min_volume_pct, e.created_at AS ended_at
        FROM public.reuse_policy p
        JOIN public.reuse_decision d
          ON (d.operator_id, d.site_id, d.entity_key, d.policy_id)
             = (p.operator_id, p.site_id, p.entity_key, p.id) AND d.verdict = 'approve'
        LEFT JOIN public.reuse_decision e
          ON (e.operator_id, e.site_id, e.entity_key, e.policy_id)
             = (p.operator_id, p.site_id, p.entity_key, p.id) AND e.verdict = 'end'
        WHERE public.scope_active()
          AND p.operator_id::text = current_setting('care.operator_id', true)
          AND p.site_id::text = current_setting('care.site_id', true)
          AND p.entity_key = current_setting('care.entity_id', true)
          AND p.item_id IS NOT DISTINCT FROM item AND d.created_at <= moment
        ORDER BY d.created_at DESC LIMIT 1
    ) f WHERE f.ended_at IS NULL OR moment < f.ended_at
$$;

-- Why a unit may not be used again at a moment. Null for a first use, or if it may.
CREATE FUNCTION public.reuse_block(unit uuid, moment timestamptz) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT CASE
        WHEN n.uses = 0 THEN NULL
        WHEN n.uses >= coalesce(p.max_uses, 1) THEN 'reuse_not_approved'
        WHEN NOT EXISTS (
            SELECT FROM public.reuse_release r
            JOIN public.observation o
              ON (o.operator_id, o.event_id) = (r.operator_id, r.id)
            WHERE (r.operator_id, r.site_id, r.entity_key, r.serial_id, r.after_use)
                  = (s.operator_id, s.site_id, s.entity_key, s.id, n.uses)
              AND r.passed AND r.volume_pct >= p.min_volume_pct
              AND o.occurred_at <= moment) THEN 'release_missing'
    END
    FROM public.serial_unit s
    LEFT JOIN public.stock_lot l
      ON (l.operator_id, l.site_id, l.entity_key, l.id)
         = (s.operator_id, s.site_id, s.entity_key, s.lot_id)
    CROSS JOIN LATERAL (
        SELECT count(*) AS uses FROM public.serial_use u
        WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
              = (s.operator_id, s.site_id, s.entity_key, s.id)
    ) n
    LEFT JOIN LATERAL public.reuse_policy_at(l.item_id, moment) p ON true
    WHERE public.scope_active()
      AND s.operator_id::text = current_setting('care.operator_id', true)
      AND s.site_id::text = current_setting('care.site_id', true)
      AND s.entity_key = current_setting('care.entity_id', true) AND s.id = unit
$$;

-- Runs with the lock that the use holds on its unit.
CREATE FUNCTION public.check_reuse() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF public.reuse_block(NEW.serial_id, (
        SELECT o.occurred_at FROM public.observation o
        WHERE (o.operator_id, o.event_id) = (NEW.operator_id, NEW.event_id)
    )) IS NOT NULL THEN
        RAISE EXCEPTION 'This dialyzer is not released for reuse' USING ERRCODE = 'DC104';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER serial_use_released BEFORE INSERT ON public.serial_use
    FOR EACH ROW WHEN (NEW.use_no > 1) EXECUTE FUNCTION public.check_reuse();

-- A unit takes the limit that is approved when it gets its label.
CREATE FUNCTION public.set_use_limit() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    NEW.max_uses := coalesce((
        SELECT p.max_uses FROM public.reuse_policy_at((
            SELECT l.item_id FROM public.stock_lot l
            WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
                  = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                     NEW.lot_id)), clock_timestamp()) p), NEW.max_uses);
    RETURN NEW;
END
$$;
CREATE TRIGGER use_limit BEFORE INSERT ON public.serial_unit
    FOR EACH ROW EXECUTE FUNCTION public.set_use_limit();

CREATE FUNCTION public.check_reuse_release() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    unit public.serial_unit;
    uses integer;
    running boolean;
    least integer;
BEGIN
    SELECT s.* INTO STRICT unit FROM public.serial_unit s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
             NEW.serial_id)
    FOR UPDATE;
    SELECT count(*), coalesce(bool_or(c.state = 'started'), false) INTO uses, running
    FROM public.serial_use u
    JOIN public.care_session c
      ON (c.operator_id, c.site_id, c.entity_key, c.id)
         = (u.operator_id, u.site_id, u.entity_key, u.session_id)
    WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
          = (unit.operator_id, unit.site_id, unit.entity_key, unit.id);
    SELECT p.min_volume_pct INTO least FROM public.reuse_policy_at(
        (SELECT l.item_id FROM public.stock_lot l
         WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
               = (unit.operator_id, unit.site_id, unit.entity_key, unit.lot_id)),
        clock_timestamp()) p;
    IF least IS NULL OR unit.max_uses <= uses THEN
        RAISE EXCEPTION 'Reuse is not approved' USING ERRCODE = 'DC100';
    ELSIF unit.state <> 'UNTESTED' OR running THEN
        RAISE EXCEPTION 'The unit is not waiting for its test' USING ERRCODE = 'DC101';
    END IF;
    -- The person records what was seen. The policy decides what that means.
    NEW.after_use := uses;
    NEW.passed := NEW.leak_passed AND NEW.disinfectant_clear AND NEW.label_readable
        AND NEW.volume_pct >= least;
    RETURN NEW;
END
$$;
CREATE TRIGGER reuse_release_rules BEFORE INSERT ON public.reuse_release
    FOR EACH ROW EXECUTE FUNCTION public.check_reuse_release();

-- A used unit waits for its test. Any unit can be discarded, also one that is held or
-- used up, and nothing follows that.
CREATE OR REPLACE FUNCTION public.check_serial_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Serial change is not allowed' USING ERRCODE = '55000';
    END IF;
    IF OLD.state = 'AVAILABLE' AND NEW.state = 'AVAILABLE' THEN
        NEW.state := 'UNTESTED';
    END IF;
    IF NEW.version <> OLD.version + 1
       OR NOT (CASE
           WHEN OLD.state = 'AVAILABLE' THEN true
           WHEN NEW.state = 'HELD' THEN OLD.state IN ('EXHAUSTED', 'UNTESTED')
           WHEN NEW.state = 'DISCARDED' THEN OLD.state <> 'DISCARDED' AND EXISTS (
               SELECT FROM public.serial_discard d
               WHERE (d.operator_id, d.site_id, d.entity_key, d.serial_id)
                     = (OLD.operator_id, OLD.site_id, OLD.entity_key, OLD.id))
           WHEN NEW.state = 'AVAILABLE' THEN OLD.state = 'UNTESTED' AND EXISTS (
               SELECT FROM public.reuse_release r
               WHERE (r.operator_id, r.site_id, r.entity_key, r.serial_id)
                     = (OLD.operator_id, OLD.site_id, OLD.entity_key, OLD.id)
                 AND r.passed AND r.after_use = (
                     SELECT count(*) FROM public.serial_use u
                     WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                           = (OLD.operator_id, OLD.site_id, OLD.entity_key, OLD.id)))
           ELSE false END)
       OR (to_jsonb(OLD) - ARRAY['state', 'version', 'entity_key', 'normalized_serial'])
          IS DISTINCT FROM
          (to_jsonb(NEW) - ARRAY['state', 'version', 'entity_key', 'normalized_serial'])
    THEN
        RAISE EXCEPTION 'Serial change is not allowed' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;

-- A discard ends the unit in the same transaction. One that never left the stock does
-- so now, with a movement of its own.
ALTER TABLE public.stock_movement DROP CONSTRAINT movement_kind,
    DROP CONSTRAINT movement_shape, DROP CONSTRAINT movement_serial,
    ADD CONSTRAINT movement_kind CHECK (kind IN ('receipt', 'issue', 'use', 'waste',
        'transfer_out', 'transfer_in', 'adjustment', 'discard')),
    ADD CONSTRAINT movement_shape CHECK (CASE
        WHEN kind = 'receipt'
            THEN qty_signed > 0 AND event_id IS NULL AND session_id IS NULL
        WHEN kind = 'transfer_in'
            THEN qty_signed > 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind = 'transfer_out'
            THEN qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind = 'adjustment'
            THEN qty_signed <> 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind = 'discard'
            THEN qty_signed = -1 AND event_id IS NOT NULL AND session_id IS NULL
        ELSE qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NOT NULL END),
    ADD CONSTRAINT movement_serial CHECK (CASE
        WHEN kind IN ('issue', 'discard') THEN serial_id IS NOT NULL
        WHEN kind = 'waste' THEN true ELSE serial_id IS NULL END);

CREATE FUNCTION public.check_discard_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.serial_discard d
        JOIN public.serial_unit s ON (s.operator_id, s.site_id, s.entity_key, s.id)
             = (d.operator_id, d.site_id, d.entity_key, d.serial_id)
        WHERE (d.operator_id, d.site_id, d.entity_key, d.id, d.serial_id, s.lot_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.event_id, NEW.serial_id, NEW.lot_id)
          AND NOT EXISTS (SELECT FROM public.serial_use u
              WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                    = (s.operator_id, s.site_id, s.entity_key, s.id))
    ) THEN
        RAISE EXCEPTION 'Movement does not match a discard' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
DROP TRIGGER movement_source ON public.stock_movement;
CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
    FOR EACH ROW WHEN (NEW.kind NOT IN ('transfer_out', 'transfer_in', 'adjustment',
        'discard'))
    EXECUTE FUNCTION public.check_stock_movement();
CREATE TRIGGER movement_discard BEFORE INSERT ON public.stock_movement
    FOR EACH ROW WHEN (NEW.kind = 'discard')
    EXECUTE FUNCTION public.check_discard_movement();

CREATE FUNCTION public.apply_discard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    unit public.serial_unit;
    source uuid;
BEGIN
    SELECT s.lot_id INTO source FROM public.serial_unit s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id)
      AND NOT EXISTS (
          SELECT FROM public.serial_use u
          WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
                = (s.operator_id, s.site_id, s.entity_key, s.id));
    -- Every command takes the lot first and the unit second.
    IF source IS NOT NULL THEN
        PERFORM public.lock_stock_lot(NEW.operator_id, NEW.site_id, NEW.entity_key, source);
    END IF;
    SELECT s.* INTO STRICT unit FROM public.serial_unit s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id)
    FOR UPDATE;
    IF unit.state = 'DISCARDED' THEN
        RAISE EXCEPTION 'Discarded before' USING ERRCODE = 'DC103';
    END IF;
    UPDATE public.serial_unit s SET state = 'DISCARDED', version = s.version + 1
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id);
    -- Ask again under the lock, because it may have been used meanwhile.
    IF source IS NOT NULL AND NOT EXISTS (
        SELECT FROM public.serial_use u
        WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id)) THEN
        INSERT INTO public.stock_movement (operator_id, site_id, entity_id, event_id, line,
            kind, lot_id, qty_signed, source_ref, serial_id, actor_id)
        VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.id, 1, 'discard',
            source, -1, NEW.id, NEW.serial_id, NEW.actor_id);
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER discard_applied AFTER INSERT ON public.serial_discard
    FOR EACH ROW EXECUTE FUNCTION public.apply_discard();

-- The test decides at once: ready for one more use, or discarded.
CREATE FUNCTION public.apply_release() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.passed THEN
        UPDATE public.serial_unit s SET state = 'AVAILABLE', version = s.version + 1
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id);
    ELSE
        INSERT INTO public.serial_discard (operator_id, site_id, entity_id, id, serial_id,
            reason, actor_id)
        VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.id, NEW.serial_id,
            'failed_release_test', NEW.actor_id);
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER release_applied AFTER INSERT ON public.reuse_release
    FOR EACH ROW EXECUTE FUNCTION public.apply_release();

-- The only way to approve, reject or end reuse.
CREATE FUNCTION public.decide_reuse(
    command uuid, target uuid, verdict text, proof uuid, why text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    ekey text := current_setting('care.entity_id', true);
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    asked public.reuse_policy;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(
        concat_ws('/', 'reuse', op, place, ekey), 0));
    IF NOT public.scope_active() OR NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id = op AND a.principal_id = me AND a.relation = 'medical'
          AND a.id::text = current_setting('care.assignment_id', true)
    ) THEN
        RAISE EXCEPTION 'Not allowed to decide on reuse' USING ERRCODE = '42501';
    END IF;
    SELECT p.* INTO asked FROM public.reuse_policy p
    WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, target);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown policy' USING ERRCODE = 'DC080';
    END IF;
    IF verdict = 'end' THEN
        IF NOT EXISTS (
            SELECT FROM public.reuse_decision d
            WHERE (d.operator_id, d.site_id, d.entity_key, d.policy_id, d.verdict)
                  = (op, place, ekey, target, 'approve')
        ) OR EXISTS (
            SELECT FROM public.reuse_decision d
            WHERE (d.operator_id, d.site_id, d.entity_key, d.policy_id, d.verdict)
                  = (op, place, ekey, target, 'end')) THEN
            RAISE EXCEPTION 'Not in force' USING ERRCODE = 'DC081';
        END IF;
    ELSE
        IF NOT EXISTS (
            SELECT FROM public.step_up_proof p
            WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, proof)
              AND p.actor_id = me AND p.consumed_event = command
              AND p.assignment_id::text = current_setting('care.assignment_id', true)
              AND p.action = 'reuse.decide' AND p.object_ref = 'reuse/' || target
        ) THEN
            RAISE EXCEPTION 'A fresh second factor is required' USING ERRCODE = 'DC016';
        END IF;
        IF EXISTS (
            SELECT FROM public.reuse_decision d
            WHERE (d.operator_id, d.site_id, d.entity_key, d.policy_id)
                  = (op, place, ekey, target)) THEN
            RAISE EXCEPTION 'Already decided' USING ERRCODE = 'DC081';
        END IF;
        IF public.same_hand(asked.actor_id, asked.created_at) THEN
            RAISE EXCEPTION 'Somebody else has to decide' USING ERRCODE = 'DC082';
        END IF;
    END IF;
    INSERT INTO public.reuse_decision (operator_id, site_id, entity_id, id, policy_id,
        verdict, reason, proof_id, actor_id)
    VALUES (op, place, asked.entity_id, command, target, verdict, why, proof, me);
END
$$;
REVOKE ALL ON FUNCTION public.decide_reuse(uuid, uuid, text, uuid, text) FROM PUBLIC;

-- A unit that waits for its test can be held as well.
CREATE OR REPLACE FUNCTION public.open_dispute() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    unit public.serial_unit;
    review uuid;
BEGIN
    SELECT * INTO STRICT unit FROM public.serial_unit s
    WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id)
    FOR UPDATE;
    -- A new statement, so a review committed while this waited is visible.
    SELECT d.id INTO review FROM public.dispute d
    WHERE (d.operator_id, d.site_id, d.entity_key, d.serial_id, d.expected_version, d.state)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id,
             NEW.expected_version, 'open');
    IF review IS NULL THEN
        review := NEW.event_id;
        INSERT INTO public.dispute (operator_id, site_id, entity_id, id, serial_id,
            expected_version, prior_state, actor_id)
        VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, review, NEW.serial_id,
            NEW.expected_version, unit.state, NEW.actor_id);
    END IF;
    -- A discarded unit is already out of use for good.
    IF unit.state IN ('AVAILABLE', 'EXHAUSTED', 'UNTESTED') THEN
        UPDATE public.serial_unit SET state = 'HELD', version = version + 1
        WHERE (operator_id, site_id, entity_key, id)
              = (NEW.operator_id, NEW.site_id, NEW.entity_key, NEW.serial_id);
    END IF;
    INSERT INTO public.dispute_member
        (operator_id, site_id, entity_id, dispute_id, claim_id, actor_id)
    SELECT NEW.operator_id, NEW.site_id, NEW.entity_id, review, c.event_id, NEW.actor_id
    FROM public.serial_claim c
    WHERE (c.operator_id, c.site_id, c.entity_key)
          = (NEW.operator_id, NEW.site_id, NEW.entity_key)
      AND (c.event_id = NEW.event_id OR c.decision = 'accepted' AND (
          -- The accepted use of the same version, or of the same session.
          (c.serial_id, c.expected_version) = (NEW.serial_id, NEW.expected_version)
          OR c.session_id = NEW.session_id))
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END
$$;

-- No earlier use has a test, so no used unit is ready. Its version stays.
ALTER TABLE public.serial_unit NO FORCE ROW LEVEL SECURITY;
ALTER TABLE public.serial_use NO FORCE ROW LEVEL SECURITY;
ALTER TABLE public.serial_unit DISABLE TRIGGER USER;
UPDATE public.serial_unit s SET state = 'UNTESTED'
WHERE s.state = 'AVAILABLE' AND EXISTS (
    SELECT FROM public.serial_use u
    WHERE (u.operator_id, u.site_id, u.entity_key, u.serial_id)
          = (s.operator_id, s.site_id, s.entity_key, s.id));
ALTER TABLE public.serial_unit ENABLE TRIGGER USER;
ALTER TABLE public.serial_use FORCE ROW LEVEL SECURITY;
ALTER TABLE public.serial_unit FORCE ROW LEVEL SECURITY;
