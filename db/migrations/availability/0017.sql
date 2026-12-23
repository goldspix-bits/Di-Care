-- Stock set aside for a purpose. It stops counting when it expires or is
-- cancelled, and when the session it was made for has used stock or fell through.
CREATE TABLE public.stock_reservation (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    id uuid NOT NULL,
    lot_id uuid NOT NULL,
    source_ref uuid NOT NULL,
    qty numeric(20, 6) NOT NULL CHECK (qty > 0),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    cancel_event_id uuid,
    state text GENERATED ALWAYS AS
        (CASE WHEN cancel_event_id IS NULL THEN 'active' ELSE 'cancelled' END) STORED,
    PRIMARY KEY (operator_id, id),
    FOREIGN KEY (operator_id, id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, cancel_event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, lot_id) REFERENCES public.stock_lot
);
CREATE UNIQUE INDEX stock_reservation_source ON public.stock_reservation
    (operator_id, site_id, entity_key, lot_id, source_ref) WHERE cancel_event_id IS NULL;

-- A hold covers the whole lot until it is lifted.
CREATE TABLE public.stock_hold (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    event_id uuid NOT NULL,
    lot_id uuid NOT NULL,
    reason text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    lift_event_id uuid,
    PRIMARY KEY (operator_id, event_id),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, lift_event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, lot_id) REFERENCES public.stock_lot
);
CREATE INDEX stock_hold_open ON public.stock_hold
    (operator_id, site_id, entity_key, lot_id) WHERE lift_event_id IS NULL;

-- One leg leaves a scope and one arrives in the other. Each leg belongs to the
-- scope whose stock it changes. The copied names let the other end check the goods.
CREATE TABLE public.transfer_leg (
    operator_id uuid NOT NULL,
    site_id uuid NOT NULL,
    entity_id uuid,
    entity_key text GENERATED ALWAYS AS (coalesce(entity_id::text, 'site')) STORED,
    transfer_id uuid NOT NULL,
    lot_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('out', 'in')),
    qty numeric(20, 6) NOT NULL CHECK (qty > 0),
    event_id uuid NOT NULL,
    other_site_id uuid NOT NULL,
    other_entity_id uuid,
    item_code text NOT NULL,
    base_unit text NOT NULL,
    lot_code text NOT NULL,
    expiry date,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor_id uuid NOT NULL,
    PRIMARY KEY (operator_id, transfer_id, lot_id, kind),
    UNIQUE (operator_id, transfer_id, kind),
    UNIQUE (operator_id, event_id),
    CHECK ((site_id, coalesce(entity_id::text, 'site'))
        <> (other_site_id, coalesce(other_entity_id::text, 'site'))),
    CHECK (kind = 'in' OR transfer_id = event_id),
    FOREIGN KEY (operator_id, event_id) REFERENCES public.observation,
    FOREIGN KEY (operator_id, other_site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, other_site_id, other_entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, actor_id) REFERENCES public.principal,
    FOREIGN KEY (operator_id, site_id) REFERENCES public.site,
    FOREIGN KEY (operator_id, site_id, entity_id) REFERENCES public.site_entity,
    FOREIGN KEY (operator_id, site_id, entity_key, lot_id) REFERENCES public.stock_lot
);

-- Movements may now also come from a transfer.
DO $$
DECLARE rule record;
BEGIN
    FOR rule IN SELECT conname FROM pg_constraint
        WHERE conrelid = 'public.stock_movement'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%kind%'
    LOOP
        EXECUTE format('ALTER TABLE public.stock_movement DROP CONSTRAINT %I', rule.conname);
    END LOOP;
END
$$;
ALTER TABLE public.stock_movement
    ADD CONSTRAINT movement_kind CHECK
        (kind IN ('receipt', 'issue', 'use', 'waste', 'transfer_out', 'transfer_in')),
    ADD CONSTRAINT movement_shape CHECK (CASE
        WHEN kind = 'receipt'
            THEN qty_signed > 0 AND event_id IS NULL AND session_id IS NULL
        WHEN kind = 'transfer_in'
            THEN qty_signed > 0 AND event_id IS NOT NULL AND session_id IS NULL
        WHEN kind = 'transfer_out'
            THEN qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NULL
        ELSE qty_signed < 0 AND event_id IS NOT NULL AND session_id IS NOT NULL END),
    ADD CONSTRAINT movement_serial CHECK (CASE kind WHEN 'issue' THEN serial_id IS NOT NULL
        WHEN 'waste' THEN true ELSE serial_id IS NULL END);

-- One row for each lot. The first status that applies wins, so a unit is never
-- taken off twice. The caller's row security applies.
CREATE VIEW public.lot_availability WITH (security_invoker = true) AS
SELECT s.*,
    CASE s.status WHEN 'usable' THEN greatest(s.on_hand - s.reserved, 0)
        WHEN 'unknown' THEN NULL ELSE 0 END AS usable
FROM (
    SELECT l.operator_id, l.site_id, l.entity_key, l.id AS lot_id, l.item_id, l.lot_code,
        l.expiry, m.on_hand, r.reserved,
        CASE
            WHEN l.expiry < (clock_timestamp() AT TIME ZONE t.timezone)::date THEN 'expired'
            WHEN EXISTS (
                SELECT FROM public.stock_hold h
                WHERE (h.operator_id, h.site_id, h.entity_key, h.lot_id)
                      = (l.operator_id, l.site_id, l.entity_key, l.id)
                  AND h.lift_event_id IS NULL
            ) THEN 'held'
            WHEN l.expiry IS NULL OR m.on_hand IS NULL OR m.on_hand < 0 OR EXISTS (
                -- The last count of the lot found another quantity.
                SELECT FROM (
                    SELECT c.operator_id, c.site_id, c.entity_key, c.id
                    FROM public.count_line c
                    WHERE (c.operator_id, c.site_id, c.entity_key, c.lot_id)
                          = (l.operator_id, l.site_id, l.entity_key, l.id)
                    ORDER BY c.created_at DESC, c.id DESC LIMIT 1
                ) last
                JOIN public.variance_case v
                  ON (v.operator_id, v.site_id, v.entity_key, v.line_id)
                     = (last.operator_id, last.site_id, last.entity_key, last.id)
            ) THEN 'unknown'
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
) s;

-- Whoever takes stock waits for the lot, and only then reads what is left.
CREATE FUNCTION public.require_usable(
    operator uuid, site uuid, entity text, lot uuid, wanted numeric
) RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE stock record;
BEGIN
    PERFORM public.lock_stock_lot(operator, site, entity, lot);
    SELECT a.status, a.usable INTO stock FROM public.lot_availability a
    WHERE (a.operator_id, a.site_id, a.entity_key, a.lot_id) = (operator, site, entity, lot);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'The lot is not in this scope' USING ERRCODE = 'DC024';
    ELSIF stock.status = 'unknown' THEN
        RAISE EXCEPTION 'The stock of this lot is not known' USING ERRCODE = 'DC021';
    ELSIF stock.status = 'held' THEN
        RAISE EXCEPTION 'The lot is held' USING ERRCODE = 'DC022';
    ELSIF stock.status = 'expired' THEN
        RAISE EXCEPTION 'The lot has expired' USING ERRCODE = 'DC023';
    ELSIF wanted > stock.usable THEN
        RAISE EXCEPTION 'Not enough usable stock' USING ERRCODE = 'DC020';
    END IF;
END
$$;

CREATE FUNCTION public.check_reservation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.expires_at <= clock_timestamp() THEN
        RAISE EXCEPTION 'The reservation has already expired' USING ERRCODE = 'DC025';
    END IF;
    PERFORM public.require_usable(NEW.operator_id, NEW.site_id,
        coalesce(NEW.entity_id::text, 'site'), NEW.lot_id, NEW.qty);
    RETURN NEW;
END
$$;
CREATE TRIGGER reservation_stock BEFORE INSERT ON public.stock_reservation
    FOR EACH ROW EXECUTE FUNCTION public.check_reservation();

-- A hold waits for the lot, so a reservation is either before or after it.
CREATE FUNCTION public.lock_held_lot() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.lock_stock_lot(NEW.operator_id, NEW.site_id,
        coalesce(NEW.entity_id::text, 'site'), NEW.lot_id);
    RETURN NEW;
END
$$;
CREATE TRIGGER hold_lot BEFORE INSERT ON public.stock_hold
    FOR EACH ROW EXECUTE FUNCTION public.lock_held_lot();

-- Reservations and holds change once, and only by naming the closing event.
CREATE FUNCTION public.check_stock_close() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE closing text := TG_ARGV[0];
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF to_jsonb(OLD) ->> closing IS NULL AND to_jsonb(NEW) ->> closing IS NOT NULL
            AND to_jsonb(NEW) - ARRAY[closing, 'entity_key', 'state']
              = to_jsonb(OLD) - ARRAY[closing, 'entity_key', 'state'] THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'This record can only be closed once' USING ERRCODE = '23514';
END
$$;
CREATE TRIGGER reservation_change BEFORE UPDATE OR DELETE ON public.stock_reservation
    FOR EACH ROW EXECUTE FUNCTION public.check_stock_close('cancel_event_id');
CREATE TRIGGER hold_change BEFORE UPDATE OR DELETE ON public.stock_hold
    FOR EACH ROW EXECUTE FUNCTION public.check_stock_close('lift_event_id');
CREATE TRIGGER reservation_truncate BEFORE TRUNCATE ON public.stock_reservation
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER hold_truncate BEFORE TRUNCATE ON public.stock_hold
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();
CREATE TRIGGER leg_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.transfer_leg
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_event_mutation();

CREATE FUNCTION public.check_transfer_leg() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    scope_key text := coalesce(NEW.entity_id::text, 'site');
    sent public.transfer_leg;
    loose numeric;
BEGIN
    IF NEW.kind = 'out' THEN
        PERFORM public.require_usable(NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id, NEW.qty);
        -- Labelled units stay, because a label names its lot and place.
        SELECT coalesce(sum(m.qty_signed), 0) - (
            SELECT count(*) FROM public.serial_unit s
            WHERE (s.operator_id, s.site_id, s.entity_key, s.lot_id)
                  = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id)
        ) INTO loose FROM public.stock_movement m
        WHERE (m.operator_id, m.site_id, m.entity_key, m.lot_id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id) AND m.serial_id IS NULL;
        IF NEW.qty > loose THEN
            RAISE EXCEPTION 'Labelled units cannot be sent' USING ERRCODE = 'DC026';
        END IF;
    ELSE
        SELECT * INTO sent FROM public.transfer_leg o
        WHERE o.operator_id = NEW.operator_id AND o.transfer_id = NEW.transfer_id
          AND o.kind = 'out' AND o.other_site_id = NEW.site_id
          AND o.other_entity_id IS NOT DISTINCT FROM NEW.entity_id;
        IF NOT FOUND OR (sent.site_id, coalesce(sent.entity_id::text, 'site'))
            <> (NEW.other_site_id, coalesce(NEW.other_entity_id::text, 'site')) THEN
            RAISE EXCEPTION 'No such transfer to this scope' USING ERRCODE = 'DC027';
        ELSIF NEW.qty > sent.qty THEN
            RAISE EXCEPTION 'More arrived than was sent' USING ERRCODE = 'DC028';
        ELSIF (NEW.item_code, NEW.base_unit, NEW.lot_code, NEW.expiry)
            IS DISTINCT FROM (sent.item_code, sent.base_unit, sent.lot_code, sent.expiry) THEN
            RAISE EXCEPTION 'The lot is not the one that was sent' USING ERRCODE = 'DC029';
        END IF;
    END IF;
    IF NOT EXISTS (
        SELECT FROM public.stock_lot l JOIN public.stock_item i
          ON (i.operator_id, i.site_id, i.entity_key, i.id)
             = (l.operator_id, l.site_id, l.entity_key, l.item_id)
        WHERE (l.operator_id, l.site_id, l.entity_key, l.id)
              = (NEW.operator_id, NEW.site_id, scope_key, NEW.lot_id)
          AND (i.code, i.base_unit, l.lot_code, l.expiry)
              IS NOT DISTINCT FROM (NEW.item_code, NEW.base_unit, NEW.lot_code, NEW.expiry)
    ) THEN
        RAISE EXCEPTION 'The leg does not describe its lot' USING ERRCODE = 'DC029';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER leg_rules BEFORE INSERT ON public.transfer_leg
    FOR EACH ROW EXECUTE FUNCTION public.check_transfer_leg();

-- The leg writes its own movement, so neither exists alone.
CREATE FUNCTION public.post_transfer_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO public.stock_movement (operator_id, site_id, entity_id, event_id, line, kind,
        lot_id, qty_signed, source_ref, actor_id)
    VALUES (NEW.operator_id, NEW.site_id, NEW.entity_id, NEW.event_id, 1,
        'transfer_' || NEW.kind, NEW.lot_id,
        CASE NEW.kind WHEN 'in' THEN NEW.qty ELSE -NEW.qty END, NEW.transfer_id, NEW.actor_id);
    RETURN NULL;
END
$$;
CREATE TRIGGER leg_movement AFTER INSERT ON public.transfer_leg
    FOR EACH ROW EXECUTE FUNCTION public.post_transfer_movement();

CREATE FUNCTION public.check_transfer_movement() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    PERFORM public.lock_stock_lot(NEW.operator_id, NEW.site_id,
        coalesce(NEW.entity_id::text, 'site'), NEW.lot_id);
    IF NOT EXISTS (
        SELECT FROM public.transfer_leg l
        WHERE (l.operator_id, l.site_id, l.entity_key, l.lot_id, l.event_id, l.transfer_id)
              = (NEW.operator_id, NEW.site_id, coalesce(NEW.entity_id::text, 'site'),
                 NEW.lot_id, NEW.event_id, NEW.source_ref)
          AND 'transfer_' || l.kind = NEW.kind AND l.qty = abs(NEW.qty_signed)
    ) THEN
        RAISE EXCEPTION 'Movement does not match its transfer' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$$;
DROP TRIGGER movement_source ON public.stock_movement;
CREATE TRIGGER movement_source BEFORE INSERT ON public.stock_movement
    FOR EACH ROW WHEN (NEW.kind NOT IN ('transfer_out', 'transfer_in'))
    EXECUTE FUNCTION public.check_stock_movement();
CREATE TRIGGER movement_transfer BEFORE INSERT ON public.stock_movement
    FOR EACH ROW WHEN (NEW.kind IN ('transfer_out', 'transfer_in'))
    EXECUTE FUNCTION public.check_transfer_movement();
CREATE UNIQUE INDEX movement_transfer_once ON public.stock_movement
    (operator_id, event_id) WHERE kind IN ('transfer_out', 'transfer_in');
