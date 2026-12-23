-- A request to correct one counted difference, or to reverse a posted correction.
-- Each revision gets at most one decision. A returned one is asked again as the next.
CREATE TABLE public.adjustment (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    case_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    lot_id uuid NOT NULL,
    -- Copied from the case or the reversed adjustment. Nobody can choose it.
    delta numeric(20, 6) NOT NULL CHECK (delta <> 0),
    cause text NOT NULL CHECK (cause ~ '^[a-z][a-z0-9_]{0,63}$'),
    evidence_ref text NOT NULL CHECK (evidence_ref ~ '^[A-Za-z0-9][A-Za-z0-9/_.:-]{0,199}$'),
    reverses_id uuid,
    state text NOT NULL DEFAULT 'open'
        CHECK (state IN ('open', 'returned', 'rejected', 'posted')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, case_id, revision),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, case_id) REFERENCES public.variance_case,
    FOREIGN KEY (operator_id, site_id, entity_key, lot_id) REFERENCES public.stock_lot,
    FOREIGN KEY (operator_id, site_id, entity_key, reverses_id) REFERENCES public.adjustment
);
CREATE UNIQUE INDEX adjustment_open ON public.adjustment
    (operator_id, site_id, entity_key, case_id) WHERE state = 'open';
CREATE UNIQUE INDEX adjustment_reversed_once ON public.adjustment
    (operator_id, site_id, entity_key, reverses_id) WHERE state = 'posted';

CREATE TABLE public.adjustment_decision (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    adjustment_id uuid NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('approve', 'return', 'reject')),
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    proof_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    acting_for uuid,
    PRIMARY KEY (operator_id, site_id, entity_key, id),
    UNIQUE (operator_id, site_id, entity_key, adjustment_id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, acting_for) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, adjustment_id) REFERENCES public.adjustment
);

-- Which movement an adjustment made, and which one it takes back.
CREATE TABLE public.movement_link (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    movement_id uuid NOT NULL,
    adjustment_id uuid NOT NULL,
    reverses_movement_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, site_id, entity_key, movement_id),
    UNIQUE (operator_id, site_id, entity_key, adjustment_id),
    UNIQUE (operator_id, site_id, entity_key, reverses_movement_id),
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id, entity_key, movement_id) REFERENCES public.stock_movement,
    FOREIGN KEY (operator_id, site_id, entity_key, reverses_movement_id)
        REFERENCES public.stock_movement,
    FOREIGN KEY (operator_id, site_id, entity_key, adjustment_id) REFERENCES public.adjustment
);

-- Whether the difference of a case is still the one to correct. The caller has
-- locked the lot.
CREATE FUNCTION public.require_current_case(
    operator uuid, site uuid, entity text, target uuid, reversal boolean
) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE counted record;
BEGIN
    SELECT l.id, l.lot_id, l.snapshot_id, l.created_at, s.cutoff INTO STRICT counted
    FROM public.variance_case v
    JOIN public.count_line l
      ON (l.operator_id, l.site_id, l.entity_key, l.id)
         = (v.operator_id, v.site_id, v.entity_key, v.line_id)
    JOIN public.count_snapshot s
      ON (s.operator_id, s.site_id, s.entity_key, s.id)
         = (l.operator_id, l.site_id, l.entity_key, l.snapshot_id)
    WHERE (v.operator_id, v.site_id, v.entity_key, v.id) = (operator, site, entity, target);
    IF EXISTS (
        SELECT FROM public.count_line c
        WHERE (c.operator_id, c.site_id, c.entity_key, c.lot_id)
              = (operator, site, entity, counted.lot_id)
          AND (c.created_at, c.id) > (counted.created_at, counted.id)
    ) OR NOT reversal AND 0 <> (
        -- A correction that this count did not know. Its reversal cancels it out.
        SELECT coalesce(sum(m.qty_signed), 0) FROM public.stock_movement m
        WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
              = (operator, site, entity, counted.lot_id)
          AND m.kind = 'adjustment' AND NOT EXISTS (
              SELECT FROM public.snapshot_movement k
              WHERE (k.operator_id, k.site_id, k.entity_key, k.snapshot_id, k.movement_id)
                    = (operator, site, entity, counted.snapshot_id, m.id))
    ) THEN
        RAISE EXCEPTION 'A newer count or correction exists' USING ERRCODE = 'DC043';
    ELSIF NOT reversal AND EXISTS (
        SELECT FROM public.stock_movement m
        LEFT JOIN public.observation o
          ON (o.operator_id, o.event_id) = (m.operator_id, m.event_id)
        WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
              = (operator, site, entity, counted.lot_id)
          AND m.kind <> 'adjustment'
          AND coalesce(o.occurred_at, m.created_at) <= counted.cutoff AND NOT EXISTS (
              SELECT FROM public.snapshot_movement k
              WHERE (k.operator_id, k.site_id, k.entity_key, k.snapshot_id, k.movement_id)
                    = (operator, site, entity, counted.snapshot_id, m.id))
    ) THEN
        RAISE EXCEPTION 'A late movement may explain the difference' USING ERRCODE = 'DC044';
    END IF;
END
$$;

CREATE FUNCTION public.check_adjustment() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    original public.adjustment;
    is_open boolean;
BEGIN
    IF NEW.reverses_id IS NOT NULL THEN
        SELECT a.* INTO original FROM public.adjustment a
        WHERE (a.operator_id, a.site_id, a.entity_key, a.id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.reverses_id);
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Unknown adjustment' USING ERRCODE = 'DC040';
        END IF;
        NEW.case_id := original.case_id;
    END IF;
    SELECT l.lot_id, v.delta INTO NEW.lot_id, NEW.delta
    FROM public.variance_case v
    JOIN public.count_line l
      ON (l.operator_id, l.site_id, l.entity_key, l.id)
         = (v.operator_id, v.site_id, v.entity_key, v.line_id)
    WHERE (v.operator_id, v.site_id, v.entity_key, v.id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.case_id);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown case' USING ERRCODE = 'DC040';
    END IF;
    PERFORM public.lock_stock_lot(NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id);
    -- New statements, so they see everything that this waited for.
    IF EXISTS (
        SELECT FROM public.adjustment a
        WHERE (a.operator_id, a.site_id, a.entity_key, a.case_id, a.state)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.case_id, 'open')
    ) THEN
        RAISE EXCEPTION 'A request is already open' USING ERRCODE = 'DC045';
    END IF;
    SELECT v.state = 'open' INTO is_open FROM public.variance_case v
    WHERE (v.operator_id, v.site_id, v.entity_key, v.id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.case_id);
    IF NEW.reverses_id IS NULL THEN
        IF NOT is_open THEN
            RAISE EXCEPTION 'The case is already corrected' USING ERRCODE = 'DC045';
        END IF;
    ELSE
        IF original.state <> 'posted' OR original.reverses_id IS NOT NULL OR EXISTS (
            SELECT FROM public.adjustment a
            WHERE (a.operator_id, a.site_id, a.entity_key, a.reverses_id, a.state)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.reverses_id, 'posted')
        ) THEN
            RAISE EXCEPTION 'This cannot be reversed' USING ERRCODE = 'DC046';
        END IF;
        NEW.delta := -original.delta;
    END IF;
    PERFORM public.require_current_case(NEW.operator_id, NEW.site_id, scope_key,
        NEW.case_id, NEW.reverses_id IS NOT NULL);
    NEW.state := 'open';
    SELECT coalesce(max(a.revision), 0) + 1 INTO NEW.revision FROM public.adjustment a
    WHERE (a.operator_id, a.site_id, a.entity_key, a.case_id)
          = (NEW.operator_id, NEW.site_id, scope_key, NEW.case_id);
    RETURN NEW;
END
$$;
CREATE TRIGGER adjustment_source BEFORE INSERT ON public.adjustment
    FOR EACH ROW EXECUTE FUNCTION public.check_adjustment();

CREATE FUNCTION public.check_adjustment_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE changing text[] := '{state,entity_key}';
BEGIN
    IF OLD.state <> 'open' OR NEW.state = 'open'
        OR to_jsonb(NEW) - changing <> to_jsonb(OLD) - changing THEN
        RAISE EXCEPTION 'An adjustment is decided once' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER adjustment_change BEFORE UPDATE ON public.adjustment
    FOR EACH ROW EXECUTE FUNCTION public.check_adjustment_change();
CREATE TRIGGER adjustment_kept BEFORE DELETE OR TRUNCATE ON public.adjustment
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER decision_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON public.adjustment_decision
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER link_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.movement_link
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

-- A case closes with a posted correction and opens again with its reversal.
DO $$
DECLARE rule record;
BEGIN
    FOR rule IN SELECT conname FROM pg_constraint
        WHERE conrelid = 'public.variance_case'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%state%'
    LOOP
        EXECUTE format('ALTER TABLE public.variance_case DROP CONSTRAINT %I', rule.conname);
    END LOOP;
END
$$;
-- NOT VALID leaves the rows from before as they are. Only the owner could give an open
-- case a cause then. Every new or changed row has to follow the rule.
ALTER TABLE public.variance_case ADD CONSTRAINT case_state CHECK (
    state IN ('open', 'closed') AND (state = 'closed') = (confirmed_cause IS NOT NULL))
    NOT VALID;
CREATE FUNCTION public.check_case_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE changing text[] := '{state,confirmed_cause,entity_key}';
BEGIN
    IF NEW.state = OLD.state
        OR to_jsonb(NEW) - changing <> to_jsonb(OLD) - changing THEN
        RAISE EXCEPTION 'A case changes only with a decision' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
DROP TRIGGER variance_case_immutable ON public.variance_case;
CREATE TRIGGER variance_case_kept BEFORE DELETE OR TRUNCATE ON public.variance_case
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER case_change BEFORE UPDATE ON public.variance_case
    FOR EACH ROW EXECUTE FUNCTION public.check_case_change();

ALTER TABLE public.stock_movement DROP CONSTRAINT movement_kind,
    DROP CONSTRAINT movement_shape,
    ADD CONSTRAINT movement_kind CHECK (kind IN ('receipt', 'issue', 'use', 'waste',
        'transfer_out', 'transfer_in', 'adjustment')),
    ADD CONSTRAINT movement_shape CHECK (CASE
        WHEN kind = 'receipt'
            THEN qty_signed > 0 AND event_id IS NULL AND session_id IS NULL
        WHEN kind = 'transfer_in'
            THEN qty_signed > 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind = 'transfer_out'
            THEN qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind = 'adjustment'
            THEN qty_signed <> 0 AND event_id IS NOT NULL AND session_id IS NULL
        ELSE qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NOT NULL END);
CREATE UNIQUE INDEX movement_adjustment_once ON public.stock_movement
    (operator_id, site_id, entity_key, source_ref) WHERE kind = 'adjustment';

CREATE FUNCTION public.check_adjustment_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.adjustment a
        JOIN public.adjustment_decision d
          ON (d.operator_id, d.site_id, d.entity_key, d.adjustment_id)
             = (a.operator_id, a.site_id, a.entity_key, a.id)
        WHERE (a.operator_id, a.site_id, a.entity_key, a.id, a.lot_id, a.delta, a.state)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.source_ref, NEW.lot_id, NEW.qty_signed, 'posted')
          AND (d.verdict, d.id) = ('approve', NEW.event_id)
    ) THEN
        RAISE EXCEPTION 'Movement does not match a decision' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
DROP TRIGGER movement_source ON public.stock_movement;
CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
    FOR EACH ROW WHEN (NEW.kind NOT IN ('transfer_out', 'transfer_in', 'adjustment'))
    EXECUTE FUNCTION public.check_stock_movement();
CREATE TRIGGER movement_adjustment BEFORE INSERT ON public.stock_movement
    FOR EACH ROW WHEN (NEW.kind = 'adjustment')
    EXECUTE FUNCTION public.check_adjustment_movement();

-- Whether a person is the caller, or either could act for the other at that moment.
CREATE FUNCTION public.same_hand(person uuid, moment timestamptz) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT person IN (me.id, me.behind) OR EXISTS (
        SELECT FROM public.assignment a
        JOIN public.assignment original
          ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND (a.principal_id = person AND original.principal_id IN (me.id, me.behind)
               OR original.principal_id = person AND a.principal_id IN (me.id, me.behind))
          AND a.starts_at <= moment AND moment < a.expires_at
          AND (a.revoked_at IS NULL OR moment < a.revoked_at)
    )
    FROM (SELECT nullif(current_setting('care.principal_id', true), '')::uuid AS id,
                 public.acting_for() AS behind) me
$$;
REVOKE ALL ON FUNCTION public.same_hand(uuid, timestamptz) FROM PUBLIC;

-- The only way to decide. Runs as the owner, because the service may not change
-- requests, cases or decisions itself.
CREATE FUNCTION public.decide_adjustment(
    command uuid, target uuid, verdict text, proof uuid, why text
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    op uuid := nullif(current_setting('care.operator_id', true), '')::uuid;
    place uuid := nullif(current_setting('care.site_id', true), '')::uuid;
    ekey text := current_setting('care.entity_id', true);
    entity uuid := nullif(current_setting('care.entity_id', true), 'site')::uuid;
    me uuid := nullif(current_setting('care.principal_id', true), '')::uuid;
    asked public.adjustment;
    counted record;
    movement uuid := gen_random_uuid();
BEGIN
    IF NOT public.scope_active() OR NOT EXISTS (
        SELECT FROM public.assignment a
        WHERE a.operator_id = op AND a.principal_id = me AND a.relation = 'checker'
          AND a.id::text = current_setting('care.assignment_id', true)
    ) THEN
        RAISE EXCEPTION 'Not allowed to decide' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, proof)
          AND p.actor_id = me AND p.consumed_event = command
          AND p.assignment_id::text = current_setting('care.assignment_id', true)
          AND p.action = 'stock.adjustment.decide' AND p.object_ref = 'adjustment/' || target
    ) THEN
        RAISE EXCEPTION 'A fresh second factor is required' USING ERRCODE = 'DC016';
    END IF;
    SELECT a.* INTO asked FROM public.adjustment a
    WHERE (a.operator_id, a.site_id, a.entity_key, a.id) = (op, place, ekey, target);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown adjustment' USING ERRCODE = 'DC040';
    END IF;
    PERFORM public.lock_stock_lot(op, place, ekey, asked.lot_id);
    SELECT a.* INTO asked FROM public.adjustment a
    WHERE (a.operator_id, a.site_id, a.entity_key, a.id) = (op, place, ekey, target)
    FOR UPDATE;
    IF asked.state <> 'open' THEN
        RAISE EXCEPTION 'Already decided' USING ERRCODE = 'DC041';
    END IF;
    -- The movement counts from the time of this event, so it must be the present.
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = op AND o.event_id = command
          AND abs(extract(epoch FROM o.occurred_at - clock_timestamp())) <= 300
    ) THEN
        RAISE EXCEPTION 'A decision is made now' USING ERRCODE = 'DC047';
    END IF;
    SELECT l.actor_id, l.created_at INTO STRICT counted
    FROM public.variance_case v
    JOIN public.count_line l
      ON (l.operator_id, l.site_id, l.entity_key, l.id)
         = (v.operator_id, v.site_id, v.entity_key, v.line_id)
    WHERE (v.operator_id, v.site_id, v.entity_key, v.id) = (op, place, ekey, asked.case_id);
    IF public.same_hand(asked.actor_id, asked.created_at)
        OR public.same_hand(counted.actor_id, counted.created_at) THEN
        RAISE EXCEPTION 'Somebody else has to decide' USING ERRCODE = 'DC042';
    END IF;
    IF verdict = 'approve' THEN
        PERFORM public.require_current_case(op, place, ekey, asked.case_id,
            asked.reverses_id IS NOT NULL);
    END IF;
    INSERT INTO public.adjustment_decision (operator_id, site_id, entity_id, id,
        adjustment_id, verdict, reason, proof_id, actor_id, acting_for)
    VALUES (op, place, entity, command, target, verdict, why, proof, me, public.acting_for());
    UPDATE public.adjustment a SET state = CASE verdict WHEN 'approve' THEN 'posted'
        WHEN 'return' THEN 'returned' ELSE 'rejected' END
    WHERE (a.operator_id, a.site_id, a.entity_key, a.id) = (op, place, ekey, target);
    IF verdict <> 'approve' THEN
        RETURN;
    END IF;
    INSERT INTO public.stock_movement (operator_id, site_id, entity_id, id, event_id, line,
        kind, lot_id, qty_signed, source_ref, actor_id)
    VALUES (op, place, entity, movement, command, 1, 'adjustment', asked.lot_id,
        asked.delta, target, me);
    INSERT INTO public.movement_link (operator_id, site_id, entity_id, movement_id,
        adjustment_id, reverses_movement_id, actor_id)
    VALUES (op, place, entity, movement, target, (
        SELECT k.movement_id FROM public.movement_link k
        WHERE (k.operator_id, k.site_id, k.entity_key, k.adjustment_id)
              = (op, place, ekey, asked.reverses_id)), me);
    UPDATE public.variance_case v
    SET state = CASE WHEN asked.reverses_id IS NULL THEN 'closed' ELSE 'open' END,
        confirmed_cause = CASE WHEN asked.reverses_id IS NULL THEN asked.cause END
    WHERE (v.operator_id, v.site_id, v.entity_key, v.id) = (op, place, ekey, asked.case_id);
END
$$;
REVOKE ALL ON FUNCTION public.decide_adjustment(uuid, uuid, text, uuid, text) FROM PUBLIC;
