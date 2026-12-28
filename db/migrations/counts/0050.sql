-- Close the gaps that a review of counts, availability and corrections found.

-- A lot asks for its last count and its held labels each time that its stock is read.
CREATE INDEX count_line_lot ON public.count_line
    (operator_id, site_id, entity_key, lot_id);
CREATE INDEX serial_unit_held ON public.serial_unit
    (operator_id, site_id, entity_key, lot_id) WHERE state = 'HELD';

-- The newest count is the one that was counted last. A small shortage and a held
-- label are not usable.
-- Each row is looked up by its whole key, so it stays quick without statistics too.
-- The migration also makes `lot_stock` of it, which adds `absent`.
CREATE OR REPLACE VIEW public.lot_availability WITH (security_invoker = true) AS
SELECT s.operator_id, s.site_id, s.entity_key, s.lot_id, s.item_id, s.lot_code, s.expiry,
    s.on_hand, s.reserved, s.status,
    CASE s.status WHEN 'usable' THEN greatest(s.on_hand - s.reserved - s.absent, 0)
        WHEN 'unknown' THEN NULL ELSE 0 END AS usable
FROM (
    SELECT l.operator_id, l.site_id, l.entity_key, l.id AS lot_id, l.item_id, l.lot_code,
        l.expiry, m.on_hand, r.reserved,
        h.held + CASE
            -- Too little for a review, but still not there. What was moved before the
            -- count and recorded after it was in the lot, or gone, when they counted.
            WHEN last.id IS NOT NULL AND v.id IS NULL
                THEN greatest(last.expected + late.qty - last.observed, 0)
            ELSE 0 END AS absent,
        CASE
            WHEN l.expiry < (clock_timestamp() AT TIME ZONE t.timezone)::date THEN 'expired'
            WHEN EXISTS (
                SELECT FROM public.stock_hold h
                WHERE (h.operator_id, h.site_id, h.entity_key, h.lot_id)
                      = (l.operator_id, l.site_id, l.entity_key, l.id)
                  AND h.lift_event_id IS NULL
            ) THEN 'held'
            WHEN l.expiry IS NULL OR m.on_hand IS NULL OR m.on_hand < 0
                -- The last count of the lot found another quantity.
                OR v.state = 'open'
                -- It was corrected, but something from before it arrived later.
                OR v.id IS NOT NULL AND late.moved > 0
                -- Only its own correction may follow a count. Any other one, from an
                -- older count, leaves a balance that nobody has seen on the shelf.
                OR late.corrected <> CASE WHEN v.id IS NULL THEN 0
                    ELSE last.observed - last.expected END THEN 'unknown'
            ELSE 'usable'
        END AS status
    FROM public.stock_lot l
    JOIN public.site t ON (t.operator_id, t.id) = (l.operator_id, l.site_id)
    CROSS JOIN LATERAL (
        SELECT sum(m.qty_signed) AS on_hand FROM public.stock_movement m
        WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
              = (l.operator_id, l.site_id, l.entity_key, l.id)
    ) m
    CROSS JOIN LATERAL (
        SELECT coalesce(sum(r.qty), 0) AS reserved FROM public.stock_reservation r
        WHERE (r.operator_id, r.site_id, r.entity_key, r.lot_id)
              = (l.operator_id, l.site_id, l.entity_key, l.id)
          AND r.cancel_event_id IS NULL AND r.expires_at > clock_timestamp()
          AND NOT EXISTS (
              SELECT FROM public.care_session c
              WHERE (c.operator_id, c.site_id, c.entity_key, c.id)
                    = (r.operator_id, r.site_id, r.entity_key, r.source_ref)
                AND (c.state IN ('cancelled', 'missed') OR EXISTS (
                    SELECT FROM public.serial_use u
                    WHERE (u.operator_id, u.site_id, u.entity_key, u.session_id)
                          = (c.operator_id, c.site_id, c.entity_key, c.id)))
          )
    ) r
    CROSS JOIN LATERAL (
        -- On the shelf by its label, but nobody may use it.
        SELECT count(*) AS held FROM public.serial_unit u
        WHERE (u.operator_id, u.site_id, u.entity_key, u.lot_id)
              = (l.operator_id, l.site_id, l.entity_key, l.id)
          AND u.state = 'HELD' AND (
              SELECT true FROM public.stock_movement x
              WHERE (x.operator_id, x.site_id, x.entity_key, x.serial_id)
                    = (u.operator_id, u.site_id, u.entity_key, u.id)
              LIMIT 1) IS NULL
    ) h
    LEFT JOIN LATERAL (
        SELECT c.id, c.snapshot_id, c.expected, c.observed, p.cutoff
        FROM public.count_line c
        CROSS JOIN LATERAL (
            SELECT p.cutoff FROM public.count_snapshot p
            WHERE (p.operator_id, p.site_id, p.entity_key, p.id)
                  = (c.operator_id, c.site_id, c.entity_key, c.snapshot_id) LIMIT 1
        ) p
        WHERE (c.operator_id, c.site_id, c.entity_key, c.lot_id)
              = (l.operator_id, l.site_id, l.entity_key, l.id)
        ORDER BY p.cutoff DESC, c.created_at DESC, c.id DESC LIMIT 1
    ) last ON true
    LEFT JOIN LATERAL (
        SELECT v.id, v.state FROM public.variance_case v
        WHERE (v.operator_id, v.site_id, v.entity_key, v.line_id)
              = (l.operator_id, l.site_id, l.entity_key, last.id) LIMIT 1
    ) v ON true
    CROSS JOIN LATERAL (
        SELECT count(*) FILTER (WHERE x.kind <> 'adjustment') AS moved,
            coalesce(sum(x.qty_signed) FILTER (WHERE x.kind <> 'adjustment'), 0) AS qty,
            coalesce(sum(x.qty_signed) FILTER (WHERE x.kind = 'adjustment'), 0) AS corrected
        FROM public.stock_movement x
        WHERE last.id IS NOT NULL
          AND (x.operator_id, x.site_id, x.entity_key, x.lot_id)
              = (l.operator_id, l.site_id, l.entity_key, l.id)
          -- A clock can run ahead. What is recorded has happened.
          AND (x.kind = 'adjustment' OR least((
              SELECT o.occurred_at FROM public.observation o
              WHERE (o.operator_id, o.event_id) = (x.operator_id, x.event_id)
              LIMIT 1), x.created_at) <= last.cutoff)
          AND (
              SELECT true FROM public.snapshot_movement k
              WHERE (k.operator_id, k.site_id, k.entity_key, k.snapshot_id, k.movement_id)
                    = (x.operator_id, x.site_id, x.entity_key, last.snapshot_id, x.id)
              LIMIT 1) IS NULL
    ) late
) s;

CREATE OR REPLACE FUNCTION public.check_count_snapshot() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.observation o
        WHERE o.operator_id = NEW.operator_id AND o.event_id = NEW.event_id
          AND o.site_id = NEW.site_id AND o.entity_id IS NOT DISTINCT FROM NEW.entity_id
          -- A clock can run ahead. Nobody counted after the count was sent.
          AND least(o.occurred_at, o.received_at) = NEW.cutoff AND o.business_date = NEW.business_date
    ) THEN
        RAISE EXCEPTION 'Count does not match its event' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION public.check_snapshot_movement() RETURNS trigger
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
          -- A clock can run ahead. What is recorded has happened.
          AND least(o.occurred_at, m.created_at) <= s.cutoff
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

CREATE OR REPLACE FUNCTION public.check_count_line() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE total numeric;
BEGIN
    -- A count is complete when it is saved. Nothing joins it afterwards.
    IF NOT EXISTS (
        SELECT FROM public.count_snapshot s
        WHERE (s.operator_id, s.site_id, s.entity_key, s.id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.snapshot_id)
          AND s.xmin = pg_current_xact_id()::xid
    ) THEN
        RAISE EXCEPTION 'This count is already complete' USING ERRCODE = '23514';
    END IF;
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

CREATE OR REPLACE FUNCTION public.check_reservation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.expires_at <= clock_timestamp() THEN
        RAISE EXCEPTION 'The reservation has already expired' USING ERRCODE = 'DC025';
    END IF;
    PERFORM public.require_usable(NEW.operator_id, NEW.site_id,
        coalesce(NEW.entity_id::text, 'site'), NEW.lot_id, NEW.qty);
    -- Again, because it may have waited for the lot.
    IF NEW.expires_at <= clock_timestamp() THEN
        RAISE EXCEPTION 'The reservation expired while it waited' USING ERRCODE = 'DC025';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION public.check_stock_close() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    closing text := TG_ARGV[0];
    reservation boolean := TG_TABLE_NAME = 'stock_reservation';
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF to_jsonb(OLD) ->> closing IS NULL AND to_jsonb(NEW) ->> closing IS NOT NULL
            AND to_jsonb(NEW) - ARRAY[closing, 'entity_key', 'state']
              = to_jsonb(OLD) - ARRAY[closing, 'entity_key', 'state']
            -- Only the event that says so closes it.
            AND EXISTS (
                SELECT FROM public.observation o
                WHERE (o.operator_id, o.event_id)
                      = (OLD.operator_id, (to_jsonb(NEW) ->> closing)::uuid)
                  AND o.site_id = OLD.site_id
                  AND o.entity_id IS NOT DISTINCT FROM OLD.entity_id
                  AND o.event_type = CASE WHEN reservation
                      THEN 'stock.reservation_cancelled' ELSE 'stock.hold_lifted' END
                  AND o.payload ->> CASE WHEN reservation
                      THEN 'reservation_id' ELSE 'hold_id' END
                      = to_jsonb(OLD) ->> CASE WHEN reservation THEN 'id' ELSE 'event_id' END
            ) THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'This record can only be closed once' USING ERRCODE = '23514';
END
$$;

CREATE OR REPLACE FUNCTION public.require_current_case(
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
        JOIN public.count_snapshot p
          ON (p.operator_id, p.site_id, p.entity_key, p.id)
             = (c.operator_id, c.site_id, c.entity_key, c.snapshot_id)
        WHERE (c.operator_id, c.site_id, c.entity_key, c.lot_id)
              = (operator, site, entity, counted.lot_id)
          -- When it was counted, not when it arrived.
          AND (p.cutoff, c.created_at, c.id)
              > (counted.cutoff, counted.created_at, counted.id)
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
          AND least(o.occurred_at, m.created_at) <= counted.cutoff AND NOT EXISTS (
              SELECT FROM public.snapshot_movement k
              WHERE (k.operator_id, k.site_id, k.entity_key, k.snapshot_id, k.movement_id)
                    = (operator, site, entity, counted.snapshot_id, m.id))
    ) THEN
        RAISE EXCEPTION 'A late movement may explain the difference' USING ERRCODE = 'DC044';
    END IF;
END
$$;

CREATE OR REPLACE FUNCTION public.decide_adjustment(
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
    loose numeric;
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
    IF NOT EXISTS (
        SELECT FROM public.step_up_proof p
        WHERE (p.operator_id, p.site_id, p.entity_key, p.id) = (op, place, ekey, proof)
          AND p.expires_at > clock_timestamp()
    ) THEN
        RAISE EXCEPTION 'The second factor is too old' USING ERRCODE = 'DC016';
    END IF;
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
        -- A number cannot say which label is gone. Its discard takes it out by name.
        SELECT coalesce(sum(m.qty_signed), 0) - (
            SELECT count(*) FROM public.serial_unit s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                  = (op, place, ekey, asked.lot_id)
        ) INTO loose FROM public.stock_movement m
        WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
              = (op, place, ekey, asked.lot_id) AND m.serial_id IS NULL;
        IF asked.delta < 0 AND -asked.delta > loose AND EXISTS (
            SELECT FROM public.serial_unit s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                  = (op, place, ekey, asked.lot_id)
        ) THEN
            RAISE EXCEPTION 'Labelled units are missing' USING ERRCODE = 'DC048';
        END IF;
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

-- Every decision asks this.
CREATE OR REPLACE FUNCTION public.same_hand(person uuid, moment timestamptz) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT person IN (me.id, me.behind) OR EXISTS (
        SELECT FROM public.assignment a
        JOIN public.assignment original
          ON (original.operator_id, original.id) = (a.operator_id, a.delegated_from)
        WHERE a.operator_id::text = current_setting('care.operator_id', true)
          AND (a.principal_id = person AND original.principal_id IN (me.id, me.behind)
               OR original.principal_id = person AND a.principal_id IN (me.id, me.behind))
          -- Cover that began since then counts as well.
          AND EXISTS (
              SELECT FROM (VALUES (moment), (clock_timestamp())) AS point (instant)
              WHERE a.starts_at <= instant AND instant < a.expires_at
                AND (a.revoked_at IS NULL OR instant < a.revoked_at))
    )
    FROM (SELECT nullif(current_setting('care.principal_id', true), '')::uuid AS id,
                 public.acting_for() AS behind) me
$$;
